"""Authenticated, versioned APIs for forecasts, scenarios, funding and valuation (Block D3)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.deps import (
    get_current_user,
    get_db,
    require_roles,
    serialize_mutation,
)
from backend.app.core.errors import BadRequestError, ConflictError, NotFoundError
from backend.app.db.forecast_repository import (
    get_forecast_config,
    get_forecast_run,
)
from backend.app.db.models import (
    AuditEvent,
    Company,
    ForecastConfig,
    ForecastConfigVersion,
    ForecastRun,
    ForecastScenarioResultRow,
    ProcessingJob,
    User,
    ValuationRun,
)
from backend.app.schemas.api import PageResponse
from backend.app.schemas.forecast_api import (
    FORECAST_DISCLOSURES,
    VALUATION_DISCLOSURES,
    ForecastConfigCreateRequest,
    ForecastConfigResponse,
    ForecastConfigVersionCreateRequest,
    ForecastConfigVersionResponse,
    ForecastReadinessResponse,
    ForecastRunResponse,
    ForecastRunSubmitRequest,
    ForecastScenarioSummaryResponse,
    JobAcceptedResponse,
    ValuationRunResponse,
    ValuationRunSubmitRequest,
)
from backend.app.services.forecast_valuation import (
    FVConflictError,
    FVError,
    FVNotFoundError,
    FVValidationError,
    add_config_version_from_request,
    compute_config_readiness,
    create_config_from_request,
    sanitize_evidence,
)

router = APIRouter(tags=["forecasting-valuation"])
Reader = Annotated[User, Depends(get_current_user)]
Analyst = Annotated[User, Depends(require_roles("analyst", "admin"))]
DB = Annotated[Session, Depends(get_db)]


def _map_fv_error(exc: Exception) -> None:
    if isinstance(exc, FVNotFoundError):
        raise NotFoundError(str(exc)) from exc
    if isinstance(exc, FVConflictError):
        raise ConflictError(str(exc)) from exc
    if isinstance(exc, (FVValidationError, ValueError)):
        raise BadRequestError(str(exc)) from exc
    raise exc


def _version_response(ver: ForecastConfigVersion) -> ForecastConfigVersionResponse:
    return ForecastConfigVersionResponse(
        id=ver.id,
        config_id=ver.config_id,
        version=ver.version,
        supersedes_id=ver.supersedes_id,
        config_sha256=ver.config_sha256,
        analysis_run_id=ver.analysis_run_id,
        use_suggestions=ver.use_suggestions,
        monetary_quantum=ver.monetary_quantum,
        opening_overrides=sanitize_evidence(ver.opening_overrides_json),
        annual_assumptions=sanitize_evidence(ver.annual_assumptions_json),
        scenarios=sanitize_evidence(ver.scenarios_json),
        minimum_cash=ver.minimum_cash_json,
        change_reason=ver.change_reason,
        created_by=ver.created_by,
        created_at=ver.created_at,
    )


def _scenario_summary(row: ForecastScenarioResultRow) -> ForecastScenarioSummaryResponse:
    return ForecastScenarioSummaryResponse(
        id=row.id,
        scenario_name=row.scenario_name,
        scenario_kind=row.scenario_kind,
        complete=row.complete,
        has_unbalanced=row.has_unbalanced,
        peak_funding_requirement=row.peak_funding_requirement,
        first_shortfall_date=row.first_shortfall_date,
        shortfall_timing=row.shortfall_timing,
        borrowing_treatment=row.borrowing_treatment,
        comparison=row.comparison_json,
    )


def _valuation_response(row: ValuationRun) -> ValuationRunResponse:
    return ValuationRunResponse(
        id=row.id,
        company_id=row.company_id,
        forecast_run_id=row.forecast_run_id,
        scenario_result_id=row.scenario_result_id,
        input_sha256=row.input_sha256,
        methodology_version=row.methodology_version,
        valuation_nature=row.valuation_nature,
        valuation_date=row.valuation_date,
        currency=row.currency,
        status=row.status,
        wacc=row.wacc,
        enterprise_value=row.enterprise_value,
        equity_value=row.equity_value,
        implied_value_per_share=row.implied_value_per_share,
        assumptions=sanitize_evidence(row.assumptions_json),
        dcf=sanitize_evidence(row.dcf_json) if row.dcf_json else None,
        comparables=sanitize_evidence(row.comparables_json)
        if row.comparables_json is not None
        else None,
        sensitivity=sanitize_evidence(row.sensitivity_json)
        if row.sensitivity_json
        else None,
        readiness=sanitize_evidence(row.readiness_json),
        created_by=row.created_by,
        created_at=row.created_at,
        disclosures=list(VALUATION_DISCLOSURES),
    )


def _select_scenario(
    rows: list[ForecastScenarioResultRow], scenario: str | None
) -> ForecastScenarioResultRow:
    if scenario is None:
        return next((r for r in rows if r.scenario_kind == "base"), rows[0])
    match = next((r for r in rows if r.scenario_name == scenario), None)
    if match is None:
        raise NotFoundError(f"Scenario '{scenario}' not found in forecast run")
    return match


def _enqueue_job(
    db: Session,
    *,
    user: User,
    job_type: str,
    payload: dict,
    idempotency_key: str | None,
) -> ProcessingJob:
    if idempotency_key:
        with serialize_mutation(db, f"bankrisk:fv-job:{user.id}:{idempotency_key}"):
            existing = db.scalar(
                select(ProcessingJob).where(
                    ProcessingJob.created_by == user.id,
                    ProcessingJob.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                if (existing.job_type, existing.payload_json) != (job_type, payload):
                    raise ConflictError(
                        "Idempotency key already used for different parameters"
                    )
                return existing
            return _create_pending_job(db, user, job_type, payload, idempotency_key)
    return _create_pending_job(db, user, job_type, payload, idempotency_key)


def _create_pending_job(
    db: Session,
    user: User,
    job_type: str,
    payload: dict,
    idempotency_key: str | None,
) -> ProcessingJob:
    job = ProcessingJob(
        document_id=None,
        job_type=job_type,
        status="pending",
        progress=0,
        payload_json=payload,
        created_by=user.id,
        idempotency_key=idempotency_key,
    )
    db.add(job)
    db.flush()
    db.add(
        AuditEvent(
            actor_id=user.id,
            action="job_created",
            entity_type="processing_job",
            entity_id=str(job.id),
            after_json={"job_type": job_type, "status": "pending"},
        )
    )
    db.commit()
    return job


# ---- Forecast Configurations ----
@router.post(
    "/forecasts/configs",
    response_model=ForecastConfigResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_config(body: ForecastConfigCreateRequest, user: Analyst, db: DB):
    existing = db.scalar(
        select(ForecastConfig).where(
            ForecastConfig.company_id == body.company_id,
            ForecastConfig.name == body.name.strip(),
        )
    )
    if existing is not None:
        raise ConflictError("A forecast configuration with this name already exists")
    try:
        cfg, _ = create_config_from_request(db, body, actor_id=user.id)
    except (FVError, ValueError) as exc:
        db.rollback()
        _map_fv_error(exc)
    db.commit()
    db.refresh(cfg)
    return cfg


@router.get(
    "/forecasts/configs",
    response_model=PageResponse[ForecastConfigResponse],
)
def list_configs(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(ForecastConfig)
    count_stmt = select(func.count(ForecastConfig.id))
    if company_id is not None:
        stmt = stmt.where(ForecastConfig.company_id == company_id)
        count_stmt = count_stmt.where(ForecastConfig.company_id == company_id)
    total = db.scalar(count_stmt) or 0
    items = list(
        db.scalars(
            stmt.order_by(ForecastConfig.created_at.desc()).limit(limit).offset(offset)
        )
    )
    return PageResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/forecasts/configs/{config_id}",
    response_model=ForecastConfigResponse,
)
def get_config(config_id: UUID, _user: Reader, db: DB):
    cfg = db.get(ForecastConfig, config_id)
    if cfg is None:
        raise NotFoundError("Forecast configuration not found")
    return cfg


@router.get(
    "/forecasts/configs/{config_id}/versions",
    response_model=list[ForecastConfigVersionResponse],
)
def list_config_versions(config_id: UUID, _user: Reader, db: DB):
    try:
        _, versions = get_forecast_config(db, config_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    return [_version_response(v) for v in versions]


@router.post(
    "/forecasts/configs/{config_id}/versions",
    response_model=ForecastConfigVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def append_config_version(
    config_id: UUID,
    body: ForecastConfigVersionCreateRequest,
    user: Analyst,
    db: DB,
):
    try:
        ver = add_config_version_from_request(db, config_id, body, actor_id=user.id)
    except (FVError, ValueError) as exc:
        db.rollback()
        _map_fv_error(exc)
    db.commit()
    db.refresh(ver)
    return _version_response(ver)


@router.get(
    "/forecasts/configs/{config_id}/readiness",
    response_model=ForecastReadinessResponse,
)
def get_config_readiness(
    config_id: UUID,
    _user: Reader,
    db: DB,
    version: int | None = Query(default=None, ge=1),
):
    try:
        cfg, ver, history, ready = compute_config_readiness(db, config_id, version)
    except (FVError, ValueError) as exc:
        _map_fv_error(exc)
    return ForecastReadinessResponse(
        config_id=cfg.id,
        version=ver.version,
        complete=ready.complete,
        historical_opening_keys=sorted(history.opening),
        historical_suggestion_keys=sorted(history.suggestions),
        requirements=[r.model_dump(mode="json") for r in ready.requirements],
        failed_reconciliations=[
            f.model_dump(mode="json") for f in ready.failed_reconciliations
        ],
        disclosures=list(FORECAST_DISCLOSURES),
    )


# ---- Forecast Execution & Results ----
@router.post(
    "/forecasts/configs/{config_id}/runs",
    response_model=JobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_forecast_run(
    config_id: UUID,
    body: ForecastRunSubmitRequest,
    user: Analyst,
    db: DB,
):
    cfg = db.get(ForecastConfig, config_id)
    if cfg is None:
        raise NotFoundError("Forecast configuration not found")
    payload = {
        "config_id": str(config_id),
        "request": body.model_dump(mode="json", exclude={"idempotency_key"}),
    }
    job = _enqueue_job(
        db,
        user=user,
        job_type="forecast_run",
        payload=payload,
        idempotency_key=body.idempotency_key,
    )
    return JobAcceptedResponse(
        job_id=job.id,
        job_type=job.job_type,
        status=job.status,
        idempotency_key=job.idempotency_key,
    )


@router.get(
    "/forecasts/runs",
    response_model=PageResponse[ForecastRunResponse],
)
def list_runs(
    _user: Reader,
    db: DB,
    config_id: UUID | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(ForecastRun)
    count_stmt = select(func.count(ForecastRun.id))
    if config_id is not None:
        stmt = stmt.join(
            ForecastConfigVersion,
            ForecastRun.config_version_id == ForecastConfigVersion.id,
        ).where(ForecastConfigVersion.config_id == config_id)
        count_stmt = count_stmt.join(
            ForecastConfigVersion,
            ForecastRun.config_version_id == ForecastConfigVersion.id,
        ).where(ForecastConfigVersion.config_id == config_id)
    total = db.scalar(count_stmt) or 0
    runs = list(
        db.scalars(
            stmt.order_by(ForecastRun.created_at.desc()).limit(limit).offset(offset)
        )
    )
    items = []
    for run in runs:
        _, rows = get_forecast_run(db, run.id)
        items.append(
            ForecastRunResponse(
                id=run.id,
                config_version_id=run.config_version_id,
                input_sha256=run.input_sha256,
                engine_version=run.engine_version,
                status=run.status,
                complete=run.complete,
                has_unbalanced=run.has_unbalanced,
                created_by=run.created_by,
                created_at=run.created_at,
                scenarios=[_scenario_summary(r) for r in rows],
                disclosures=list(FORECAST_DISCLOSURES),
            )
        )
    return PageResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/forecasts/runs/{run_id}", response_model=ForecastRunResponse)
def get_run(run_id: UUID, _user: Reader, db: DB):
    try:
        run, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    return ForecastRunResponse(
        id=run.id,
        config_version_id=run.config_version_id,
        input_sha256=run.input_sha256,
        engine_version=run.engine_version,
        status=run.status,
        complete=run.complete,
        has_unbalanced=run.has_unbalanced,
        created_by=run.created_by,
        created_at=run.created_at,
        scenarios=[_scenario_summary(r) for r in rows],
        disclosures=list(FORECAST_DISCLOSURES),
    )


@router.get("/forecasts/runs/{run_id}/scenarios")
def get_run_scenarios(run_id: UUID, _user: Reader, db: DB):
    try:
        _, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    return {
        "forecast_run_id": str(run_id),
        "scenarios": [
            {
                **_scenario_summary(r).model_dump(mode="json"),
                "illustration": r.scenario_json.get("illustration"),
            }
            for r in rows
        ],
        "disclosures": list(FORECAST_DISCLOSURES),
    }


@router.get("/forecasts/runs/{run_id}/statements")
def get_run_statements(
    run_id: UUID,
    _user: Reader,
    db: DB,
    scenario: str | None = None,
):
    try:
        _, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    row = _select_scenario(rows, scenario)
    return {
        "forecast_run_id": str(run_id),
        "scenario_name": row.scenario_name,
        "scenario_kind": row.scenario_kind,
        "complete": row.complete,
        "forecast": sanitize_evidence(row.forecast_json),
        "disclosures": list(FORECAST_DISCLOSURES),
    }


@router.get("/forecasts/runs/{run_id}/funding")
def get_run_funding(
    run_id: UUID,
    _user: Reader,
    db: DB,
    scenario: str | None = None,
):
    try:
        _, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    row = _select_scenario(rows, scenario)
    return {
        "forecast_run_id": str(run_id),
        "scenario_name": row.scenario_name,
        "funding": row.funding_json,
        "disclosures": list(FORECAST_DISCLOSURES),
    }


@router.get("/forecasts/runs/{run_id}/sensitivity")
def get_run_sensitivity(
    run_id: UUID,
    _user: Reader,
    db: DB,
    scenario: str | None = None,
):
    try:
        _, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    row = _select_scenario(rows, scenario)
    return {
        "forecast_run_id": str(run_id),
        "scenario_name": row.scenario_name,
        "sensitivity": sanitize_evidence(row.sensitivity_json)
        if row.sensitivity_json
        else None,
    }


@router.get("/forecasts/runs/{run_id}/reconciliation")
def get_run_reconciliation(
    run_id: UUID,
    _user: Reader,
    db: DB,
    scenario: str | None = None,
):
    try:
        _, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    row = _select_scenario(rows, scenario)
    return {
        "forecast_run_id": str(run_id),
        "scenario_name": row.scenario_name,
        "readiness": sanitize_evidence(row.readiness_json),
        "reconciliations": [
            {"end": y["end"], "status": y["status"], "checks": y["reconciliation"]}
            for y in row.forecast_json["years"]
        ],
        "disclosures": list(FORECAST_DISCLOSURES),
    }


@router.get("/forecasts/runs/{run_id}/valuation-readiness")
def get_run_valuation_readiness(
    run_id: UUID,
    _user: Reader,
    db: DB,
    scenario: str | None = None,
):
    from backend.app.analysis.forecast import Forecast, HistoricalInputs
    from backend.app.analysis.valuation import valuation_readiness

    try:
        fc_run, rows = get_forecast_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError(str(exc)) from exc
    row = _select_scenario(rows, scenario)
    ver = db.get(ForecastConfigVersion, fc_run.config_version_id)
    assert ver is not None
    history = HistoricalInputs.model_validate(ver.historical_snapshot_json)
    model = Forecast.model_validate(row.forecast_json)
    vr = valuation_readiness(history, model)
    return {
        "forecast_run_id": str(run_id),
        "scenario_name": row.scenario_name,
        "readiness": vr.model_dump(mode="json"),
        "disclosures": list(VALUATION_DISCLOSURES),
    }


# ---- Valuation ----
@router.post(
    "/valuations/runs",
    response_model=JobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_valuation_run(
    body: ValuationRunSubmitRequest,
    user: Analyst,
    db: DB,
):
    if db.get(Company, body.company_id) is None:
        raise NotFoundError("Company not found")
    if body.valuation_nature == "market_calibrated" and body.target_comparable is None:
        raise BadRequestError(
            "market_calibrated valuation requires a sourced target_comparable market snapshot"
        )
    if body.forecast_run_id is not None:
        fc_run = db.get(ForecastRun, body.forecast_run_id)
        if fc_run is None:
            raise NotFoundError("Referenced forecast run not found")
        ver = db.get(ForecastConfigVersion, fc_run.config_version_id)
        cfg = db.get(ForecastConfig, ver.config_id) if ver else None
        if cfg is None or cfg.company_id != body.company_id:
            raise BadRequestError("Forecast run does not belong to requested company")
        if cfg.currency != body.currency:
            raise BadRequestError("Valuation currency must match forecast run currency")
    payload = {
        "request": body.model_dump(mode="json", exclude={"idempotency_key"}),
    }
    job = _enqueue_job(
        db,
        user=user,
        job_type="valuation_run",
        payload=payload,
        idempotency_key=body.idempotency_key,
    )
    return JobAcceptedResponse(
        job_id=job.id,
        job_type=job.job_type,
        status=job.status,
        idempotency_key=job.idempotency_key,
    )


@router.get(
    "/valuations/runs",
    response_model=PageResponse[ValuationRunResponse],
)
def list_valuations(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    forecast_run_id: UUID | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(ValuationRun)
    count_stmt = select(func.count(ValuationRun.id))
    if company_id is not None:
        stmt = stmt.where(ValuationRun.company_id == company_id)
        count_stmt = count_stmt.where(ValuationRun.company_id == company_id)
    if forecast_run_id is not None:
        stmt = stmt.where(ValuationRun.forecast_run_id == forecast_run_id)
        count_stmt = count_stmt.where(ValuationRun.forecast_run_id == forecast_run_id)
    total = db.scalar(count_stmt) or 0
    rows = list(
        db.scalars(
            stmt.order_by(ValuationRun.created_at.desc()).limit(limit).offset(offset)
        )
    )
    return PageResponse(
        items=[_valuation_response(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/valuations/runs/{run_id}", response_model=ValuationRunResponse)
def get_valuation(run_id: UUID, _user: Reader, db: DB):
    row = db.get(ValuationRun, run_id)
    if row is None:
        raise NotFoundError("Valuation run not found")
    return _valuation_response(row)


@router.get("/valuations/runs/{run_id}/sensitivity")
def get_valuation_sensitivity(run_id: UUID, _user: Reader, db: DB):
    row = db.get(ValuationRun, run_id)
    if row is None:
        raise NotFoundError("Valuation run not found")
    return {
        "valuation_run_id": str(row.id),
        "valuation_nature": row.valuation_nature,
        "sensitivity": sanitize_evidence(row.sensitivity_json)
        if row.sensitivity_json
        else None,
        "disclosures": list(VALUATION_DISCLOSURES),
    }
