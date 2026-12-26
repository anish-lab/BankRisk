"""Preparation, privacy, pinning and lock-free execution for portfolio jobs (Phase 6 D2)."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from backend.app.analysis.portfolio_optimization import (
    OptimizationRequest,
    optimize_portfolio,
)
from backend.app.analysis.portfolio_risk import analyze_portfolio
from backend.app.analysis.portfolio_stress import (
    StressRequest,
    compare_stress,
    stress_sensitivity,
)
from backend.app.db.advisory_repository import MAX_INPUT_BYTES, _canonical_bytes
from backend.app.db.models import PortfolioConfig, PortfolioVersion, User
from backend.app.db.portfolio_repository import (
    AssessmentExecution,
    OptimizationExecution,
    PortfolioExecution,
    PreparedPortfolioExecution,
    SensitivityExecution,
    StressExecution,
    _public_evidence,
    load_portfolio_inputs,
    prepare_portfolio_execution,
)
from backend.app.schemas.portfolio_api import (
    AssessmentSubmitOptions,
    OptimizationSubmitOptions,
    PortfolioJobPin,
    PortfolioReadiness,
    PortfolioReadinessIssue,
    PortfolioSubmitExecution,
    SensitivitySubmitOptions,
    StressSubmitOptions,
)
from backend.app.services.advisory import public_advisory

PORTFOLIO_JOB_TYPE = "portfolio_run"
PORTFOLIO_DISCLOSURES = (
    "Portfolio risk, stress and optimization results are deterministic analytical aids — NOT credit approvals, regulatory capital filings, or binding lending commitments.",
    "Contractual and hypothetical exposures remain distinct. Missing borrower risk inputs keep complete portfolio expected loss unavailable rather than defaulting to zero.",
    "Economic stress shocks are deterministic scenario assumptions; they do not establish calibrated probabilities or IFRS 9 expected credit losses.",
    "Allocation optimization covers only the explicitly bounded discrete grid; truncated searches leave unvisited combinations untested.",
    "Portfolios are private to their owner and administrators. Private local paths, tokens and raw credentials are redacted from public responses.",
)


class PayloadTooLargeValidationError(ValueError):
    """Raised when a serialized portfolio request exceeds MAX_INPUT_BYTES (8 MiB)."""


def public_portfolio(value: Any) -> Any:
    """Redact private keys, tokens, credentials and local filesystem paths."""
    return public_advisory(_public_evidence(value))


def enforce_input_limit(payload: Any) -> None:
    if len(_canonical_bytes(payload)) > MAX_INPUT_BYTES:
        raise PayloadTooLargeValidationError(
            f"Portfolio payload exceeds the {MAX_INPUT_BYTES}-byte (8 MiB) limit"
        )


def is_portfolio_visible(config: PortfolioConfig, user: User) -> bool:
    return config.owner_id == user.id or user.role == "admin"


def build_portfolio_execution(
    version: PortfolioVersion,
    submit: PortfolioSubmitExecution,
) -> PortfolioExecution:
    """Attach the pinned immutable version's portfolio payload to execution options."""
    base = load_portfolio_inputs(version)
    if isinstance(submit, AssessmentSubmitOptions):
        return AssessmentExecution()
    if isinstance(submit, StressSubmitOptions):
        req = StressRequest(
            portfolio=base,
            facility_terms=submit.options.facility_terms,
            borrower_forecasts=submit.options.borrower_forecasts,
        )
        return StressExecution(
            request=req,
            scenarios=submit.scenarios,
            forecast_versions=submit.forecast_versions,
            metric=submit.metric,
        )
    if isinstance(submit, SensitivitySubmitOptions):
        req = StressRequest(
            portfolio=base,
            facility_terms=submit.options.facility_terms,
            borrower_forecasts=submit.options.borrower_forecasts,
        )
        return SensitivityExecution(
            request=req,
            template=submit.template,
            axes=submit.axes,
            forecast_versions=submit.forecast_versions,
            metric=submit.metric,
        )
    if isinstance(submit, OptimizationSubmitOptions):
        req = OptimizationRequest(
            portfolio=base,
            **submit.options.model_dump(mode="python"),
        )
        return OptimizationExecution(
            request=req,
            opportunity_borrowers=submit.opportunity_borrowers,
            forecast_versions=submit.forecast_versions,
            affordability_runs=submit.affordability_runs,
        )
    raise TypeError("Unsupported portfolio execution options")


def pin_portfolio_job(
    session: Session,
    *,
    config_id: UUID,
    version: PortfolioVersion,
    submit: PortfolioSubmitExecution,
    actor_id: UUID,
) -> PortfolioJobPin:
    execution = build_portfolio_execution(version, submit)
    raw_exec = execution.model_dump(mode="json")
    enforce_input_limit(raw_exec)
    prepared = prepare_portfolio_execution(
        session,
        config_id=config_id,
        version_id=version.id,
        execution=execution,
        actor_id=actor_id,
    )
    return PortfolioJobPin(
        config_id=prepared.config_id,
        config_version_id=prepared.version_id,
        version=prepared.version_number,
        config_sha256=prepared.config_sha256,
        kind=prepared.kind,
        engine_version=prepared.engine_version,
        input_sha256=prepared.input_sha256,
        execution=raw_exec,
    )


def resolve_portfolio_job(
    session: Session, pin: PortfolioJobPin, actor_id: UUID
) -> PreparedPortfolioExecution:
    from backend.app.db.portfolio_repository import _EXECUTION

    execution = _EXECUTION.validate_python(pin.execution)
    prepared = prepare_portfolio_execution(
        session,
        config_id=pin.config_id,
        version_id=pin.config_version_id,
        execution=execution,
        actor_id=actor_id,
    )
    if (
        prepared.version_number != pin.version
        or prepared.config_sha256 != pin.config_sha256
        or prepared.kind != pin.kind
        or prepared.engine_version != pin.engine_version
        or prepared.input_sha256 != pin.input_sha256
    ):
        raise ValueError("Portfolio job pin does not match the immutable version")
    return prepared


def execute_pinned_portfolio(
    prepared: PreparedPortfolioExecution,
    *,
    progress: Callable[[int, int], None] | None = None,
):
    """Run portfolio engines strictly outside DB transactions with optional progress."""
    execution = prepared.execution
    if isinstance(execution, AssessmentExecution):
        result = analyze_portfolio(prepared.base)
        if progress is not None:
            progress(1, 1)
        return result
    if isinstance(execution, StressExecution):
        return compare_stress(
            execution.request,
            execution.scenarios,
            metric=execution.metric,
            on_scenario=(
                (lambda _r, done, total: progress(done, total))
                if progress is not None
                else None
            ),
        )
    if isinstance(execution, SensitivityExecution):
        return stress_sensitivity(
            execution.request,
            execution.template,
            execution.axes,
            metric=execution.metric,
            on_scenario=(
                (lambda _r, done, total: progress(done, total))
                if progress is not None
                else None
            ),
        )
    if isinstance(execution, OptimizationExecution):
        return optimize_portfolio(
            execution.request,
            on_candidate=(
                (lambda _c, done, total: progress(done, total))
                if progress is not None
                else None
            ),
        )
    raise TypeError("Unsupported portfolio execution kind")


def portfolio_readiness(version: PortfolioVersion) -> PortfolioReadiness:
    base = load_portfolio_inputs(version)
    issues: list[PortfolioReadinessIssue] = []
    sources = version.source_snapshot_json or {}
    bound = set((sources.get("borrowers") or {}).keys())
    borrowers = {f.borrower_id for f in base.facilities}
    missing_risk: list[str] = []

    for f in base.facilities:
        has_pd = f.risk is not None and len(f.risk.pd) > 0
        has_lgd = (f.risk is not None and len(f.risk.lgd) > 0) or f.collateral is not None
        if not (has_pd and has_lgd):
            missing_risk.append(f.facility_id)
            issues.append(
                PortfolioReadinessIssue(
                    code="missing_credit_risk_inputs",
                    severity="warning",
                    message="Facility lacks complete PD and LGD/collateral; portfolio expected loss will remain partial.",
                    facility_id=f.facility_id,
                )
            )
        if f.maturity is None:
            issues.append(
                PortfolioReadinessIssue(
                    code="missing_maturity_date",
                    severity="info",
                    message="Facility maturity date is missing; maturity bucketing will mark it unknown.",
                    facility_id=f.facility_id,
                )
            )
        if f.sector is None or f.geography is None:
            issues.append(
                PortfolioReadinessIssue(
                    code="missing_classification",
                    severity="info",
                    message="Facility sector or geography is missing; concentration checks preserve unknown categories.",
                    facility_id=f.facility_id,
                )
            )

    unbound = sorted(borrowers - bound)
    if unbound:
        issues.append(
            PortfolioReadinessIssue(
                code="unbound_borrowers",
                severity="info",
                message=f"{len(unbound)} borrower(s) have no persisted company binding (allowed for standalone/synthetic portfolios).",
            )
        )

    if len({f.money for f in base.facilities}) > 1 and base.conversion is None:
        issues.append(
            PortfolioReadinessIssue(
                code="multi_currency_without_conversion",
                severity="warning",
                message="Multiple currencies/scales exist without explicit FX conversion; slices stay separated.",
            )
        )

    complete = bool(base.facilities) and len(missing_risk) == 0
    return PortfolioReadiness(
        config_id=version.config_id,
        version_id=version.id,
        version=version.version,
        config_sha256=version.config_sha256,
        valuation_date=version.valuation_date,
        reporting_basis={"currency": version.currency, "scale": version.amount_unit},
        facility_count=len(base.facilities),
        borrower_count=len(borrowers),
        bound_borrower_count=len(bound & borrowers),
        ready_for_complete_assessment=complete,
        ready_for_partial_assessment=bool(base.facilities),
        ready_for_stress_testing=bool(base.facilities),
        ready_for_optimization=True,
        missing_risk_facilities=missing_risk,
        issues=issues,
        disclosures=list(PORTFOLIO_DISCLOSURES),
    )
