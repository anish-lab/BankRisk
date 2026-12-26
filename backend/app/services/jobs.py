"""Durable PostgreSQL job execution with leased, fenced writes."""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import OperationalError

from backend.app.analysis.preparation import digest
from backend.app.db.advisory_repository import persist_advisory_run
from backend.app.db.models import Document, ExtractionSnapshot, ProcessingJob, User
from backend.app.db.portfolio_repository import publish_portfolio_run
from backend.app.extraction import extract
from backend.app.schemas.advisory_api import AdvisoryJobPin
from backend.app.schemas.jobs import JobOptions
from backend.app.schemas.portfolio_api import PortfolioJobPin
from backend.app.services.advisory import (
    ADVISORY_JOB_TYPE,
    resolve_advisory_job,
    run_advisory,
)
from backend.app.services.analysis import run_analysis
from backend.app.services.credit_assessment import execute_credit_assessment_job
from backend.app.services.forecast_valuation import (
    execute_forecast_job,
    execute_valuation_job,
)
from backend.app.services.portfolio import (
    PORTFOLIO_JOB_TYPE,
    execute_pinned_portfolio,
    resolve_portfolio_job,
)
from scripts.extract_report import annotate_rows
from scripts.import_local_corpus import import_export_file

logger = logging.getLogger(__name__)


class LeaseLost(Exception):
    pass


class JobCancelled(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    token: UUID


def now():
    return datetime.now(UTC)


def database_now(db):
    if db.get_bind().dialect.name == "postgresql":
        return db.scalar(select(func.clock_timestamp()))
    return now()


def _clear_lease(job):
    job.lease_token = None
    job.lease_expires_at = None


def _failed_attempt(job, timestamp, *, transient):
    _clear_lease(job)
    job.error_message = (
        "Processing interrupted; retry scheduled"
        if transient
        else "Processing failed; inspect source and configuration"
    )
    if job.cancel_requested_at:
        job.status = "cancelled"
        job.error_message = None
    elif transient and job.attempt_count < job.attempt_limit:
        job.status = "pending"
        job.next_attempt_at = timestamp + timedelta(
            seconds=min(60, 2 ** min(job.attempt_count, 6))
        )
        return
    else:
        job.status = "failed"
        if transient:
            job.error_message = "Processing interrupted; retry limit reached"
    job.next_attempt_at = None
    job.finished_at = timestamp


def claim_job(factory, lease_seconds=120):
    """Recover expired leases and claim one ready row in a short transaction."""
    with factory.begin() as db:
        timestamp = database_now(db)
        expired = db.scalars(
            select(ProcessingJob)
            .where(
                ProcessingJob.status == "running",
                or_(
                    ProcessingJob.lease_expires_at.is_(None),
                    ProcessingJob.lease_expires_at <= timestamp,
                ),
            )
            .order_by(ProcessingJob.created_at)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for job in expired:
            _failed_attempt(job, timestamp, transient=True)
        db.flush()
        job = db.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.status == "pending",
                ProcessingJob.attempt_count < ProcessingJob.attempt_limit,
                or_(
                    ProcessingJob.next_attempt_at.is_(None),
                    ProcessingJob.next_attempt_at <= timestamp,
                ),
            )
            .order_by(ProcessingJob.created_at, ProcessingJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "running"
        job.attempt_count += 1
        job.started_at = timestamp
        job.finished_at = None
        job.next_attempt_at = None
        job.error_message = None
        job.progress = 0
        job.lease_token = uuid4()
        job.heartbeat_at = timestamp
        job.lease_expires_at = timestamp + timedelta(seconds=lease_seconds)
        return Claim(job.id, job.lease_token)


def owned_job(db, claim, *, check_cancel=True):
    job = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.id == claim.job_id,
            ProcessingJob.status == "running",
            ProcessingJob.lease_token == claim.token,
            ProcessingJob.lease_expires_at > database_now(db),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise LeaseLost()
    # Check again after any wait for a competing transaction's row lock.
    expires = job.lease_expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if expires <= database_now(db):
        raise LeaseLost()
    if check_cancel and job.cancel_requested_at:
        raise JobCancelled()
    return job


def _complete(job, result, timestamp):
    job.status = "completed"
    job.progress = 100
    job.finished_at = timestamp
    job.result_json = result
    job.analysis_run_id = (
        UUID(result["analysis_run_id"]) if result.get("analysis_run_id") else None
    )
    _clear_lease(job)


def _transient(exc):
    while exc is not None:
        if isinstance(exc, OperationalError):
            return True
        exc = exc.__cause__
    return False


def _latest_snapshot(db, document_id):
    return db.scalar(
        select(ExtractionSnapshot.id)
        .where(
            ExtractionSnapshot.document_id == document_id,
        )
        .order_by(ExtractionSnapshot.created_at.desc(), ExtractionSnapshot.id.desc())
        .limit(1)
    )


class Worker:
    def __init__(
        self,
        factory,
        *,
        export_root=Path("data/worker"),
        lease_seconds=120,
        poll_seconds=2,
    ):
        if lease_seconds < 3 or poll_seconds <= 0:
            raise ValueError("Invalid worker timing")
        self.factory = factory
        self.export_root = Path(export_root)
        self.lease_seconds = lease_seconds
        self.poll_seconds = poll_seconds

    def _heartbeat(self, claim, done):
        while not done.wait(self.lease_seconds / 3):
            try:
                with self.factory.begin() as db:
                    timestamp = database_now(db)
                    result = db.execute(
                        update(ProcessingJob)
                        .where(
                            ProcessingJob.id == claim.job_id,
                            ProcessingJob.status == "running",
                            ProcessingJob.lease_token == claim.token,
                            ProcessingJob.lease_expires_at > timestamp,
                        )
                        .values(
                            heartbeat_at=timestamp,
                            lease_expires_at=timestamp
                            + timedelta(seconds=self.lease_seconds),
                        )
                    )
                    if result.rowcount == 0:
                        return
            except OperationalError:
                logger.warning("Worker heartbeat database unavailable")

    def _extract(self, claim, document, company_name, options):
        path = Path(document.storage_path).resolve()
        if digest(path) != document.sha256:
            raise ValueError("Document integrity failure")
        result = extract(
            path,
            company_name,
            options.ocr,
            workbook_context=(
                options.workbook_context.model_dump()
                if options.workbook_context
                else None
            ),
        )
        if result["sha256"] != document.sha256 or digest(path) != document.sha256:
            raise ValueError("Document changed during extraction")
        if not result["observations"]:
            raise ValueError("No supported observations")
        result["document_name"] = document.filename
        for row in result["observations"]:
            row["filename"] = document.filename
            row["source"]["document_name"] = document.filename
        annotate_rows(result, path)
        export = (
            self.export_root.resolve()
            / str(claim.job_id)
            / str(claim.token)
            / "statements.json"
        )
        export.parent.mkdir(parents=True, exist_ok=True)
        export.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
        )
        with self.factory.begin() as db:
            # Serialize competing imports of the same document, with no lock held during extraction.
            db.scalar(
                select(Document.id).where(Document.id == document.id).with_for_update()
            )
            job = owned_job(db, claim)
            snapshot = _latest_snapshot(db, document.id)
            if snapshot is None:
                import_export_file(db, export)
                db.flush()
                snapshot = _latest_snapshot(db, document.id)
                if snapshot is None:
                    raise ValueError("No extraction snapshot persisted")
            job.progress = 50
            return snapshot

    def execute(self, claim):
        with self.factory.begin() as db:
            job = owned_job(db, claim)
            actor = db.get(User, job.created_by) if job.created_by else None
            if (
                actor is None
                or not actor.is_active
                or actor.role not in ("analyst", "admin")
            ):
                raise ValueError("Actor no longer authorized")
            raw_payload = job.payload_json or {}
            if job.job_type in (
                "forecast_run",
                "valuation_run",
                "credit_assessment_run",
                ADVISORY_JOB_TYPE,
                PORTFOLIO_JOB_TYPE,
            ):
                actor_id, job_type = actor.id, job.job_type
                job.progress = 15
                fv_mode = True
            else:
                fv_mode = False
                options = JobOptions.model_validate(raw_payload)
                document = (
                    db.get(Document, job.document_id) if job.document_id else None
                )
                if job.job_type == "extract" and document is None:
                    raise ValueError("Document required")
                if job.job_type not in (
                    "extract",
                    "prepare",
                    "validate",
                    "pipeline",
                    "peer_compare",
                ):
                    raise ValueError("Unsupported job type")
                actor_id, job_type = actor.id, job.job_type
                company_name = document.company.legal_name if document else None
                snapshot = _latest_snapshot(db, document.id) if document else None
                job.progress = 10

        if fv_mode:
            if job_type == ADVISORY_JOB_TYPE:
                self._execute_advisory(claim, actor_id, raw_payload)
            elif job_type == PORTFOLIO_JOB_TYPE:
                self._execute_portfolio(claim, actor_id, raw_payload)
            else:
                self._execute_fv(claim, actor_id, job_type, raw_payload)
            return

        company_ids = options.company_ids
        if document:
            if company_ids and document.company_id not in company_ids:
                raise ValueError("Document company excluded")
            company_ids = company_ids or (document.company_id,)
            if snapshot is None:
                snapshot = self._extract(claim, document, company_name, options)
            elif digest(Path(document.storage_path)) != document.sha256:
                raise ValueError("Document integrity failure")
        result = {
            "document_id": str(document.id) if document else None,
            "extraction_snapshot_id": str(snapshot) if snapshot else None,
        }
        with self.factory.begin() as db:
            job = owned_job(db, claim)
            if job_type == "extract":
                _complete(job, result, database_now(db))
                return
            job.progress = 60

        def finalize(db, run):
            job = owned_job(db, claim)
            if (
                document
                and str(snapshot)
                not in run.input_hashes_json["snapshot"]["snapshot_ids"]
            ):
                raise ValueError("Document snapshot changed during analysis")
            _complete(job, {**result, "analysis_run_id": str(run.id)}, database_now(db))

        parameters = options.model_dump(
            exclude={"idempotency_key", "ocr", "workbook_context", "company_ids"}
        )
        with self.factory() as db:
            run_analysis(
                db,
                actor_id=actor_id,
                company_ids=company_ids,
                idempotency_key=f"worker:{claim.job_id}",
                before_commit=finalize,
                **parameters,
            )

    def _execute_advisory(self, claim, actor_id, raw_payload):
        pin = AdvisoryJobPin.model_validate(raw_payload)
        with self.factory() as db:
            inputs = resolve_advisory_job(db, pin)

        last_progress = 15

        def progress(completed, total):
            nonlocal last_progress
            value = 15 + (75 * completed // total)
            if value >= last_progress + 5 or completed == total:
                with self.factory.begin() as db:
                    owned_job(db, claim).progress = value
                last_progress = value

        result = run_advisory(inputs, progress=progress)
        with self.factory.begin() as db:
            owned_job(db, claim)
            actor = db.get(User, actor_id)
            if (
                actor is None
                or not actor.is_active
                or actor.role not in ("analyst", "admin")
            ):
                raise ValueError("Actor no longer authorized")
            run, _ = persist_advisory_run(
                db,
                config_version_id=pin.config_version_id,
                result=result,
                actor_id=actor_id,
                engine_version=pin.engine_version,
                idempotency_key=f"worker:{claim.job_id}",
            )
            _complete(
                owned_job(db, claim), {"advisory_run_id": str(run.id)}, database_now(db)
            )

    def _execute_portfolio(self, claim, actor_id, raw_payload):
        pin = PortfolioJobPin.model_validate(raw_payload)
        with self.factory() as db:
            prepared = resolve_portfolio_job(db, pin, actor_id)

        last_progress = 15

        def progress(completed, total):
            nonlocal last_progress
            value = 15 + (75 * completed // max(total, 1))
            if value >= last_progress + 5 or completed == total:
                with self.factory.begin() as db:
                    owned_job(db, claim).progress = value
                last_progress = value

        result = execute_pinned_portfolio(prepared, progress=progress)
        with self.factory.begin() as db:
            # Recheck lease ownership and cancellation before publishing atomically.
            owned_job(db, claim)
            actor = db.get(User, actor_id)
            if (
                actor is None
                or not actor.is_active
                or actor.role not in ("analyst", "admin")
            ):
                raise ValueError("Actor no longer authorized")
            run, _ = publish_portfolio_run(
                db,
                config_id=pin.config_id,
                version_id=pin.config_version_id,
                kind=prepared.kind,
                engine_version=prepared.engine_version,
                input_sha256=prepared.input_sha256,
                execution_json=prepared.execution_json,
                result=result,
                actor_id=actor_id,
                idempotency_key=f"worker:{claim.job_id}",
            )
            _complete(
                owned_job(db, claim),
                {"portfolio_run_id": str(run.id)},
                database_now(db),
            )

    def _execute_fv(self, claim, actor_id, job_type, raw_payload):
        def finalize_fv(db, entity):
            job = owned_job(db, claim)
            key = {
                "forecast_run": "forecast_run_id",
                "valuation_run": "valuation_run_id",
                "credit_assessment_run": "credit_assessment_run_id",
            }[job_type]
            _complete(job, {key: str(entity.id)}, database_now(db))

        with self.factory() as db:
            if job_type == "forecast_run":
                execute_forecast_job(
                    db,
                    config_id=UUID(raw_payload["config_id"]),
                    request_data=raw_payload["request"],
                    actor_id=actor_id,
                    idempotency_key=f"worker:{claim.job_id}",
                    before_commit=finalize_fv,
                )
            elif job_type == "credit_assessment_run":
                execute_credit_assessment_job(
                    db,
                    config_id=UUID(raw_payload["config_id"]),
                    request_data=raw_payload["request"],
                    actor_id=actor_id,
                    idempotency_key=f"worker:{claim.job_id}",
                    before_commit=finalize_fv,
                )
            else:
                execute_valuation_job(
                    db,
                    request_data=raw_payload["request"],
                    actor_id=actor_id,
                    idempotency_key=f"worker:{claim.job_id}",
                    before_commit=finalize_fv,
                )

    def run_once(self):
        claim = claim_job(self.factory, self.lease_seconds)
        if claim is None:
            return False
        done = Event()
        heartbeat = Thread(target=self._heartbeat, args=(claim, done), daemon=True)
        heartbeat.start()
        try:
            self.execute(claim)
        except Exception as exc:  # noqa: BLE001 - isolate failures to the durable job
            logger.warning(
                "Job %s did not complete (%s)", claim.job_id, type(exc).__name__
            )
            try:
                with self.factory.begin() as db:
                    job = owned_job(db, claim, check_cancel=False)
                    _failed_attempt(job, database_now(db), transient=_transient(exc))
            except LeaseLost:
                pass
        finally:
            done.set()
            heartbeat.join()
        return True

    def run_forever(self, stop):
        while not stop.is_set():
            try:
                if self.run_once():
                    continue
            except OperationalError:
                logger.warning("Worker database unavailable; will retry")
            stop.wait(self.poll_seconds)
