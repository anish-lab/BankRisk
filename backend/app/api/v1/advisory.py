"""Authenticated financial advisory configuration, execution and result APIs."""

from collections import Counter
from contextlib import nullcontext
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from backend.app.analysis.deal_structuring import CandidateStatus
from backend.app.api.deps import (
    get_current_user,
    get_db,
    require_roles,
    serialize_mutation,
)
from backend.app.core.errors import BadRequestError, ConflictError, NotFoundError
from backend.app.db.advisory_repository import (
    AdvisoryType,
    append_advisory_version,
    create_advisory_config,
    get_advisory_config,
    get_advisory_run,
    get_advisory_version,
    load_advisory_inputs,
)
from backend.app.db.models import (
    AdvisoryConfig,
    AdvisoryConfigVersion,
    AdvisoryRun,
    AuditEvent,
    ProcessingJob,
    User,
)
from backend.app.schemas.advisory_api import (
    AdvisoryAccepted,
    AdvisoryCandidateDetail,
    AdvisoryCandidateSummary,
    AdvisoryConfigCreate,
    AdvisoryConfigDetail,
    AdvisoryConfigHeader,
    AdvisoryDiagnostics,
    AdvisoryFrontier,
    AdvisoryReadiness,
    AdvisoryRunDetail,
    AdvisoryRunSummary,
    AdvisorySelection,
    AdvisorySubmit,
    AdvisoryVersionCreate,
    AdvisoryVersionDetail,
    AdvisoryVersionHeader,
    Group,
    SearchCounts,
)
from backend.app.schemas.api import ErrorEnvelope, PageResponse
from backend.app.services.advisory import (
    ADVISORY_JOB_TYPE,
    DISCLOSURES,
    advisory_readiness,
    pin_advisory,
    public_advisory,
    validate_advisory_inputs,
)

router = APIRouter(
    prefix="/advisory",
    tags=["advisory"],
    responses={400: {"model": ErrorEnvelope}, 422: {"model": ErrorEnvelope}},
)
Reader = Annotated[User, Depends(get_current_user)]
Analyst = Annotated[User, Depends(require_roles("analyst", "admin"))]
DB = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
Version = Annotated[int | None, Query(ge=1)]
STATES = ("feasible", "infeasible", "incomplete", "invalid")


def _config(db, config_id):
    try:
        return get_advisory_config(db, config_id)
    except LookupError as exc:
        raise NotFoundError("Advisory configuration not found") from exc


def _version(db, config_id, version=None):
    try:
        return get_advisory_version(db, config_id, version)
    except LookupError as exc:
        raise NotFoundError("Advisory configuration version not found") from exc


def _run(db, run_id):
    try:
        return get_advisory_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError("Advisory run not found") from exc


def _page(db, stmt, limit, offset, view):
    total = (
        db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    )
    items = [view(row) for row in db.scalars(stmt.limit(limit).offset(offset))]
    return PageResponse(items=items, total=total, limit=limit, offset=offset)


def _version_header(version):
    return AdvisoryVersionHeader.model_validate(version).model_copy(
        update={"change_reason": public_advisory(version.change_reason)},
    )


def _config_header(config):
    return AdvisoryConfigHeader.model_validate(config).model_copy(
        update={"name": public_advisory(config.name)}
    )


def _version_detail(version):
    return AdvisoryVersionDetail(
        **_version_header(version).model_dump(),
        advisory_type=version.config.advisory_type,
        inputs=public_advisory(version.inputs_json),
        source_snapshots=public_advisory(version.source_snapshot_json),
    )


def _config_detail(config, version):
    return AdvisoryConfigDetail(
        **_config_header(config).model_dump(),
        current=_version_detail(version),
    )


def _configuration_error(db, exc):
    db.rollback()
    if isinstance(exc, LookupError):
        raise NotFoundError(
            "Referenced company or financial snapshot not found"
        ) from exc
    if isinstance(exc, IntegrityError):
        raise ConflictError(
            "Advisory configuration conflicts with an existing record"
        ) from exc
    if isinstance(exc, (ValidationError, TypeError)):
        raise BadRequestError("Invalid advisory configuration") from exc
    raise BadRequestError(public_advisory(str(exc))) from exc


@router.post(
    "/configs", response_model=AdvisoryConfigDetail, status_code=status.HTTP_201_CREATED
)
def create_config(body: AdvisoryConfigCreate, user: Analyst, db: DB):
    try:
        config, version = create_advisory_config(
            db,
            **body.model_dump(exclude={"configuration", "sources"}),
            advisory_type=body.configuration.advisory_type,
            inputs=body.configuration.inputs,
            sources=body.sources,
            actor_id=user.id,
        )
        validate_advisory_inputs(load_advisory_inputs(db, version))
        db.commit()
    except (LookupError, ValueError, TypeError, IntegrityError) as exc:
        _configuration_error(db, exc)
    return _config_detail(config, version)


