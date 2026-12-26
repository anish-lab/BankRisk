"""Persistent DB-backed background processing job APIs."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.api.deps import (
    get_current_user,
    get_db,
    require_roles,
    serialize_mutation,
)
from backend.app.core.errors import BadRequestError, ConflictError, NotFoundError
from backend.app.db.models import AuditEvent, Document, ProcessingJob, User
from backend.app.schemas.api import (
    JobCreate,
    JobResponse,
    JobResult,
    JobStatus,
    PageResponse,
)
from backend.app.schemas.jobs import JobOptions
from backend.app.services.advisory import ADVISORY_JOB_TYPE
from backend.app.services.portfolio import PORTFOLIO_JOB_TYPE

router = APIRouter(prefix="/jobs", tags=["jobs"])
_PRIVATE_JOB_TYPES = (ADVISORY_JOB_TYPE, PORTFOLIO_JOB_TYPE)


def _visible_job(job: ProcessingJob | None, user: User) -> ProcessingJob:
    if job is None or (
        job.job_type in _PRIVATE_JOB_TYPES
        and job.created_by != user.id
        and user.role != "admin"
    ):
        raise NotFoundError("Processing job not found")
    return job


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create_job(
    body: JobCreate,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    """Register a persistent pending processing job."""
    document = db.get(Document, body.document_id) if body.document_id else None
    if body.document_id and document is None:
        raise NotFoundError("Referenced document not found")
    if body.job_type == "extract" and document is None:
        raise BadRequestError("Extraction requires a document")
    try:
        options = JobOptions.model_validate(body.payload_json or {})
    except ValidationError as exc:
        raise BadRequestError("Invalid processing options") from exc
    if (
        document
        and options.company_ids
        and document.company_id not in options.company_ids
    ):
        raise BadRequestError("Document company must be included in analysis")
    if body.idempotency_key:
        with serialize_mutation(
            db, f"bankrisk:job-key:{user.id}:{body.idempotency_key}"
        ):
            existing = db.scalar(
                select(ProcessingJob).where(
                    ProcessingJob.created_by == user.id,
                    ProcessingJob.idempotency_key == body.idempotency_key,
                )
            )
            if existing:
                if (existing.document_id, existing.job_type, existing.payload_json) != (
                    body.document_id,
                    body.job_type,
                    body.payload_json,
                ):
                    raise ConflictError(
                        "Idempotency key already used for different options"
                    )
                return existing
            return _insert_job(db, user, body)
    return _insert_job(db, user, body)


def _insert_job(db, user, body):
    job = ProcessingJob(
        document_id=body.document_id,
        job_type=body.job_type,
        status="pending",
        progress=0,
        payload_json=body.payload_json,
        created_by=user.id,
        idempotency_key=body.idempotency_key,
    )
    db.add(job)
    db.flush()
    db.add(
        AuditEvent(
            actor_id=user.id,
            action="job_created",
            entity_type="processing_job",
            entity_id=str(job.id),
            after_json={"job_type": job.job_type, "status": job.status},
        )
    )
    db.commit()
    db.refresh(job)
    return job


@router.get("", response_model=PageResponse[JobResponse])
def list_jobs(
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    document_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PageResponse[JobResponse]:
    stmt = select(ProcessingJob)
    count_stmt = select(func.count(ProcessingJob.id))
    if user.role != "admin":
        visible = or_(
            ProcessingJob.job_type.notin_(_PRIVATE_JOB_TYPES),
            ProcessingJob.created_by == user.id,
        )
        stmt = stmt.where(visible)
        count_stmt = count_stmt.where(visible)
    if status_filter is not None:
        stmt = stmt.where(ProcessingJob.status == status_filter)
        count_stmt = count_stmt.where(ProcessingJob.status == status_filter)
    if document_id is not None:
        stmt = stmt.where(ProcessingJob.document_id == document_id)
        count_stmt = count_stmt.where(ProcessingJob.document_id == document_id)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(ProcessingJob.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return PageResponse(
        items=[JobResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{job_id}", response_model=JobResponse)
def get_job(
    job_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    return _visible_job(db.get(ProcessingJob, job_id), user)


@router.post("/{job_id}/cancel", response_model=JobResponse)
def cancel_job(
    job_id: UUID,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    with serialize_mutation(db, f"bankrisk:job:{job_id}"):
        job = db.scalar(
            select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update()
        )
        job = _visible_job(job, user)
        if job.status not in ("pending", "running") or job.cancel_requested_at:
            raise ConflictError(f"Cannot cancel job in status '{job.status}'")
        before = {"status": job.status}
        job.cancel_requested_at = datetime.now(UTC)
        if job.status == "pending":
            job.status = "cancelled"
            job.finished_at = job.cancel_requested_at
        db.add(
            AuditEvent(
                actor_id=user.id,
                action="job_cancelled",
                entity_type="processing_job",
                entity_id=str(job.id),
                before_json=before,
                after_json={"status": job.status, "cancel_requested": True},
            )
        )
        db.commit()
    db.refresh(job)
    return job


@router.post("/{job_id}/retry", response_model=JobResponse)
def retry_job(
    job_id: UUID,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    with serialize_mutation(db, f"bankrisk:job:{job_id}"):
        job = db.scalar(
            select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update()
        )
        job = _visible_job(job, user)
        if job.status != "failed":
            raise ConflictError("Only failed jobs can be retried")
        job.status = "pending"
        job.attempt_limit = job.attempt_count + 3
        job.error_message = None
        job.finished_at = None
        job.next_attempt_at = None
        job.progress = 0
        db.add(
            AuditEvent(
                actor_id=user.id,
                action="job_retried",
                entity_type="processing_job",
                entity_id=str(job.id),
                after_json={"status": "pending"},
            )
        )
        db.commit()
    return job


@router.get("/{job_id}/result", response_model=JobResult)
def get_result(
    job_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    job = _visible_job(db.get(ProcessingJob, job_id), user)
    if job.status != "completed" or job.result_json is None:
        raise ConflictError("Job result is unavailable")
    return job.result_json
