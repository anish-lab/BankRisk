"""Application orchestration service for corporate banking credit assessments (Phase 4 D2)."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.analysis.credit import (
    BorrowingCapacityInput,
    CreditThresholds,
    ExistingDebtSchedule,
    ProposedFacility,
    assess_creditworthiness,
    load_credit_thresholds,
)
from backend.app.analysis.credit_recommendation import build_credit_recommendation
from backend.app.analysis.credit_risk import (
    ECL_DISCLAIMER,
    CollateralInput,
    ScenarioEclItem,
    compute_collateral_recovery,
    credit_risk_sensitivity,
    multi_period_expected_loss,
    scenario_weighted_expected_loss,
)
from backend.app.analysis.forecast import Forecast, Input
from backend.app.analysis.forecast_readiness import ForecastReadiness
from backend.app.analysis.forecast_scenarios import Funding, Scenario, ScenarioResult
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    pricing_sensitivity,
    solve_loan_pricing,
)
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    LoanSchedule,
    LoanTerms,
    assess_loan_affordability,
    build_amortization_schedule,
)
from backend.app.db.credit_repository import (
    DEFAULT_DISCLOSURES,
    append_credit_config_version,
    create_credit_config,
    persist_credit_assessment_run,
)
from backend.app.db.forecast_repository import get_forecast_run
from backend.app.db.models import (
    AnalysisRun,
    Company,
    CreditConfig,
    CreditConfigVersion,
    ForecastConfig,
    ForecastConfigVersion,
    MetricResultRow,
    WarningSignalRow,
)
from backend.app.schemas.analysis import Basis
from backend.app.schemas.credit_api import (
    CREDIT_DISCLOSURES,
    CreditConfigCreateRequest,
    CreditConfigVersionCreateRequest,
    CreditInputPayload,
    CreditReadinessResponse,
    CreditRunSubmitRequest,
)
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.warnings import WarningSignal
from backend.app.schemas.working_capital import WorkingCapitalResult
from backend.app.services.forecast_valuation import sanitize_evidence


class CreditServiceError(ValueError):
    pass


class CreditNotFoundError(CreditServiceError):
    pass


class CreditConflictError(CreditServiceError):
    pass


class CreditValidationError(CreditServiceError):
    pass


def _to_input(payload: CreditInputPayload) -> Input:
    parts = [payload.methodology.strip(), f"provenance={payload.provenance}"]
    if payload.source_reference:
        parts.append(f"source={payload.source_reference.strip()}")
    return Input(
        value=payload.value,
        source="manual",
        status="user_supplied",
        methodology=" | ".join(parts),
    )


def _input_from_dict(data: dict[str, Any] | None) -> Input | None:
    if data is None:
        return None
    return _to_input(CreditInputPayload.model_validate(data))


def _validate_references(
    db: Session,
    *,
    company: Company,
    scope: str,
    standard: str | None,
    currency: str,
    period_end: date,
    analysis_run_id: UUID | None,
    forecast_run_id: UUID | None,
) -> None:
    if analysis_run_id is not None:
        run = db.get(AnalysisRun, analysis_run_id)
        if run is None:
            raise CreditNotFoundError("Referenced analysis run not found")
        if run.status != "completed":
            raise CreditValidationError("Referenced analysis run must be completed")
        # Check company & currency compatibility across persisted metrics if present.
        metrics = list(
            db.scalars(
                select(MetricResultRow)
                .where(
                    MetricResultRow.run_id == analysis_run_id,
                    MetricResultRow.company_id == company.id,
                )
                .limit(25)
            )
        )
        if not metrics:
            # Also check whether the run belongs strictly to another company.
            other = db.scalar(
                select(MetricResultRow.company_id)
                .where(MetricResultRow.run_id == analysis_run_id)
                .limit(1)
            )
            if other is not None:
                raise CreditValidationError(
                    "Referenced analysis run does not belong to the requested company"
                )
        else:
            currencies = {m.currency.upper() for m in metrics}
            if currency.upper() not in currencies:
                raise CreditValidationError(
                    f"Currency {currency.upper()} does not match analysis run currencies {sorted(currencies)}"
                )
            matching_scope = [m for m in metrics if m.scope == scope]
            if not matching_scope:
                raise CreditValidationError(
                    f"Scope '{scope}' not found in referenced analysis run"
                )
            if standard is not None:
                stds = {m.standard for m in matching_scope if m.standard is not None}
                if stds and standard not in stds:
                    raise CreditValidationError(
                        f"Accounting standard '{standard}' does not match analysis run standards {sorted(stds)}"
                    )

    if forecast_run_id is not None:
        try:
            fc_run, _ = get_forecast_run(db, forecast_run_id)
        except LookupError as exc:
            raise CreditNotFoundError("Referenced forecast run not found") from exc
        ver = db.get(ForecastConfigVersion, fc_run.config_version_id)
        cfg = db.get(ForecastConfig, ver.config_id) if ver else None
        if cfg is None:
            raise CreditNotFoundError("Forecast configuration for run not found")
        if cfg.company_id != company.id:
            raise CreditValidationError(
                "Referenced forecast run does not belong to the requested company"
            )
        if cfg.currency.upper() != currency.upper():
            raise CreditValidationError(
                f"Forecast run currency ({cfg.currency}) does not match credit config currency ({currency})"
            )
        if cfg.scope != scope:
            raise CreditValidationError(
                f"Forecast run scope ({cfg.scope}) does not match credit config scope ({scope})"
            )
        if standard is not None and cfg.standard is not None and cfg.standard != standard:
            raise CreditValidationError(
                f"Forecast run standard ({cfg.standard}) does not match credit config standard ({standard})"
            )


def _pack_config_sections(
    *,
    thresholds: dict[str, Any],
    direct_metrics: dict[str, Any],
    existing_debt_schedule: Any | None,
    borrowing_input: Any | None,
    proposed_loan: Any | None,
    covenants: Any | None,
    risk_and_collateral: Any | None,
    economics: Any | None,
    scenarios: list[str],
    amount_unit: str,
    lease_accounting_provisional: bool,
) -> dict[str, Any]:
    if thresholds:
        try:
            CreditThresholds.model_validate(thresholds)
        except Exception as exc:
            raise CreditValidationError(f"Invalid credit thresholds: {exc}") from exc
    sched_dict = (
        existing_debt_schedule.model_dump(mode="json")
        if existing_debt_schedule is not None
        else {}
    )
    # Persist non-core orchestration options cleanly inside existing JSON columns without schema changes.
    sched_dict["_amount_unit"] = amount_unit
    if borrowing_input is not None:
        sched_dict["_borrowing_input"] = borrowing_input.model_dump(mode="json")
    if direct_metrics:
        sched_dict["_direct_metrics"] = {
            k: v.model_dump(mode="json") for k, v in direct_metrics.items()
        }
    if lease_accounting_provisional:
        sched_dict["_lease_accounting_provisional"] = True

    return {
        "thresholds": thresholds,
        "existing_debt_schedule": sched_dict,
        "proposed_loan": proposed_loan.model_dump(mode="json")
        if proposed_loan is not None
        else None,
        "covenants": covenants.model_dump(mode="json") if covenants is not None else {},
        "risk_and_collateral": risk_and_collateral.model_dump(mode="json")
        if risk_and_collateral is not None
        else {},
        "economics": economics.model_dump(mode="json") if economics is not None else {},
        "scenarios": [{"name": name} for name in scenarios],
    }


def create_credit_config_from_request(
    db: Session,
    req: CreditConfigCreateRequest,
    *,
    actor_id: UUID | None,
) -> tuple[CreditConfig, CreditConfigVersion]:
    company = db.get(Company, req.company_id)
    if company is None:
        raise CreditNotFoundError("Company not found")
    _validate_references(
        db,
        company=company,
        scope=req.scope,
        standard=req.standard,
        currency=req.currency,
        period_end=req.period_end,
        analysis_run_id=req.analysis_run_id,
        forecast_run_id=req.forecast_run_id,
    )
    packed = _pack_config_sections(
        thresholds=req.thresholds,
        direct_metrics=req.direct_metrics,
        existing_debt_schedule=req.existing_debt_schedule,
        borrowing_input=req.borrowing_input,
        proposed_loan=req.proposed_loan,
        covenants=req.covenants,
        risk_and_collateral=req.risk_and_collateral,
        economics=req.economics,
        scenarios=req.scenarios,
        amount_unit=req.amount_unit,
        lease_accounting_provisional=req.lease_accounting_provisional,
    )
    return create_credit_config(
        db,
        company_id=company.id,
        name=req.name,
        scope=req.scope,
        standard=req.standard,
        currency=req.currency,
        period_end=req.period_end,
        analysis_run_id=req.analysis_run_id,
        forecast_run_id=req.forecast_run_id,
        change_reason=req.change_reason,
        actor_id=actor_id,
        **packed,
    )


def append_credit_config_version_from_request(
    db: Session,
    config_id: UUID,
    req: CreditConfigVersionCreateRequest,
    *,
    actor_id: UUID | None,
) -> CreditConfigVersion:
    cfg = db.get(CreditConfig, config_id)
    if cfg is None:
        raise CreditNotFoundError("Credit configuration not found")
    company = db.get(Company, cfg.company_id)
    assert company is not None
    _validate_references(
        db,
        company=company,
        scope=cfg.scope,
        standard=cfg.standard,
        currency=cfg.currency,
        period_end=cfg.period_end,
        analysis_run_id=req.analysis_run_id,
        forecast_run_id=req.forecast_run_id,
    )
    packed = _pack_config_sections(
        thresholds=req.thresholds,
        direct_metrics=req.direct_metrics,
        existing_debt_schedule=req.existing_debt_schedule,
        borrowing_input=req.borrowing_input,
        proposed_loan=req.proposed_loan,
        covenants=req.covenants,
        risk_and_collateral=req.risk_and_collateral,
        economics=req.economics,
        scenarios=req.scenarios,
        amount_unit=req.amount_unit,
        lease_accounting_provisional=req.lease_accounting_provisional,
    )
    return append_credit_config_version(
        db,
        config_id=config_id,
        analysis_run_id=req.analysis_run_id,
        forecast_run_id=req.forecast_run_id,
        change_reason=req.change_reason,
        actor_id=actor_id,
        **packed,
    )


def _get_config_and_version(
    db: Session, config_id: UUID, version: int | None
) -> tuple[CreditConfig, CreditConfigVersion]:
    cfg = db.get(CreditConfig, config_id)
    if cfg is None:
        raise CreditNotFoundError("Credit configuration not found")
    target_ver = version if version is not None else cfg.current_version
    ver = db.scalar(
        select(CreditConfigVersion).where(
            CreditConfigVersion.config_id == config_id,
            CreditConfigVersion.version == target_ver,
        )
    )
    if ver is None:
        raise CreditNotFoundError(
            f"Credit configuration version {target_ver} not found"
        )
    return cfg, ver


def _count_provenance(obj: Any, counts: dict[str, int]) -> None:
    if isinstance(obj, dict):
        prov = obj.get("provenance")
        if isinstance(prov, str) and prov in counts:
            counts[prov] += 1
        for k, v in obj.items():
            if k != "provenance":
                _count_provenance(v, counts)
    elif isinstance(obj, list):
        for item in obj:
            _count_provenance(item, counts)


def compute_credit_readiness(
    db: Session, config_id: UUID, *, version: int | None = None
) -> CreditReadinessResponse:
    cfg, ver = _get_config_and_version(db, config_id, version)
    company = db.get(Company, cfg.company_id)
    basis = {
        "company": company.legal_name if company else str(cfg.company_id),
        "scope": cfg.scope,
        "standard": cfg.standard,
        "currency": cfg.currency,
    }
    sched_json = ver.existing_debt_schedule_json or {}
    has_sched = bool(
        sched_json.get("principal_repayments")
        or sched_json.get("interest_payments")
    )
    has_loan = ver.proposed_loan_json is not None
    risk_json = ver.risk_and_collateral_json or {}
    has_pd = bool(risk_json.get("pd_values"))
    has_lgd_coll = bool(
        risk_json.get("lgd_values") or risk_json.get("collateral") is not None
    )
    econ_json = ver.economics_json or {}
    has_econ = bool(
        econ_json.get("cost_of_funds_rate")
        and econ_json.get("annual_operating_cost")
    )

    missing: list[str] = []
    if ver.analysis_run_id is None and not sched_json.get("_direct_metrics"):
        missing.append("historical_analysis_run_or_direct_metrics")
    if ver.forecast_run_id is None:
        missing.append("forecast_run_id")
    if not has_sched:
        missing.append("existing_debt_schedule")
    if not has_loan:
        missing.append("proposed_loan")
    if not has_pd:
        missing.append("pd_values")
    if not has_lgd_coll:
        missing.append("lgd_values_or_collateral")
    if not has_econ:
        missing.append("bank_economics")

    counts = {
        "sourced_contractual": 0,
        "hypothetical_assumption": 0,
        "user_supplied": 0,
    }
    for blob in (
        sched_json,
        ver.proposed_loan_json or {},
        risk_json,
        econ_json,
    ):
        _count_provenance(blob, counts)

    limitations = [
        "Missing debt schedules, PD, LGD and collateral are never defaulted to zero.",
        "Hypothetical assumptions are strictly distinguished from sourced contractual evidence.",
        "Illustrative creditworthiness tiers are NOT calibrated ratings or lending approvals.",
    ]
    if sched_json.get("_lease_accounting_provisional"):
        limitations.append(
            "Provisional Ind AS 116 lease accounting flag is set on this configuration."
        )
    if ver.forecast_run_id is not None:
        limitations.append(
            "Forecast-derived CFADS remains a proxy (cfads_proxy) retaining interest tax shields when tax_rate > 0."
        )

    return CreditReadinessResponse(
        config_id=cfg.id,
        version=ver.version,
        config_sha256=ver.config_sha256,
        basis=basis,
        period_end=cfg.period_end,
        amount_unit=sched_json.get("_amount_unit", "units"),
        ready_for_full_assessment=len(missing) == 0,
        has_analysis_run=ver.analysis_run_id is not None,
        has_forecast_run=ver.forecast_run_id is not None,
        has_existing_debt_schedule=has_sched,
        has_proposed_loan=has_loan,
        has_pd_inputs=has_pd,
        has_lgd_or_collateral=has_lgd_coll,
        has_bank_economics=has_econ,
        missing_inputs=missing,
        provenance_summary=counts,
        limitations=limitations,
        disclosures=list(CREDIT_DISCLOSURES),
    )


def _load_historical_evidence(
    db: Session,
    *,
    analysis_run_id: UUID | None,
    company_id: UUID,
    basis: Basis,
    period_end: date,
) -> tuple[list[RatioResult], list[WorkingCapitalResult], list[WarningSignal]]:
    if analysis_run_id is None:
        return [], [], []
    metric_rows = list(
        db.scalars(
            select(MetricResultRow).where(
                MetricResultRow.run_id == analysis_run_id,
                MetricResultRow.company_id == company_id,
                MetricResultRow.scope == basis.scope,
                MetricResultRow.currency == basis.currency,
                MetricResultRow.period_end == period_end,
            )
        )
    )
    ratios: list[RatioResult] = []
    wc: list[WorkingCapitalResult] = []
    for row in metric_rows:
        if row.stage == "3C":
            ratios.append(RatioResult.model_validate(row.payload_json))
        elif row.stage == "3D" and row.category_or_group == "working_capital":
            wc.append(WorkingCapitalResult.model_validate(row.payload_json))

    warning_rows = list(
        db.scalars(
            select(WarningSignalRow).where(
                WarningSignalRow.run_id == analysis_run_id,
                WarningSignalRow.company_id == company_id,
            )
        )
    )
    warnings = [WarningSignal.model_validate(w.payload_json) for w in warning_rows]
    return ratios, wc, warnings


def _load_forecast_scenarios(
    db: Session,
    *,
    forecast_run_id: UUID | None,
    selected_names: list[str],
) -> tuple[ScenarioResult, ...]:
    if forecast_run_id is None:
        return ()
    _, rows = get_forecast_run(db, forecast_run_id)
    if selected_names:
        wanted = set(selected_names)
        rows = [r for r in rows if r.scenario_name in wanted]
        if not rows:
            raise CreditNotFoundError(
                f"Requested scenarios {sorted(wanted)} not found in forecast run"
            )
    results: list[ScenarioResult] = []
    for r in rows:
        results.append(
            ScenarioResult(
                scenario=Scenario.model_validate(r.scenario_json),
                forecast=Forecast.model_validate(r.forecast_json),
                readiness=ForecastReadiness.model_validate(r.readiness_json),
                funding=Funding.model_validate(r.funding_json),
                comparison=tuple(r.comparison_json),
            )
        )
    return tuple(results)


def _build_existing_debt_schedule(data: dict[str, Any]) -> ExistingDebtSchedule | None:
    if not (
        data.get("principal_repayments")
        or data.get("interest_payments")
        or data.get("lease_obligations")
    ):
        return None
    return ExistingDebtSchedule(
        principal_repayments={
            date.fromisoformat(k): _to_input(CreditInputPayload.model_validate(v))
            for k, v in (data.get("principal_repayments") or {}).items()
        },
        interest_payments={
            date.fromisoformat(k): _to_input(CreditInputPayload.model_validate(v))
            for k, v in (data.get("interest_payments") or {}).items()
        },
        lease_obligations={
            date.fromisoformat(k): _to_input(CreditInputPayload.model_validate(v))
            for k, v in (data.get("lease_obligations") or {}).items()
        },
        leases_already_in_principal_or_interest=bool(
            data.get("leases_already_in_principal_or_interest", False)
        ),
        source_note=str(data.get("source_note") or "Explicitly supplied debt schedule"),
    )


def _build_borrowing_input(data: dict[str, Any] | None) -> BorrowingCapacityInput | None:
    if not data:
        return None
    fac = data["proposed_facility"]
    return BorrowingCapacityInput(
        min_dscr=_to_input(CreditInputPayload.model_validate(data["min_dscr"])),
        min_interest_coverage=_to_input(
            CreditInputPayload.model_validate(data["min_interest_coverage"])
        ),
        max_debt_to_ebitda=_to_input(
            CreditInputPayload.model_validate(data["max_debt_to_ebitda"])
        ),
        min_operating_cash=_to_input(
            CreditInputPayload.model_validate(data["min_operating_cash"])
        ),
        proposed_facility=ProposedFacility(
            annual_interest_rate=_to_input(
                CreditInputPayload.model_validate(fac["annual_interest_rate"])
            ),
            tenure_years=int(fac["tenure_years"]),
            repayment_convention=fac.get("repayment_convention", "straight_line_annual"),
        ),
        existing_debt=_input_from_dict(data.get("existing_debt")),
        existing_principal_service=_input_from_dict(
            data.get("existing_principal_service")
        ),
        existing_interest_service=_input_from_dict(
            data.get("existing_interest_service")
        ),
        existing_lease_obligations=_input_from_dict(
            data.get("existing_lease_obligations")
        ),
        cfads_amount=_input_from_dict(data.get("cfads_amount")),
        cfads_is_proxy=bool(data.get("cfads_is_proxy", True)),
        ebitda_amount=_input_from_dict(data.get("ebitda_amount")),
        ebitda_is_proxy=bool(data.get("ebitda_is_proxy", True)),
        ebit_amount=_input_from_dict(data.get("ebit_amount")),
        projected_closing_cash_before_new_debt=_input_from_dict(
            data.get("projected_closing_cash_before_new_debt")
        ),
        financing_requirement=_input_from_dict(data.get("financing_requirement")),
        adverse_cfads=_input_from_dict(data.get("adverse_cfads")),
        adverse_ebitda=_input_from_dict(data.get("adverse_ebitda")),
        adverse_ebit=_input_from_dict(data.get("adverse_ebit")),
        adverse_closing_cash=_input_from_dict(data.get("adverse_closing_cash")),
    )


def _compute_credit_risk_section(
    *,
    schedule: LoanSchedule | None,
    risk_data: dict[str, Any],
) -> tuple[dict[str, Any], tuple[Decimal, ...] | None, tuple[Decimal, ...] | None]:
    """Compute collateral recovery, multi-period ECL, scenario-weighted ECL & sensitivity."""
    if not risk_data:
        return (
            {
                "status": "unavailable",
                "reason": "No PD, LGD or collateral inputs supplied",
                "disclaimer": ECL_DISCLAIMER,
            },
            None,
            None,
        )
    out: dict[str, Any] = {
        "pd_basis": risk_data.get("pd_basis", "conditional_hazard"),
        "provenance": risk_data.get("provenance", "hypothetical_assumption"),
        "provenance_note": risk_data.get("provenance_note"),
        "disclaimer": ECL_DISCLAIMER,
    }
    raw_pd = risk_data.get("pd_values")
    pd_vals = tuple(Decimal(str(v)) for v in raw_pd) if raw_pd else None
    raw_lgd = risk_data.get("lgd_values")
    lgd_vals = tuple(Decimal(str(v)) for v in raw_lgd) if raw_lgd else None
    coll_raw = risk_data.get("collateral")

    if lgd_vals is not None and coll_raw is not None:
        raise CreditValidationError(
            "Supply either lgd_values or collateral, not both (double-counting guard)"
        )

    exposures = (
        tuple(y.opening_principal for y in schedule.annual_summary)
        if schedule is not None
        else None
    )
    if coll_raw is not None and schedule is not None:
        coll = CollateralInput(
            market_value=_to_input(
                CreditInputPayload.model_validate(coll_raw["market_value"])
            ),
            haircut=_to_input(CreditInputPayload.model_validate(coll_raw["haircut"])),
            recovery_costs=_to_input(
                CreditInputPayload.model_validate(coll_raw["recovery_costs"])
            ),
            recovery_discount_rate=_input_from_dict(
                coll_raw.get("recovery_discount_rate")
            ),
            recovery_delay_years=Decimal(str(coll_raw.get("recovery_delay_years", 0))),
        )
        coll_res = compute_collateral_recovery(schedule.terms.principal, coll)
        out["collateral_recovery"] = coll_res.model_dump(mode="json")
        if coll_res.implied_lgd is not None and pd_vals is not None:
            lgd_vals = tuple(coll_res.implied_lgd for _ in pd_vals)
            out["lgd_source"] = "collateral_derived"
    elif lgd_vals is not None:
        out["lgd_source"] = "manual"

    if exposures and pd_vals and lgd_vals:
        if len(pd_vals) != len(exposures) or len(lgd_vals) != len(exposures):
            raise CreditValidationError(
                f"PD/LGD lengths must match loan annual summary length ({len(exposures)})"
            )
        raw_disc = risk_data.get("discount_rates")
        disc_rates = tuple(Decimal(str(v)) for v in raw_disc) if raw_disc else None
        ecl = multi_period_expected_loss(
            exposures=exposures,
            pd_values=pd_vals,
            pd_basis=out["pd_basis"],
            lgd_values=lgd_vals,
            discount_rates=disc_rates,
        )
        out["status"] = "computed"
        out["multi_period_ecl"] = ecl.model_dump(mode="json")

        weights = risk_data.get("scenario_ecl_weights") or []
        if weights:
            items = []
            for w in weights:
                w_ecl = multi_period_expected_loss(
                    exposures=exposures,
                    pd_values=tuple(Decimal(str(v)) for v in w["pd_values"]),
                    pd_basis=out["pd_basis"],
                    lgd_values=tuple(Decimal(str(v)) for v in w["lgd_values"]),
                    discount_rates=disc_rates,
                )
                items.append(
                    ScenarioEclItem(
                        name=w["name"],
                        probability=Decimal(str(w["probability"])),
                        expected_loss=w_ecl.total_undiscounted_el,
                        cumulative_pd=w_ecl.final_cumulative_pd,
                    )
                )
            out["scenario_weighted_ecl"] = scenario_weighted_expected_loss(
                items
            ).model_dump(mode="json")

        driver = risk_data.get("risk_sensitivity_driver")
        sens_vals = risk_data.get("risk_sensitivity_values") or []
        if driver and sens_vals:
            pts = credit_risk_sensitivity(
                base_ead=exposures[0],
                base_pd=pd_vals[0],
                base_lgd=lgd_vals[0],
                driver=driver,
                values=[Decimal(str(v)) for v in sens_vals],
            )
            out["risk_sensitivity"] = [p.model_dump(mode="json") for p in pts]
    else:
        out["status"] = "unavailable"
        out["reason"] = "Loan schedule, PD and LGD/collateral are all required for multi-period ECL"
        if pd_vals is None:
            out["pd_values"] = None
        if lgd_vals is None:
            out["lgd_values"] = None

    return out, pd_vals, lgd_vals


def execute_credit_assessment_job(
    db: Session,
    *,
    config_id: UUID,
    request_data: dict[str, Any],
    actor_id: UUID | None,
    idempotency_key: str | None = None,
    before_commit: Callable[[Session, Any], None] | None = None,
):
    """Resolve immutable snapshots, execute Blocks A-C engines with no held locks, persist atomically."""
    req = CreditRunSubmitRequest.model_validate(request_data)

    # Phase 1: short read-only snapshot resolution (no row locks held during calculation).
    cfg, ver = _get_config_and_version(db, config_id, req.version)
    company = db.get(Company, cfg.company_id)
    if company is None:
        raise CreditNotFoundError("Company not found")

    basis = Basis(
        company=company.legal_name,
        scope=cfg.scope,
        standard=cfg.standard,
        currency=cfg.currency,
    )
    thresholds = (
        CreditThresholds.model_validate(ver.thresholds_json)
        if ver.thresholds_json
        else load_credit_thresholds()
    )
    ratios, wc, warnings = _load_historical_evidence(
        db,
        analysis_run_id=ver.analysis_run_id,
        company_id=company.id,
        basis=basis,
        period_end=cfg.period_end,
    )
    selected_names = [s["name"] for s in (ver.scenarios_json or []) if "name" in s]
    scenario_results = _load_forecast_scenarios(
        db,
        forecast_run_id=ver.forecast_run_id,
        selected_names=selected_names,
    )

    # Snapshot plain Python dicts so no ORM access is needed during heavy computation.
    sched_raw = dict(ver.existing_debt_schedule_json or {})
    loan_raw = dict(ver.proposed_loan_json) if ver.proposed_loan_json else None
    cov_raw = dict(ver.covenants_json or {})
    risk_raw = dict(ver.risk_and_collateral_json or {})
    econ_raw = dict(ver.economics_json or {})
    period_end = cfg.period_end
    company_id = company.id
    ver_id = ver.id

    # End read transaction cleanly so no DB locks remain open while engines run.
    db.rollback()

    # Phase 2: pure deterministic Blocks A-C computation.
    direct_raw = sched_raw.get("_direct_metrics") or {}
    direct_metrics = {
        code: (
            Decimal(str(m["value"])) if m.get("value") is not None else None,
            bool(m.get("is_proxy", False)),
            f"{m.get('source_note', '')} | provenance={m.get('provenance', 'hypothetical_assumption')}",
        )
        for code, m in direct_raw.items()
    }
    debt_schedule = _build_existing_debt_schedule(sched_raw)
    borrowing_input = _build_borrowing_input(sched_raw.get("_borrowing_input"))
    lease_prov = bool(sched_raw.get("_lease_accounting_provisional", False))

    credit_res = assess_creditworthiness(
        basis=basis,
        period_end=period_end,
        ratios=ratios,
        working_capital=wc,
        warnings=warnings,
        scenario_results=scenario_results,
        debt_schedule=debt_schedule,
        borrowing_input=borrowing_input,
        direct_metrics=direct_metrics or None,
        thresholds=thresholds,
        lease_accounting_provisional=lease_prov,
    )

    schedule: LoanSchedule | None = None
    affordability: AffordabilityResult | None = None
    if loan_raw is not None:
        loan_terms = LoanTerms(
            principal=Decimal(str(loan_raw["principal"])),
            annual_interest_rate=Decimal(str(loan_raw["annual_interest_rate"])),
            tenure_months=int(loan_raw["tenure_months"]),
            frequency=loan_raw["frequency"],
            origination_date=date.fromisoformat(loan_raw["origination_date"]),
            grace_periods=int(loan_raw.get("grace_periods", 0)),
            structure=loan_raw["structure"],
            upfront_fee=Decimal(str(loan_raw.get("upfront_fee", 0))),
            annual_commitment_fee=Decimal(str(loan_raw.get("annual_commitment_fee", 0))),
            monetary_quantum=Decimal(str(loan_raw.get("monetary_quantum", "0.01"))),
        )
        schedule = build_amortization_schedule(loan_terms)
        if scenario_results:
            affordability = assess_loan_affordability(
                schedule,
                scenario_results,
                debt_schedule,
                forecast_includes_proposed_debt=bool(
                    cov_raw.get("forecast_includes_proposed_debt", False)
                ),
                min_dscr=Decimal(str(cov_raw.get("min_dscr", "1.25"))),
                min_interest_coverage=Decimal(
                    str(cov_raw.get("min_interest_coverage", "2.50"))
                ),
                max_debt_to_ebitda=Decimal(
                    str(cov_raw.get("max_debt_to_ebitda", "3.50"))
                ),
                min_operating_cash=Decimal(
                    str(cov_raw.get("min_operating_cash", "0"))
                ),
            )
        else:
            affordability = AffordabilityResult(
                status="incomplete_missing_schedule",
                years=(),
                flags=("no_forecast_scenarios_supplied",),
            )

    risk_dict, pd_vals, lgd_vals = _compute_credit_risk_section(
        schedule=schedule, risk_data=risk_raw
    )

    pricing_res = None
    sensitivity_out: dict[str, Any] = {}
    if risk_dict.get("risk_sensitivity") is not None:
        sensitivity_out["credit_risk"] = {
            "driver": risk_raw.get("risk_sensitivity_driver"),
            "rows": risk_dict["risk_sensitivity"],
        }

    if (
        schedule is not None
        and pd_vals is not None
        and lgd_vals is not None
        and econ_raw.get("cost_of_funds_rate") is not None
        and econ_raw.get("annual_operating_cost") is not None
    ):
        econ = BankEconomicsInput(
            cost_of_funds_rate=_to_input(
                CreditInputPayload.model_validate(econ_raw["cost_of_funds_rate"])
            ),
            annual_operating_cost=_to_input(
                CreditInputPayload.model_validate(econ_raw["annual_operating_cost"])
            ),
            pd_values=pd_vals,
            pd_basis=risk_raw.get("pd_basis", "conditional_hazard"),
            lgd_values=lgd_vals,
            origination_cost=_input_from_dict(econ_raw.get("origination_cost")),
            tax_rate=_input_from_dict(econ_raw.get("tax_rate")),
            economic_capital_ratio=_input_from_dict(
                econ_raw.get("economic_capital_ratio")
            ),
            cost_of_capital_rate=_input_from_dict(
                econ_raw.get("cost_of_capital_rate")
            ),
            target_raroc=_input_from_dict(econ_raw.get("target_raroc")),
            discount_rate=_input_from_dict(econ_raw.get("discount_rate")),
        )
        max_rate = Decimal(str(econ_raw.get("max_rate", "0.50")))
        pricing_res = solve_loan_pricing(schedule.terms, econ, max_rate=max_rate)
        p_driver = econ_raw.get("pricing_sensitivity_driver")
        p_vals = econ_raw.get("pricing_sensitivity_values") or []
        if p_driver and p_vals:
            typed_vals = [
                v if p_driver == "structure" else Decimal(str(v)) for v in p_vals
            ]
            p_rows = pricing_sensitivity(schedule.terms, econ, p_driver, typed_vals)
            sensitivity_out["pricing"] = {
                "driver": p_driver,
                "rows": [r.model_dump(mode="json") for r in p_rows],
            }

    recommendation = build_credit_recommendation(
        credit=credit_res,
        affordability=affordability,
        pricing=pricing_res,
    )

    # Phase 3: atomic persistence + worker lease-fenced job completion.
    ver_ref = db.get(CreditConfigVersion, ver_id)
    assert ver_ref is not None
    try:
        run, _ = persist_credit_assessment_run(
            db,
            company_id=company_id,
            config_version=ver_ref,
            credit_assessment=credit_res,
            loan_schedule=schedule,
            affordability=affordability,
            credit_risk=risk_dict,
            pricing=pricing_res,
            sensitivity=sensitivity_out or None,
            recommendation=recommendation,
            disclosures=list(DEFAULT_DISCLOSURES),
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise CreditConflictError(str(exc)) from exc
    if before_commit is not None:
        before_commit(db, run)
    db.commit()
    return run


def build_evidence_envelope(
    ver: CreditConfigVersion, run_disclosures: list[str]
) -> dict[str, Any]:
    """Sanitized provenance & reference envelope without exposing private paths."""
    return sanitize_evidence(
        {
            "config_id": str(ver.config_id),
            "config_version": ver.version,
            "config_sha256": ver.config_sha256,
            "amount_unit": (ver.existing_debt_schedule_json or {}).get(
                "_amount_unit", "units"
            ),
            "analysis_run_id": str(ver.analysis_run_id)
            if ver.analysis_run_id
            else None,
            "forecast_run_id": str(ver.forecast_run_id)
            if ver.forecast_run_id
            else None,
            "disclosures": run_disclosures or list(CREDIT_DISCLOSURES),
        }
    )