@router.get("/configs", response_model=PageResponse[AdvisoryConfigHeader])
def list_configs(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    advisory_type: AdvisoryType | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    stmt = select(AdvisoryConfig).order_by(
        AdvisoryConfig.created_at.desc(), AdvisoryConfig.id
    )
    if company_id is not None:
        stmt = stmt.where(AdvisoryConfig.company_id == company_id)
    if advisory_type is not None:
        stmt = stmt.where(AdvisoryConfig.advisory_type == advisory_type)
    return _page(db, stmt, limit, offset, _config_header)


@router.get("/configs/{config_id}", response_model=AdvisoryConfigDetail)
def retrieve_config(config_id: UUID, _user: Reader, db: DB):
    config = _config(db, config_id)
    return _config_detail(config, _version(db, config_id, config.current_version))


@router.post(
    "/configs/{config_id}/versions",
    response_model=AdvisoryVersionDetail,
    status_code=status.HTTP_201_CREATED,
)
def append_version(config_id: UUID, body: AdvisoryVersionCreate, user: Analyst, db: DB):
    config = _config(db, config_id)
    if config.advisory_type != body.configuration.advisory_type:
        raise BadRequestError("Advisory type is fixed for an existing configuration")
    try:
        version = append_advisory_version(
            db,
            config_id=config_id,
            inputs=body.configuration.inputs,
            change_reason=body.change_reason,
            sources=body.sources,
            actor_id=user.id,
        )
        validate_advisory_inputs(load_advisory_inputs(db, version))
        db.commit()
    except (LookupError, ValueError, TypeError, IntegrityError) as exc:
        _configuration_error(db, exc)
    return _version_detail(version)


@router.get(
    "/configs/{config_id}/versions", response_model=PageResponse[AdvisoryVersionHeader]
)
def list_versions(
    config_id: UUID, _user: Reader, db: DB, limit: Limit = 50, offset: Offset = 0
):
    _config(db, config_id)
    stmt = (
        select(AdvisoryConfigVersion)
        .options(
            defer(AdvisoryConfigVersion.inputs_json),
            defer(AdvisoryConfigVersion.source_snapshot_json),
        )
        .where(AdvisoryConfigVersion.config_id == config_id)
        .order_by(AdvisoryConfigVersion.version.desc())
    )
    return _page(db, stmt, limit, offset, _version_header)


@router.get(
    "/configs/{config_id}/versions/{version}", response_model=AdvisoryVersionDetail
)
def retrieve_version(
    config_id: UUID, version: Annotated[int, Path(ge=1)], _user: Reader, db: DB
):
    return _version_detail(_version(db, config_id, version))


@router.get("/configs/{config_id}/readiness", response_model=AdvisoryReadiness)
def readiness(config_id: UUID, _user: Reader, db: DB, version: Version = None):
    return advisory_readiness(db, _version(db, config_id, version))


def _accepted(job):
    return AdvisoryAccepted(
        **job.payload_json,
        job_id=job.id,
        status=job.status,
        advisory_run_id=(job.result_json or {}).get("advisory_run_id"),
    )


@router.post(
    "/configs/{config_id}/runs",
    response_model=AdvisoryAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_run(config_id: UUID, body: AdvisorySubmit, user: Analyst, db: DB):
    key = body.idempotency_key
    lock = (
        serialize_mutation(db, f"bankrisk:job-key:{user.id}:{key}")
        if key is not None
        else nullcontext()
    )
    with lock:
        if key is not None:
            existing = db.scalar(
                select(ProcessingJob).where(
                    ProcessingJob.created_by == user.id,
                    ProcessingJob.idempotency_key == key,
                )
            )
            if existing is not None:
                pin = existing.payload_json or {}
                if (
                    existing.job_type != ADVISORY_JOB_TYPE
                    or pin.get("config_id") != str(config_id)
                    or (body.version is not None and pin.get("version") != body.version)
                ):
                    raise ConflictError(
                        "Idempotency key was already used for a different job or advisory version"
                    )
                return _accepted(existing)
        version = _version(db, config_id, body.version)
        job = ProcessingJob(
            job_type=ADVISORY_JOB_TYPE,
            status="pending",
            progress=0,
            payload_json=pin_advisory(version).model_dump(mode="json"),
            created_by=user.id,
            idempotency_key=key,
        )
        db.add(job)
        try:
            db.flush()
            db.add(
                AuditEvent(
                    actor_id=user.id,
                    action="job_created",
                    entity_type="processing_job",
                    entity_id=str(job.id),
                    after_json={
                        "job_type": ADVISORY_JOB_TYPE,
                        "status": "pending",
                        "config_version_id": str(version.id),
                    },
                )
            )
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError("Conflicting job submission") from exc
    return _accepted(job)


def _counts(run):
    return SearchCounts(**{name: getattr(run, name) for name in STATES})


def _run_summary(run):
    version, config = run.config_version, run.config_version.config
    return AdvisoryRunSummary(
        id=run.id,
        company_id=config.company_id,
        config_id=config.id,
        config_version_id=version.id,
        version=version.version,
        config_sha256=version.config_sha256,
        advisory_type=config.advisory_type,
        engine_version=run.engine_version,
        currency=config.currency,
        amount_unit=config.amount_unit,
        period_end=config.period_end,
        input_sha256=run.input_sha256,
        result_sha256=run.result_sha256,
        total_search_space=run.total_search_space,
        maximum_feasible_net_funding=run.max_feasible_net_funding,
        evaluated=run.evaluated,
        counts=_counts(run),
        truncated=run.truncated,
        created_by=run.created_by,
        created_at=run.created_at,
    )


@router.get("/runs", response_model=PageResponse[AdvisoryRunSummary])
def list_runs(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    config_id: UUID | None = None,
    advisory_type: AdvisoryType | None = None,
    feasibility: CandidateStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    stmt = (
        select(AdvisoryRun)
        .options(defer(AdvisoryRun.result_json))
        .join(
            AdvisoryRun.config_version,
        )
        .join(AdvisoryConfigVersion.config)
        .order_by(AdvisoryRun.created_at.desc(), AdvisoryRun.id)
    )
    if company_id is not None:
        stmt = stmt.where(AdvisoryConfig.company_id == company_id)
    if config_id is not None:
        stmt = stmt.where(AdvisoryConfig.id == config_id)
    if advisory_type is not None:
        stmt = stmt.where(AdvisoryConfig.advisory_type == advisory_type)
    if feasibility is not None:
        stmt = stmt.where(getattr(AdvisoryRun, feasibility) > 0)
    return _page(db, stmt, limit, offset, _run_summary)


@router.get("/runs/{run_id}", response_model=AdvisoryRunDetail)
def retrieve_run(run_id: UUID, _user: Reader, db: DB):
    run = _run(db, run_id)
    version, config = run.config_version, run.config_version.config
    return AdvisoryRunDetail(
        **_run_summary(run).model_dump(),
        scope=config.scope,
        standard=config.standard,
        sources=public_advisory(version.source_snapshot_json),
        disclosures=DISCLOSURES,
    )


@router.get("/runs/{run_id}/evidence", response_model=AdvisoryVersionDetail)
def run_evidence(run_id: UUID, _user: Reader, db: DB):
    return _version_detail(_run(db, run_id).config_version)


def _kind(run):
    return run.config_version.config.advisory_type


def _candidates(run, group):
    payload = run.result_json
    if _kind(run) == "counterfactual_credit":
        if group == "original":
            return (payload["original"],)
        return payload[f"{group}_alternatives"]
    if group == "deal":
        return payload["candidates"]
    raise NotFoundError("Candidate group not found for this advisory type")


def _summary(item, ordinal, group):
    candidate = item.get("candidate", item)
    bank = candidate.get("bank_evaluation") or candidate
    profitability = bank.get("profitability") or {}
    risk = bank.get("risk") or {}
    return AdvisoryCandidateSummary(
        ordinal=ordinal,
        group=group,
        status=candidate["status"],
        net_funding=item.get(
            "combined_net_funding",
            candidate.get("net_funding", candidate.get("net_usable_proceeds")),
        ),
        borrower_or_debt_cost=candidate.get(
            "borrower_cost", candidate.get("debt_financing_cost")
        ),
        bank_raroc=profitability.get("raroc"),
        bank_economic_profit=profitability.get("total_economic_profit"),
        expected_credit_loss=risk.get("total_undiscounted_el"),
        dilution=candidate.get("dilution"),
        allocation=candidate.get("allocation"),
    )


@router.get(
    "/runs/{run_id}/candidates", response_model=PageResponse[AdvisoryCandidateSummary]
)
def list_candidates(
    run_id: UUID,
    _user: Reader,
    db: DB,
    group: Group = "deal",
    feasibility: CandidateStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    indexed = [
        (ordinal, item)
        for ordinal, item in enumerate(_candidates(_run(db, run_id), group), 1)
        if feasibility is None or item.get("candidate", item)["status"] == feasibility
    ]
    return PageResponse(
        items=[
            _summary(item, ordinal, group)
            for ordinal, item in indexed[offset : offset + limit]
        ],
        total=len(indexed),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/runs/{run_id}/candidates/{ordinal}", response_model=AdvisoryCandidateDetail
)
def retrieve_candidate(
    run_id: UUID, ordinal: int, _user: Reader, db: DB, group: Group = "deal"
):
    run = _run(db, run_id)
    items = _candidates(run, group)
    if not 1 <= ordinal <= len(items):
        raise NotFoundError("Advisory candidate not found")
    item = items[ordinal - 1]
    return {
        "advisory_type": _kind(run),
        "summary": _summary(item, ordinal, group),
        "result": public_advisory(item),
    }


@router.get("/runs/{run_id}/frontier", response_model=AdvisoryFrontier)
def frontier(run_id: UUID, _user: Reader, db: DB):
    run = _run(db, run_id)
    kind = _kind(run)
    if kind == "counterfactual_credit":
        weighted = run.config_version.inputs_json.get("change_costs") is not None
        return AdvisoryFrontier(
            advisory_type=kind,
            method="weighted_ranking" if weighted else "nondominated_changes",
            candidate_ordinals=tuple(
                index + 1 for index in run.result_json["feasible_deal_order"]
            ),
            objective_directions={
                "change_cost" if weighted else "normalized_change_by_lever": "minimize"
            },
        )
    directions = (
        {
            "borrower_cost": "minimize",
            "raroc": "maximize",
            "dscr_headroom": "maximize",
            "ecl": "minimize",
            "maturity_share": "minimize",
        }
        if kind == "deal_structuring"
        else {"dilution": "minimize", "leverage": "minimize", "cash_buffer": "maximize"}
    )
    return AdvisoryFrontier(
        advisory_type=kind,
        method="pareto",
        candidate_ordinals=run.result_json["frontier"],
        objective_directions=directions,
    )


@router.get(
    "/runs/{run_id}/alternatives", response_model=PageResponse[AdvisorySelection]
)
def alternatives(
    run_id: UUID, _user: Reader, db: DB, limit: Limit = 50, offset: Offset = 0
):
    run = _run(db, run_id)
    payload = run.result_json
    if _kind(run) == "counterfactual_credit":
        indexed = [
            (index + 1, "deal", payload["deal_alternatives"][index])
            for index in payload["feasible_deal_order"]
        ]
        indexed.extend(
            (index, "operational", item)
            for index, item in enumerate(payload["operational_alternatives"], 1)
            if item["candidate"]["status"] == "feasible"
        )
        items = [
            AdvisorySelection(
                purpose="contractual_remediation"
                if group == "deal"
                else "operational_remediation",
                group=group,
                candidate_ordinal=ordinal,
                change_cost=item.get("change_cost"),
            )
            for ordinal, group, item in indexed[offset : offset + limit]
        ]
        total = len(indexed)
    else:
        items = [
            AdvisorySelection.model_validate(public_advisory(item))
            for item in payload["alternatives"][offset : offset + limit]
        ]
        total = len(payload["alternatives"])
    return PageResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/runs/{run_id}/diagnostics", response_model=AdvisoryDiagnostics)
def diagnostics(run_id: UUID, _user: Reader, db: DB):
    run = _run(db, run_id)
    payload, kind = run.result_json, _kind(run)
    if kind == "deal_structuring":
        missing, rejected = payload["missing_counts"], payload["rejection_counts"]
    else:
        candidates = [item.get("candidate", item) for item in _candidates(run, "deal")]
        if kind == "counterfactual_credit":
            candidates.extend(
                item["candidate"] for item in _candidates(run, "operational")
            )
        missing = Counter(
            public_advisory(reason)
            for candidate in candidates
            for reason in candidate["missing"]
        )
        rejected = Counter(
            reason
            for candidate in candidates
            for reason in {
                check["name"]
                for check in candidate["checks"]
                if check["status"] == "fail"
            }
        )
    return AdvisoryDiagnostics(
        advisory_type=kind,
        counts=_counts(run),
        evaluated=run.evaluated,
        evaluation_limit=run.config_version.inputs_json["evaluation_limit"],
        total_search_space=run.total_search_space,
        coverage=payload["coverage"],
        truncated=run.truncated,
        missing_counts=public_advisory(dict(missing)),
        rejection_counts=public_advisory(dict(rejected)),
        constraint_diagnostics=public_advisory(payload.get("diagnostics", ())),
        isolated_requirements=public_advisory(payload.get("isolated_requirements", ())),
        information_requests=public_advisory(payload.get("information_requests", ())),
    )
