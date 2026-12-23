"""Authenticated analysis runs and typed, paginated result views."""

from collections import defaultdict
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, get_db, require_roles
from backend.app.core.errors import (
    AppError,
    BadRequestError,
    ConflictError,
    NotFoundError,
)
from backend.app.db.models import (
    AnalysisRun,
    Company,
    Document,
    MetricResultRow,
    PeerComparisonRow,
    TrendResultRow,
    User,
    ValidationResultRow,
    WarningSignalRow,
)
from backend.app.schemas.analysis import Evidence, PreparedField
from backend.app.schemas.analysis_api import (
    AnalysisRequest,
    AnalysisRunResponse,
    CalculationResponse,
    ObservationRevision,
    PreparedStatementResponse,
    ResultFilters,
    ResultItem,
    RunStatus,
    SourceEvidenceEntry,
    SourceEvidenceResponse,
    TrendItem,
    TrendKind,
)
from backend.app.schemas.api import PageResponse
from backend.app.schemas.peers import PeerMetricComparison
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.trends import (
    CAGRResult,
    ConsistencyIssue,
    ProfitVsCashResult,
    TrendSeriesSummary,
    YoYChange,
)
from backend.app.schemas.validation import ValidationResult
from backend.app.schemas.warnings import WarningSignal
from backend.app.schemas.working_capital import WorkingCapitalResult
from backend.app.services.analysis import (
    AnalysisConflictError,
    AnalysisFailedError,
    AnalysisInputError,
    get_snapshot_fields,
    run_analysis,
)

router = APIRouter(prefix="/analysis-runs", tags=["analysis"])
Reader = Annotated[User, Depends(get_current_user)]
Analyst = Annotated[User, Depends(require_roles("analyst", "admin"))]
DB = Annotated[Session, Depends(get_db)]
Filters = Annotated[ResultFilters, Query()]


def run_or_404(db, run_id, *, complete=False):
    run = db.get(AnalysisRun, run_id)
    if run is None:
        raise NotFoundError("Analysis run not found")
    if complete and run.status != "completed":
        raise ConflictError("Analysis results are available only for completed runs")
    return run


def run_response(run):
    metadata = run.input_hashes_json or {}
    params = run.parameters_json or {}
    fields = AnalysisRequest.model_fields
    safe_params = {
        k: v for k, v in params.items() if k in fields and k != "idempotency_key"
    }
    return AnalysisRunResponse(
        id=run.id,
        run_type=run.run_type,
        status=run.status,
        created_by=run.created_by,
        created_at=run.created_at,
        threshold_version=run.threshold_version,
        input_fingerprint=metadata.get("fingerprint"),
        artifact_hashes=metadata.get("artifact_hashes", {}),
        parameters=AnalysisRequest.model_validate(safe_params) if safe_params else None,
        summary=run.summary_json,
    )


def safe_path(value):
    # Source identity remains the hash, filename and page/cell. Hide host-specific paths.
    win = PureWindowsPath(value)
    posix = PurePosixPath(value)
    if (
        win.drive
        or win.is_absolute()
        or posix.is_absolute()
        or ".." in win.parts
        or ".." in posix.parts
    ):
        return win.name or posix.name
    return value


def public_evidence(e: Evidence) -> Evidence:
    return e.model_copy(
        update={
            "document_path": safe_path(e.document_path),
            "export_path": safe_path(e.export_path),
        }
    )


def public_field(field: PreparedField) -> PreparedField:
    return field.model_copy(
        update={"evidence": tuple(public_evidence(e) for e in field.evidence)}
    )


def validate_result(row):
    r = ValidationResult.model_validate(row.payload_json)
    return r.model_copy(
        update={
            "inputs": tuple(
                i.model_copy(update={"field": public_field(i.field)}) for i in r.inputs
            )
        }
    )


TREND_MODELS = {
    "series": TrendSeriesSummary,
    "yoy": YoYChange,
    "cagr": CAGRResult,
    "profit_vs_cash": ProfitVsCashResult,
    "consistency": ConsistencyIssue,
}


def trend_result(row):
    return TREND_MODELS[row.kind].model_validate(row.payload_json)


@router.post(
    "", response_model=AnalysisRunResponse, status_code=status.HTTP_201_CREATED
)
def start_analysis(body: AnalysisRequest, user: Analyst, db: DB):
    try:
        run = run_analysis(db, actor_id=user.id, **body.model_dump())
    except AnalysisInputError as error:
        raise BadRequestError(str(error), code="invalid_analysis_input") from error
    except AnalysisConflictError as error:
        raise ConflictError(str(error), code="analysis_conflict") from error
    except AnalysisFailedError as error:
        raise AppError(
            "Analysis failed; inspect the run status",
            code="analysis_failed",
            details={"run_id": str(error.run_id)},
        ) from error
    return run_response(run)


@router.get("", response_model=PageResponse[AnalysisRunResponse])
def list_runs(
    _: Reader,
    db: DB,
    run_status: RunStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    stmt = select(AnalysisRun)
    if run_status:
        stmt = stmt.where(AnalysisRun.status == run_status)
    count = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return PageResponse(
        items=[run_response(r) for r in rows], total=count, limit=limit, offset=offset
    )


@router.get("/{run_id}", response_model=AnalysisRunResponse)
def get_run(run_id: UUID, _: Reader, db: DB):
    return run_response(run_or_404(db, run_id))


def company_name(db, company_id):
    if company_id is None:
        return None
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError("Company not found")
    return company.legal_name


def standard_matches(value, requested):
    return requested is None or value == (
        None if requested.upper() == "UNCONFIRMED" else requested.upper()
    )


@router.get(
    "/{run_id}/statements", response_model=PageResponse[PreparedStatementResponse]
)
def statements(run_id: UUID, filters: Filters, _: Reader, db: DB):
    run = run_or_404(db, run_id, complete=True)
    company = company_name(db, filters.company_id)
    groups = defaultdict(list)
    for key, field in get_snapshot_fields(run).items():
        if (
            (company and key.basis.company != company)
            or (filters.scope and key.basis.scope != filters.scope)
            or not standard_matches(key.basis.standard, filters.standard)
            or (filters.currency and key.basis.currency != filters.currency)
            or (filters.period_end and key.end != filters.period_end)
            or (filters.metric_code and key.code != filters.metric_code)
            or (filters.status and field.status.lower() != filters.status.lower())
        ):
            continue
        groups[key.basis, key.statement, key.start, key.end].append(field)
    ordered = sorted(
        groups, key=lambda x: (x[0].model_dump_json(), x[3], str(x[2]), x[1])
    )
    items = []
    for key in ordered[filters.offset : filters.offset + filters.limit]:
        basis, statement, start, end = key
        items.append(
            PreparedStatementResponse(
                basis=basis,
                statement_type=statement,
                start=start,
                end=end,
                fields=tuple(
                    public_field(f)
                    for f in sorted(groups[key], key=lambda f: f.key.code)
                ),
            )
        )
    return PageResponse(
        items=items, total=len(groups), limit=filters.limit, offset=filters.offset
    )


def result_page(db, run_id, model, filters, columns, *, where=(), serialize):
    """Filter and count in SQL; only materialize the requested page."""
    run_or_404(db, run_id, complete=True)
    stmt = select(model).where(model.run_id == run_id, *where)
    for name in (
        "company_id",
        "period_end",
        "scope",
        "standard",
        "currency",
        "status",
        "metric_code",
    ):
        value = getattr(filters, name)
        if value is None:
            continue
        column = columns.get(name)
        if column is None:
            raise BadRequestError(f"Filter '{name}' is not supported for this result")
        if name == "company_id" and model is ValidationResultRow:
            value = company_name(db, value)
        if name == "standard":
            value = value.upper()
            stmt = stmt.where(
                column.is_(None) if value == "UNCONFIRMED" else column == value
            )
        else:
            stmt = stmt.where(column == value)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    ordering = [columns["period_end"].desc()] if "period_end" in columns else []
    rows = db.scalars(
        stmt.order_by(*ordering, model.id).limit(filters.limit).offset(filters.offset)
    ).all()
    return PageResponse(
        items=[serialize(row) for row in rows],
        total=total,
        limit=filters.limit,
        offset=filters.offset,
    )


@router.get(
    "/{run_id}/validations", response_model=PageResponse[ResultItem[ValidationResult]]
)
def validations(run_id: UUID, filters: Filters, _: Reader, db: DB):
    m = ValidationResultRow
    columns = {
        "company_id": m.basis_json["company"].as_string(),
        "scope": m.basis_json["scope"].as_string(),
        "standard": m.basis_json["standard"].as_string(),
        "currency": m.basis_json["currency"].as_string(),
        "period_end": m.period_end,
        "status": m.status,
        "metric_code": m.rule_id,
    }
    return result_page(
        db,
        run_id,
        m,
        filters,
        columns,
        serialize=lambda r: ResultItem(id=r.id, result=validate_result(r)),
    )


def metric_page(db, run_id, filters, stage, group=None):
    m = MetricResultRow
    where = [m.stage == stage]
    if group:
        where.append(m.category_or_group == group)
    columns = {
        name: getattr(m, name)
        for name in (
            "company_id",
            "scope",
            "standard",
            "currency",
            "period_end",
            "status",
            "metric_code",
        )
    }
    contract = RatioResult if stage == "3C" else WorkingCapitalResult
    return result_page(
        db,
        run_id,
        m,
        filters,
        columns,
        where=where,
        serialize=lambda r: ResultItem(
            id=r.id, result=contract.model_validate(r.payload_json)
        ),
    )


@router.get("/{run_id}/ratios", response_model=PageResponse[ResultItem[RatioResult]])
def ratios(run_id: UUID, filters: Filters, _: Reader, db: DB):
    return metric_page(db, run_id, filters, "3C")


@router.get(
    "/{run_id}/working-capital",
    response_model=PageResponse[ResultItem[WorkingCapitalResult]],
)
def working_capital(run_id: UUID, filters: Filters, _: Reader, db: DB):
    return metric_page(db, run_id, filters, "3D", "working_capital")


@router.get(
    "/{run_id}/cash-flow", response_model=PageResponse[ResultItem[WorkingCapitalResult]]
)
def cash_flow(run_id: UUID, filters: Filters, _: Reader, db: DB):
    return metric_page(db, run_id, filters, "3D", "cash_flow")


@router.get("/{run_id}/trends", response_model=PageResponse[TrendItem])
def trends(
    run_id: UUID, filters: Filters, _: Reader, db: DB, kind: TrendKind | None = None
):
    m = TrendResultRow
    columns = {
        name: getattr(m, name)
        for name in (
            "company_id",
            "scope",
            "standard",
            "currency",
            "status",
            "metric_code",
        )
    }
    columns["period_end"] = m.end_end
    return result_page(
        db,
        run_id,
        m,
        filters,
        columns,
        where=(m.kind == kind,) if kind else (),
        serialize=lambda r: TrendItem(id=r.id, kind=r.kind, result=trend_result(r)),
    )


def warning_page(db, run_id, filters, kind):
    m = WarningSignalRow
    columns = {
        "company_id": m.company_id,
        "period_end": m.period_end,
        "scope": m.payload_json["basis"]["scope"].as_string(),
        "standard": m.payload_json["basis"]["standard"].as_string(),
        "currency": m.payload_json["basis"]["currency"].as_string(),
        "status": m.status,
        "metric_code": m.rule_id,
    }
    return result_page(
        db,
        run_id,
        m,
        filters,
        columns,
        where=(m.signal_kind == kind,),
        serialize=lambda r: ResultItem(
            id=r.id, result=WarningSignal.model_validate(r.payload_json)
        ),
    )


@router.get(
    "/{run_id}/financial-risk-warnings",
    response_model=PageResponse[ResultItem[WarningSignal]],
)
def risk_warnings(run_id: UUID, filters: Filters, _: Reader, db: DB):
    return warning_page(db, run_id, filters, "financial_risk")


@router.get(
    "/{run_id}/data-quality-warnings",
    response_model=PageResponse[ResultItem[WarningSignal]],
)
def data_quality_warnings(run_id: UUID, filters: Filters, _: Reader, db: DB):
    return warning_page(db, run_id, filters, "data_quality")


@router.get(
    "/{run_id}/peer-comparisons",
    response_model=PageResponse[ResultItem[PeerMetricComparison]],
)
def peer_comparisons(run_id: UUID, filters: Filters, _: Reader, db: DB):
    m = PeerComparisonRow
    columns = {
        "company_id": m.target_company_id,
        "period_end": m.period_end,
        "scope": m.scope,
        "standard": m.reference_standard,
        "currency": m.currency,
        "status": m.comparison_quality,
        "metric_code": m.metric_code,
    }
    return result_page(
        db,
        run_id,
        m,
        filters,
        columns,
        serialize=lambda r: ResultItem(
            id=r.id, result=PeerMetricComparison.model_validate(r.payload_json)
        ),
    )


@router.get("/{run_id}/source-evidence", response_model=SourceEvidenceResponse)
def source_evidence(
    run_id: UUID,
    _: Reader,
    db: DB,
    observation_id: str = Query(min_length=1, max_length=256),
):
    run = run_or_404(db, run_id, complete=True)
    entries = [
        SourceEvidenceEntry(
            key=key,
            field_status=f.status,
            selected=e.observation_id == f.selected_id,
            evidence=public_evidence(e),
        )
        for key, f in get_snapshot_fields(run).items()
        for e in f.evidence
        if e.observation_id == observation_id
        or (e.correction and observation_id in e.correction.previous_observation_ids)
    ]
    if not entries:
        raise NotFoundError("Observation was not found in the analysis snapshot")
    sha = entries[0].evidence.document_sha256
    document_id = db.scalar(select(Document.id).where(Document.sha256 == sha))
    row_ids = {e.evidence.observation_id.split(":", 1)[-1] for e in entries}
    for entry in entries:
        if entry.evidence.correction:
            row_ids.update(
                i.split(":", 1)[-1]
                for i in entry.evidence.correction.previous_observation_ids
            )
    revisions = [
        ObservationRevision.model_validate(version)
        for version in run.input_hashes_json.get("snapshot", {}).get(
            "observation_versions", []
        )
        if version["document_id"] == str(document_id)
        and version["source_row_id"] in row_ids
    ]
    return SourceEvidenceResponse(
        observation_id=observation_id, entries=entries, revisions=revisions
    )


@router.get("/{run_id}/calculations/{result_id}", response_model=CalculationResponse)
def calculation(run_id: UUID, result_id: UUID, _: Reader, db: DB):
    run_or_404(db, run_id, complete=True)
    for model, stage, decode in (
        (ValidationResultRow, "3B", validate_result),
        (
            MetricResultRow,
            None,
            lambda r: (
                RatioResult if r.stage == "3C" else WorkingCapitalResult
            ).model_validate(r.payload_json),
        ),
        (TrendResultRow, "3E", trend_result),
        (
            WarningSignalRow,
            "3F",
            lambda r: WarningSignal.model_validate(r.payload_json),
        ),
        (
            PeerComparisonRow,
            "3G",
            lambda r: PeerMetricComparison.model_validate(r.payload_json),
        ),
    ):
        row = db.scalar(
            select(model).where(model.run_id == run_id, model.id == result_id)
        )
        if row is not None:
            return CalculationResponse(
                id=row.id,
                stage=stage or row.stage,
                kind=row.kind if stage == "3E" else None,
                result=decode(row),
            )
    raise NotFoundError("Calculation was not found in the analysis run")
