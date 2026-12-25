"""Authenticated, versioned APIs for corporate banking credit assessments (Phase 4 D2)."""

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
from backend.app.db.credit_repository import (
    get_credit_assessment_run,
    get_credit_config,
)
from backend.app.db.models import (
    AuditEvent,
    Company,
    CreditAssessmentRun,
    CreditConfig,
    CreditConfigVersion,
    ProcessingJob,
    User,
)
from backend.app.schemas.api import PageResponse
from backend.app.schemas.credit_api import (
    CREDIT_DISCLOSURES,
    CreditAssessmentRunResponse,
    CreditAssessmentRunSummaryResponse,
    CreditConfigCreateRequest,
    CreditConfigResponse,
    CreditConfigVersionCreateRequest,
    CreditConfigVersionResponse,
    CreditJobAcceptedResponse,
    CreditReadinessResponse,
    CreditRunSubmitRequest,
    CreditSectionResponse,
    ResultSection,
)
from backend.app.services.credit_assessment import (
    CreditConflictError,
    CreditNotFoundError,
    CreditServiceError,
    CreditValidationError,
    append_credit_config_version_from_request,
    build_evidence_envelope,
    compute_credit_readiness,
    create_credit_config_from_request,
)
from backend.app.services.forecast_valuation import sanitize_evidence

router = APIRouter(prefix="/credit-assessments", tags=["credit-assessments"])
Reader = Annotated[User, Depends(get_current_user)]
Analyst = Annotated[User, Depends(require_roles("analyst", "admin"))]
DB = Annotated[Session, Depends(get_db)]


def _map_credit_error(exc: Exception) -> None:
    if isinstance(exc, CreditNotFoundError):
        raise NotFoundError(str(exc)) from exc
    if isinstance(exc, CreditConflictError):
        raise ConflictError(str(exc)) from exc
    if isinstance(exc, (CreditValidationError, ValueError)):
        raise BadRequestError(str(exc)) from exc
    raise exc


def _version_response(ver: CreditConfigVersion) -> CreditConfigVersionResponse:
    return CreditConfigVersionResponse(
        id=ver.id,
        config_id=ver.config_id,
        version=ver.version,
        supersedes_id=ver.supersedes_id,
        config_sha256=ver.config_sha256,
        analysis_run_id=ver.analysis_run_id,
        forecast_run_id=ver.forecast_run_id,
        thresholds=sanitize_evidence(ver.thresholds_json),
        existing_debt_schedule=sanitize_evidence(ver.existing_debt_schedule_json),
        proposed_loan=sanitize_evidence(ver.proposed_loan_json)
        if ver.proposed_loan_json is not None
        else None,
        covenants=sanitize_evidence(ver.covenants_json),
        risk_and_collateral=sanitize_evidence(ver.risk_and_collateral_json),
        economics=sanitize_evidence(ver.economics_json),
        scenarios=sanitize_evidence(ver.scenarios_json),
        amount_unit=(ver.existing_debt_schedule_json or {}).get(
            "_amount_unit", "units"
        ),
        change_reason=ver.change_reason,
        created_by=ver.created_by,
        created_at=ver.created_at,
    )


def _run_summary(run: CreditAssessmentRun) -> CreditAssessmentRunSummaryResponse:
    return CreditAssessmentRunSummaryResponse(
        id=run.id,
        config_version_id=run.config_version_id,
        company_id=run.company_id,
        engine_version=run.engine_version,
        currency=run.currency,
        period_end=run.period_end,
        aggregate_status=run.aggregate_status,
        aggregate_score=run.aggregate_score,
        illustrative_tier=run.illustrative_tier,
        borrowing_capacity_status=run.borrowing_capacity_status,
        max_affordable_borrowing=run.max_affordable_borrowing,
        total_expected_credit_loss=run.total_expected_credit_loss,
        raroc=run.raroc,
        break_even_rate=run.break_even_rate,
        target_raroc_rate=run.target_raroc_rate,
        recommendation_status=run.recommendation_status,
        created_by=run.created_by,
        created_at=run.created_at,
    )


def _run_response(db: Session, run: CreditAssessmentRun) -> CreditAssessmentRunResponse:
    ver = db.get(CreditConfigVersion, run.config_version_id)
    disclosures = list(run.disclosures_json or CREDIT_DISCLOSURES)
    evidence = (
        build_evidence_envelope(ver, disclosures)
        if ver is not None
        else {"disclosures": disclosures}
    )
    return CreditAssessmentRunResponse(
        **_run_summary(run).model_dump(),
        input_sha256=run.input_sha256,
        credit_assessment=sanitize_evidence(run.credit_assessment_json),
        loan_schedule=sanitize_evidence(run.loan_schedule_json)
        if run.loan_schedule_json is not None
        else None,
        affordability=sanitize_evidence(run.affordability_json)
        if run.affordability_json is not None
        else None,
        credit_risk=sanitize_evidence(run.credit_risk_json)
        if run.credit_risk_json is not None
        else None,
        pricing=sanitize_evidence(run.pricing_json)
        if run.pricing_json is not None
        else None,
        sensitivity=sanitize_evidence(run.sensitivity_json)
        if run.sensitivity_json is not None
        else None,
        recommendation=sanitize_evidence(run.recommendation_json)
        if run.recommendation_json is not None
        else None,
        disclosures=disclosures,
        evidence=evidence,
    )


def _enqueue_credit_job(
    db: Session,
    *,
    user: User,
    payload: dict,
    idempotency_key: str | None,
) -> ProcessingJob:
    job_type = "credit_assessment_run"
    if idempotency_key:
        with serialize_mutation(db, f"bankrisk:credit-job:{user.id}:{idempotency_key}"):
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


# ---- Configuration Management ----
@router.post(
    "/configs",
    response_model=CreditConfigResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_config(body: CreditConfigCreateRequest, user: Analyst, db: DB):
    existing = db.scalar(
        select(CreditConfig).where(
            CreditConfig.company_id == body.company_id,
            CreditConfig.name == body.name.strip(),
        )
    )
    if existing is not None:
        raise ConflictError("A credit configuration with this name already exists")
    try:
        cfg, _ = create_credit_config_from_request(db, body, actor_id=user.id)
    except (CreditServiceError, ValueError) as exc:
        db.rollback()
        _map_credit_error(exc)
    db.commit()
    cfg, versions = get_credit_config(db, cfg.id)
    return CreditConfigResponse(
        id=cfg.id,
        company_id=cfg.company_id,
        name=cfg.name,
        scope=cfg.scope,
        standard=cfg.standard,
        currency=cfg.currency,
        period_end=cfg.period_end,
        current_version=cfg.current_version,
        created_by=cfg.created_by,
        created_at=cfg.created_at,
        versions=[_version_response(v) for v in versions],
    )


@router.get("/configs", response_model=PageResponse[CreditConfigResponse])
def list_configs(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(CreditConfig)
    count_stmt = select(func.count(CreditConfig.id))
    if company_id is not None:
        stmt = stmt.where(CreditConfig.company_id == company_id)
        count_stmt = count_stmt.where(CreditConfig.company_id == company_id)
    total = int(db.scalar(count_stmt) or 0)
    configs = list(
        db.scalars(
            stmt.order_by(CreditConfig.created_at.desc()).limit(limit).offset(offset)
        )
    )
    return PageResponse(
        items=[
            CreditConfigResponse(
                id=c.id,
                company_id=c.company_id,
                name=c.name,
                scope=c.scope,
                standard=c.standard,
                currency=c.currency,
                period_end=c.period_end,
                current_version=c.current_version,
                created_by=c.created_by,
                created_at=c.created_at,
                versions=[],
            )
            for c in configs
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/configs/{config_id}", response_model=CreditConfigResponse)
def retrieve_config(config_id: UUID, _user: Reader, db: DB):
    try:
        cfg, versions = get_credit_config(db, config_id)
    except LookupError as exc:
        raise NotFoundError("Credit configuration not found") from exc
    return CreditConfigResponse(
        id=cfg.id,
        company_id=cfg.company_id,
        name=cfg.name,
        scope=cfg.scope,
        standard=cfg.standard,
        currency=cfg.currency,
        period_end=cfg.period_end,
        current_version=cfg.current_version,
        created_by=cfg.created_by,
        created_at=cfg.created_at,
        versions=[_version_response(v) for v in versions],
    )


@router.post(
    "/configs/{config_id}/versions",
    response_model=CreditConfigVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def append_version(
    config_id: UUID,
    body: CreditConfigVersionCreateRequest,
    user: Analyst,
    db: DB,
):
    try:
        ver = append_credit_config_version_from_request(
            db, config_id, body, actor_id=user.id
        )
    except (CreditServiceError, ValueError) as exc:
        db.rollback()
        _map_credit_error(exc)
    db.commit()
    db.refresh(ver)
    return _version_response(ver)


@router.get("/configs/{config_id}/readiness", response_model=CreditReadinessResponse)
def config_readiness(
    config_id: UUID,
    _user: Reader,
    db: DB,
    version: int | None = Query(default=None, ge=1),
):
    try:
        return compute_credit_readiness(db, config_id, version=version)
    except CreditServiceError as exc:
        _map_credit_error(exc)


# ---- Execution & History ----
@router.post(
    "/configs/{config_id}/runs",
    response_model=CreditJobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_credit_run(
    config_id: UUID,
    body: CreditRunSubmitRequest,
    user: Analyst,
    db: DB,
):
    cfg = db.get(CreditConfig, config_id)
    if cfg is None:
        raise NotFoundError("Credit configuration not found")
    target_version = body.version if body.version is not None else cfg.current_version
    ver = db.scalar(
        select(CreditConfigVersion).where(
            CreditConfigVersion.config_id == config_id,
            CreditConfigVersion.version == target_version,
        )
    )
    if ver is None:
        raise NotFoundError(f"Credit configuration version {target_version} not found")
    company = db.get(Company, cfg.company_id)
    if company is None:
        raise NotFoundError("Company not found")

    payload = {
        "config_id": str(config_id),
        "request": body.model_dump(mode="json", exclude={"idempotency_key"})
        | {"version": target_version},
    }
    job = _enqueue_credit_job(
        db,
        user=user,
        payload=payload,
        idempotency_key=body.idempotency_key,
    )
    run_id = (job.result_json or {}).get("credit_assessment_run_id")
    return CreditJobAcceptedResponse(
        job_id=job.id,
        job_type=job.job_type,
        status=job.status,
        config_id=config_id,
        version=target_version,
        credit_assessment_run_id=UUID(run_id) if run_id else None,
    )


@router.get("/runs", response_model=PageResponse[CreditAssessmentRunSummaryResponse])
def list_runs(
    _user: Reader,
    db: DB,
    company_id: UUID | None = None,
    config_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(CreditAssessmentRun)
    count_stmt = select(func.count(CreditAssessmentRun.id))
    if company_id is not None:
        stmt = stmt.where(CreditAssessmentRun.company_id == company_id)
        count_stmt = count_stmt.where(CreditAssessmentRun.company_id == company_id)
    if config_id is not None:
        stmt = stmt.join(
            CreditConfigVersion,
            CreditAssessmentRun.config_version_id == CreditConfigVersion.id,
        ).where(CreditConfigVersion.config_id == config_id)
        count_stmt = count_stmt.join(
            CreditConfigVersion,
            CreditAssessmentRun.config_version_id == CreditConfigVersion.id,
        ).where(CreditConfigVersion.config_id == config_id)
    total = int(db.scalar(count_stmt) or 0)
    runs = list(
        db.scalars(
            stmt.order_by(CreditAssessmentRun.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return PageResponse(
        items=[_run_summary(r) for r in runs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/runs/{run_id}", response_model=CreditAssessmentRunResponse)
def retrieve_run(run_id: UUID, _user: Reader, db: DB):
    try:
        run = get_credit_assessment_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError("Credit assessment run not found") from exc
    return _run_response(db, run)


@router.get(
    "/runs/{run_id}/sections/{section}", response_model=CreditSectionResponse
)
def retrieve_run_section(
    run_id: UUID, section: ResultSection, _user: Reader, db: DB
):
    try:
        run = get_credit_assessment_run(db, run_id)
    except LookupError as exc:
        raise NotFoundError("Credit assessment run not found") from exc

    disclosures = list(run.disclosures_json or CREDIT_DISCLOSURES)
    ver = db.get(CreditConfigVersion, run.config_version_id)
    ca = sanitize_evidence(run.credit_assessment_json)
    section_map: dict[str, dict | None] = {
        "creditworthiness": ca,
        "debt-capacity": {
            "debt_servicing": ca.get("debt_servicing", []),
            "borrowing_capacity": ca.get("borrowing_capacity"),
            "readiness": ca.get("readiness"),
        },
        "loan-schedule": sanitize_evidence(run.loan_schedule_json)
        if run.loan_schedule_json is not None
        else None,
        "affordability": sanitize_evidence(run.affordability_json)
        if run.affordability_json is not None
        else None,
        "credit-risk": sanitize_evidence(run.credit_risk_json)
        if run.credit_risk_json is not None
        else None,
        "pricing": sanitize_evidence(run.pricing_json)
        if run.pricing_json is not None
        else None,
        "sensitivity": sanitize_evidence(run.sensitivity_json)
        if run.sensitivity_json is not None
        else None,
        "recommendation": sanitize_evidence(run.recommendation_json)
        if run.recommendation_json is not None
        else None,
        "evidence": build_evidence_envelope(ver, disclosures)
        if ver is not None
        else {"disclosures": disclosures},
    }
    return CreditSectionResponse(
        run_id=run.id,
        section=section,
        engine_version=run.engine_version,
        currency=run.currency,
        period_end=run.period_end,
        data=section_map[section],
        disclosures=disclosures,
    )
