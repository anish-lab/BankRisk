"""Authenticated, owner-and-admin-scoped corporate portfolio risk APIs (Phase 6 D2)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.deps import (
    get_current_user,
    get_db,
    require_roles,
    serialize_mutation,
)
from backend.app.core.errors import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
)
from backend.app.db.models import (
    AuditEvent,
    PortfolioConfig,
    PortfolioRun,
    PortfolioVersion,
    ProcessingJob,
    User,
)
from backend.app.db.portfolio_repository import (
    RunKind,
    RunStatus,
    append_portfolio_version,
    create_portfolio_config,
    get_portfolio_candidate,
    get_portfolio_config,
    get_portfolio_evidence,
    get_portfolio_facility_result,
    get_portfolio_run,
    get_portfolio_scenario,
    get_selected_allocations,
    list_portfolio_candidates,
    list_portfolio_runs,
    list_portfolio_versions,
)
from backend.app.schemas.api import ErrorEnvelope, PageResponse
from backend.app.schemas.portfolio_api import (
    CandidateFeasibility,
    PortfolioAccepted,
    PortfolioConfigCreate,
    PortfolioConfigDetail,
    PortfolioConfigHeader,
    PortfolioEvidenceResponse,
    PortfolioExposureView,
    PortfolioPolicyDiagnostics,
    PortfolioReadiness,
    PortfolioRunDetail,
    PortfolioRunHeader,
    PortfolioRunSubmit,
    PortfolioScenarioList,
    PortfolioScope,
    PortfolioSelectedAllocations,
    PortfolioVersionCreate,
    PortfolioVersionDetail,
    PortfolioVersionHeader,
)
from backend.app.services.portfolio import (
    PORTFOLIO_DISCLOSURES,
    PORTFOLIO_JOB_TYPE,
    PayloadTooLargeValidationError,
    enforce_input_limit,
    is_portfolio_visible,
    pin_portfolio_job,
    portfolio_readiness,
    public_portfolio,
)

router = APIRouter(
    prefix="/portfolios",
    tags=["portfolios"],
    responses={
        400: {"model": ErrorEnvelope},
        413: {"model": ErrorEnvelope},
        422: {"model": ErrorEnvelope},
    },
)
Reader = Annotated[User, Depends(get_current_user)]
Analyst = Annotated[User, Depends(require_roles("analyst", "admin"))]
DB = Annotated[Session, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
VersionNum = Annotated[int | None, Query(ge=1)]


def _owned_config(db: Session, config_id: UUID, user: User) -> PortfolioConfig:
    try:
        config = get_portfolio_config(db, config_id)
    except LookupError as exc:
        raise NotFoundError("Portfolio configuration not found") from exc
    if not is_portfolio_visible(config, user):
        # Hide private portfolio existence from unauthorized users.
        raise NotFoundError("Portfolio configuration not found")
    return config


def _owned_version(
    db: Session, config_id: UUID, user: User, version: int | None = None
) -> tuple[PortfolioConfig, PortfolioVersion]:
    config = _owned_config(db, config_id, user)
    target = version if version is not None else config.current_version
    ver = db.scalar(
        select(PortfolioVersion).where(
            PortfolioVersion.config_id == config.id,
            PortfolioVersion.version == target,
        )
    )
    if ver is None:
        raise NotFoundError("Portfolio configuration version not found")
    return config, ver


def _owned_run(
    db: Session, config_id: UUID, run_id: UUID, user: User
) -> tuple[PortfolioConfig, PortfolioRun]:
    config = _owned_config(db, config_id, user)
    try:
        run = get_portfolio_run(db, config_id, run_id)
    except LookupError as exc:
        raise NotFoundError("Portfolio run not found") from exc
    return config, run


def _config_header(config: PortfolioConfig) -> PortfolioConfigHeader:
    return PortfolioConfigHeader(
        id=config.id,
        owner_id=config.owner_id,
        name=public_portfolio(config.name),
        current_version=config.current_version,
        created_at=config.created_at,
    )


def _version_header(ver: PortfolioVersion) -> PortfolioVersionHeader:
    return PortfolioVersionHeader(
        id=ver.id,
        config_id=ver.config_id,
        version=ver.version,
        supersedes_id=ver.supersedes_id,
        config_sha256=ver.config_sha256,
        valuation_date=ver.valuation_date,
        currency=ver.currency,
        amount_unit=ver.amount_unit,
        change_reason=public_portfolio(ver.change_reason),
        created_by=ver.created_by,
        created_at=ver.created_at,
    )


def _version_detail(ver: PortfolioVersion) -> PortfolioVersionDetail:
    return PortfolioVersionDetail(
        **_version_header(ver).model_dump(),
        portfolio=public_portfolio(ver.portfolio_json),
        sources=public_portfolio(ver.source_snapshot_json),
    )


def _run_header(run: PortfolioRun) -> PortfolioRunHeader:
    return PortfolioRunHeader(
        id=run.id,
        config_id=run.config_id,
        config_version_id=run.config_version_id,
        kind=run.kind,
        engine_version=run.engine_version,
        status=run.status,
        input_sha256=run.input_sha256,
        result_sha256=run.result_sha256,
        exposure_at_default=run.exposure_at_default,
        expected_loss=run.expected_loss,
        has_feasible=run.has_feasible,
        truncated=run.truncated,
        created_by=run.created_by,
        created_at=run.created_at,
    )


def _map_error(db: Session, exc: Exception) -> None:
    db.rollback()
    if isinstance(exc, PayloadTooLargeValidationError):
        raise PayloadTooLargeError(str(exc)) from exc
    if isinstance(exc, PermissionError):
        raise NotFoundError("Portfolio configuration not found") from exc
    if isinstance(exc, LookupError):
        raise NotFoundError(public_portfolio(str(exc))) from exc
    if isinstance(exc, IntegrityError):
        raise ConflictError(
            "Portfolio configuration conflicts with an existing record"
        ) from exc
    if isinstance(exc, (ValidationError, TypeError)):
        raise BadRequestError("Invalid portfolio configuration") from exc
    msg = str(exc)
    if "exceeds the" in msg and "limit" in msg:
        raise PayloadTooLargeError(msg) from exc
    raise BadRequestError(public_portfolio(msg)) from exc


# ---- Configuration Management ----
@router.post(
    "/configs",
    response_model=PortfolioConfigDetail,
    status_code=status.HTTP_201_CREATED,
)
def create_config(body: PortfolioConfigCreate, user: Analyst, db: DB):
    try:
        enforce_input_limit(body.model_dump(mode="json"))
        config, version = create_portfolio_config(
            db,
            name=body.name,
            request=body.request,
            reporting_basis=body.reporting_basis,
            borrowers=body.borrowers,
            reason=body.change_reason,
            actor_id=user.id,
        )
        db.commit()
    except (
        PayloadTooLargeValidationError,
        PermissionError,
        LookupError,
        ValueError,
        TypeError,
        IntegrityError,
    ) as exc:
        _map_error(db, exc)
    return PortfolioConfigDetail(
        **_config_header(config).model_dump(),
        current=_version_detail(version),
    )


@router.get("/configs", response_model=PageResponse[PortfolioConfigHeader])
def list_configs(
    user: Reader,
    db: DB,
    limit: Limit = 50,
    offset: Offset = 0,
):
    stmt = select(PortfolioConfig)
    count_stmt = select(func.count(PortfolioConfig.id))
    if user.role != "admin":
        stmt = stmt.where(PortfolioConfig.owner_id == user.id)
        count_stmt = count_stmt.where(PortfolioConfig.owner_id == user.id)
    total = int(db.scalar(count_stmt) or 0)
    rows = list(
        db.scalars(
            stmt.order_by(PortfolioConfig.created_at.desc(), PortfolioConfig.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return PageResponse(
        items=[_config_header(c) for c in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/configs/{config_id}", response_model=PortfolioConfigDetail)
def retrieve_config(config_id: UUID, user: Reader, db: DB):
    config, ver = _owned_version(db, config_id, user)
    return PortfolioConfigDetail(
        **_config_header(config).model_dump(),
        current=_version_detail(ver),
    )


@router.get(
    "/configs/{config_id}/versions",
    response_model=PageResponse[PortfolioVersionHeader],
)
def list_versions(
    config_id: UUID,
    user: Reader,
    db: DB,
    limit: Limit = 50,
    offset: Offset = 0,
):
    _owned_config(db, config_id, user)
    total = int(
        db.scalar(
            select(func.count(PortfolioVersion.id)).where(
                PortfolioVersion.config_id == config_id
            )
        )
        or 0
    )
    items = list_portfolio_versions(db, config_id, limit=limit, offset=offset)
    return PageResponse(
        items=[_version_header(v) for v in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/configs/{config_id}/versions/{version}",
    response_model=PortfolioVersionDetail,
)
def retrieve_version(
    config_id: UUID,
    version: Annotated[int, Path(ge=1)],
    user: Reader,
    db: DB,
):
    _, ver = _owned_version(db, config_id, user, version)
    return _version_detail(ver)


@router.post(
    "/configs/{config_id}/versions",
    response_model=PortfolioVersionDetail,
    status_code=status.HTTP_201_CREATED,
)
def append_version(
    config_id: UUID,
    body: PortfolioVersionCreate,
    user: Analyst,
    db: DB,
):
    _owned_config(db, config_id, user)
    try:
        enforce_input_limit(body.model_dump(mode="json"))
        ver = append_portfolio_version(
            db,
            config_id=config_id,
            request=body.request,
            reporting_basis=body.reporting_basis,
            borrowers=body.borrowers,
            reason=body.change_reason,
            actor_id=user.id,
        )
        db.commit()
    except (
        PayloadTooLargeValidationError,
        PermissionError,
        LookupError,
        ValueError,
        TypeError,
        IntegrityError,
    ) as exc:
        _map_error(db, exc)
    return _version_detail(ver)


@router.get("/configs/{config_id}/readiness", response_model=PortfolioReadiness)
def readiness(
    config_id: UUID,
    user: Reader,
    db: DB,
    version: VersionNum = None,
):
    _, ver = _owned_version(db, config_id, user, version)
    return portfolio_readiness(ver)


# ---- Execution & History ----
@router.post(
    "/configs/{config_id}/runs",
    response_model=PortfolioAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_run(
    config_id: UUID,
    body: PortfolioRunSubmit,
    user: Analyst,
    db: DB,
):
    config, ver = _owned_version(db, config_id, user, body.version)
    try:
        pin = pin_portfolio_job(
            db,
            config_id=config.id,
            version=ver,
            submit=body.execution,
            actor_id=user.id,
        )
    except (
        PayloadTooLargeValidationError,
        PermissionError,
        LookupError,
        ValueError,
        TypeError,
    ) as exc:
        _map_error(db, exc)

    payload = pin.model_dump(mode="json")

    def _insert():
        job = ProcessingJob(
            document_id=None,
            job_type=PORTFOLIO_JOB_TYPE,
            status="pending",
            progress=0,
            payload_json=payload,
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
                after_json={
                    "job_type": PORTFOLIO_JOB_TYPE,
                    "config_id": str(config.id),
                    "config_version_id": str(ver.id),
                    "kind": pin.kind,
                    "input_sha256": pin.input_sha256,
                },
            )
        )
        db.commit()
        return job

    if body.idempotency_key:
        with serialize_mutation(
            db, f"bankrisk:portfolio-job:{user.id}:{body.idempotency_key}"
        ):
            existing = db.scalar(
                select(ProcessingJob).where(
                    ProcessingJob.created_by == user.id,
                    ProcessingJob.idempotency_key == body.idempotency_key,
                )
            )
            if existing is not None:
                if (existing.job_type, existing.payload_json) != (
                    PORTFOLIO_JOB_TYPE,
                    payload,
                ):
                    raise ConflictError(
                        "Idempotency key already used for different portfolio inputs"
                    )
                job = existing
            else:
                job = _insert()
    else:
        job = _insert()

    run_id = (job.result_json or {}).get("portfolio_run_id")
    return PortfolioAccepted(
        job_id=job.id,
        job_type=job.job_type,
        status=job.status,
        config_id=pin.config_id,
        config_version_id=pin.config_version_id,
        version=pin.version,
        config_sha256=pin.config_sha256,
        kind=pin.kind,
        engine_version=pin.engine_version,
        input_sha256=pin.input_sha256,
        portfolio_run_id=UUID(run_id) if run_id else None,
    )


@router.get(
    "/configs/{config_id}/runs",
    response_model=PageResponse[PortfolioRunHeader],
)
def list_runs(
    config_id: UUID,
    user: Reader,
    db: DB,
    version: VersionNum = None,
    kind: RunKind | None = None,
    status_filter: RunStatus | None = Query(default=None, alias="status"),
    truncated: bool | None = None,
    has_feasible: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    config = _owned_config(db, config_id, user)
    version_id: UUID | None = None
    if version is not None:
        _, ver = _owned_version(db, config_id, user, version)
        version_id = ver.id

    count_stmt = select(func.count(PortfolioRun.id)).where(
        PortfolioRun.config_id == config.id
    )
    if version_id is not None:
        count_stmt = count_stmt.where(PortfolioRun.config_version_id == version_id)
    for val, col in (
        (kind, PortfolioRun.kind),
        (status_filter, PortfolioRun.status),
        (truncated, PortfolioRun.truncated),
        (has_feasible, PortfolioRun.has_feasible),
    ):
        if val is not None:
            count_stmt = count_stmt.where(col == val)
    total = int(db.scalar(count_stmt) or 0)
    rows = list_portfolio_runs(
        db,
        config.id,
        version_id=version_id,
        kind=kind,
        status=status_filter,
        truncated=truncated,
        has_feasible=has_feasible,
        limit=limit,
        offset=offset,
    )
    return PageResponse(
        items=[_run_header(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/configs/{config_id}/runs/{run_id}", response_model=PortfolioRunDetail)
def retrieve_run(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
    include_result: bool = True,
):
    _, run = _owned_run(db, config_id, run_id, user)
    return PortfolioRunDetail(
        **_run_header(run).model_dump(),
        execution=public_portfolio(run.execution_json),
        result=public_portfolio(run.result_json) if include_result else None,
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )


# ---- Focused Result Endpoints ----
@router.get(
    "/configs/{config_id}/runs/{run_id}/exposures",
    response_model=PortfolioExposureView,
)
def run_exposures(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
    scenario: str | None = None,
    ordinal: int | None = Query(default=None, ge=1),
    scope: PortfolioScope = "total",
):
    _, run = _owned_run(db, config_id, run_id, user)
    try:
        if scenario is not None:
            case = get_portfolio_scenario(
                db, config_id, run_id, scenario, ordinal=ordinal, scope=scope
            )
            data = case.portfolio.model_dump(mode="json") if case.portfolio else None
        else:
            res = run.result_json
            if run.kind == "assessment":
                data = res
            elif run.kind in ("stress", "sensitivity"):
                data = res.get("baseline", {}).get("portfolio")
            elif ordinal is not None:
                cand = get_portfolio_candidate(db, config_id, run_id, ordinal)
                view = cand.total if scope == "total" else cand.new
                data = view.model_dump(mode="json") if view else None
            else:
                data = res.get("existing")
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return PortfolioExposureView(
        run_id=run_id,
        kind=run.kind,
        scenario=scenario,
        ordinal=ordinal,
        scope=scope if ordinal is not None else None,
        data=public_portfolio(data) if data is not None else None,
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )


@router.get(
    "/configs/{config_id}/runs/{run_id}/facilities/{facility_id}",
)
def run_facility(
    config_id: UUID,
    run_id: UUID,
    facility_id: str,
    user: Reader,
    db: DB,
    scenario: str | None = None,
    ordinal: int | None = Query(default=None, ge=1),
    scope: PortfolioScope = "total",
):
    _owned_run(db, config_id, run_id, user)
    try:
        row = get_portfolio_facility_result(
            db,
            config_id,
            run_id,
            facility_id,
            scenario=scenario,
            ordinal=ordinal,
            scope=scope,
        )
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return public_portfolio(row.model_dump(mode="json"))


@router.get(
    "/configs/{config_id}/runs/{run_id}/scenarios",
    response_model=PortfolioScenarioList,
)
def run_scenarios(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
    ordinal: int | None = Query(default=None, ge=1),
    scope: PortfolioScope = "total",
):
    _, run = _owned_run(db, config_id, run_id, user)
    try:
        res = run.result_json
        if run.kind == "stress":
            baseline = res.get("baseline")
            scenarios = res.get("scenarios", [])
            rankings = res.get("rankings", [])
        elif run.kind == "sensitivity":
            baseline = res.get("baseline")
            scenarios = [c["result"] for c in res.get("cells", [])]
            rankings = res.get("rankings", [])
        elif run.kind == "optimization" and ordinal is not None:
            cand = get_portfolio_candidate(db, config_id, run_id, ordinal)
            items = cand.total_stresses if scope == "total" else cand.new_stresses
            baseline = None
            scenarios = [i.model_dump(mode="json") for i in items]
            rankings = []
        else:
            raise ValueError(
                "Scenario listing requires a stress/sensitivity run or an optimization candidate ordinal"
            )
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return PortfolioScenarioList(
        run_id=run_id,
        kind=run.kind,
        ordinal=ordinal,
        scope=scope if ordinal is not None else None,
        baseline=public_portfolio(baseline) if baseline else None,
        scenarios=public_portfolio(scenarios),
        rankings=public_portfolio(rankings),
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )


@router.get("/configs/{config_id}/runs/{run_id}/scenarios/{name}")
def run_scenario_detail(
    config_id: UUID,
    run_id: UUID,
    name: str,
    user: Reader,
    db: DB,
    ordinal: int | None = Query(default=None, ge=1),
    scope: PortfolioScope = "total",
):
    _owned_run(db, config_id, run_id, user)
    try:
        case = get_portfolio_scenario(
            db, config_id, run_id, name, ordinal=ordinal, scope=scope
        )
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return public_portfolio(case.model_dump(mode="json"))


@router.get("/configs/{config_id}/runs/{run_id}/candidates")
def run_candidates(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
    feasibility: CandidateFeasibility | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
):
    _owned_run(db, config_id, run_id, user)
    try:
        page = list_portfolio_candidates(
            db, config_id, run_id, feasibility=feasibility, limit=limit, offset=offset
        )
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return public_portfolio(page.model_dump(mode="json"))


@router.get("/configs/{config_id}/runs/{run_id}/candidates/{ordinal}")
def run_candidate_detail(
    config_id: UUID,
    run_id: UUID,
    ordinal: Annotated[int, Path(ge=1)],
    user: Reader,
    db: DB,
):
    _owned_run(db, config_id, run_id, user)
    try:
        cand = get_portfolio_candidate(db, config_id, run_id, ordinal)
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return public_portfolio(cand.model_dump(mode="json"))


@router.get(
    "/configs/{config_id}/runs/{run_id}/pareto",
    response_model=PortfolioSelectedAllocations,
)
def run_pareto(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
):
    _, run = _owned_run(db, config_id, run_id, user)
    try:
        frontiers = get_selected_allocations(db, config_id, run_id)
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return PortfolioSelectedAllocations(
        run_id=run.id,
        kind=run.kind,
        status=run.status,
        truncated=run.truncated,
        has_feasible=run.has_feasible,
        frontiers=[public_portfolio(f.model_dump(mode="json")) for f in frontiers],
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )


@router.get(
    "/configs/{config_id}/runs/{run_id}/diagnostics",
    response_model=PortfolioPolicyDiagnostics,
)
def run_diagnostics(
    config_id: UUID,
    run_id: UUID,
    user: Reader,
    db: DB,
):
    _, run = _owned_run(db, config_id, run_id, user)
    res = run.result_json
    if run.kind == "assessment":
        diag = {
            "native_limits": [
                {"money": s.get("money"), "limits": s.get("limits", []), "limitations": s.get("limitations", [])}
                for s in res.get("native", [])
            ],
            "pro_forma_limits": (res.get("pro_forma") or {}).get("limits", []),
            "limitations": res.get("limitations", []),
        }
    elif run.kind == "optimization":
        diag = {
            "search": res.get("search"),
            "status_counts": res.get("status_counts"),
            "pruning": res.get("pruning"),
            "existing_limitations": (res.get("existing") or {}).get("limitations", []),
            "truncated": res.get("search", {}).get("truncated"),
        }
    else:
        diag = {
            "baseline_status": (res.get("baseline") or {}).get("status"),
            "rankings": res.get("rankings", []),
            "scenario_statuses": [
                {"name": s.get("scenario", {}).get("name"), "status": s.get("status")}
                for s in (
                    res.get("scenarios", [])
                    if run.kind == "stress"
                    else [c.get("result", {}) for c in res.get("cells", [])]
                )
            ],
        }
    return PortfolioPolicyDiagnostics(
        run_id=run.id,
        kind=run.kind,
        status=run.status,
        diagnostics=public_portfolio(diag),
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )


@router.get("/configs/{config_id}/evidence", response_model=PortfolioEvidenceResponse)
def retrieve_evidence(
    config_id: UUID,
    user: Reader,
    db: DB,
    version: VersionNum = None,
    run_id: UUID | None = None,
):
    _, ver = _owned_version(db, config_id, user, version)
    try:
        evidence = get_portfolio_evidence(db, config_id, ver.id, run_id=run_id)
    except (LookupError, ValueError) as exc:
        _map_error(db, exc)
    return PortfolioEvidenceResponse(
        config_id=config_id,
        version_id=ver.id,
        version=ver.version,
        evidence=evidence,
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )
