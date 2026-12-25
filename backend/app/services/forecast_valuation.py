"""Application service connecting forecast/valuation engines, DB persistence and worker jobs."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.analysis.forecast import (
    Forecast,
    HistoricalInputs,
    Input,
    forecast,
    historical_inputs,
)
from backend.app.analysis.forecast_readiness import readiness
from backend.app.analysis.forecast_scenarios import (
    Scenario,
    Sensitivity,
    SensitivityAxis,
    compare_scenarios,
    illustrative_scenarios,
    sensitivity,
)
from backend.app.analysis.valuation import (
    ComparableCompanyInput,
    EquityBridgeInputs,
    MarketSnapshot,
    TerminalInputs,
    ValuationAxis,
    WaccInputs,
    comparable_valuation,
    dcf_sensitivity,
    dcf_valuation,
    valuation_readiness,
)
from backend.app.db.forecast_repository import (
    append_forecast_config_version,
    create_forecast_config,
    get_forecast_run,
    persist_forecast_run,
    persist_valuation_run,
)
from backend.app.db.models import (
    AnalysisRun,
    Company,
    ForecastConfig,
    ForecastConfigVersion,
    ForecastRun,
    ForecastScenarioResultRow,
)
from backend.app.schemas.analysis import Basis
from backend.app.schemas.forecast_api import (
    ComparableCompanyPayload,
    ForecastConfigCreateRequest,
    ForecastConfigVersionCreateRequest,
    ForecastRunSubmitRequest,
    ManualInputPayload,
    ValuationRunSubmitRequest,
)
from backend.app.services.analysis import get_snapshot_fields


class FVError(ValueError):
    pass


class FVNotFoundError(FVError):
    pass


class FVConflictError(FVError):
    pass


class FVValidationError(FVError):
    pass


def _to_input(payload: ManualInputPayload) -> Input:
    note = payload.methodology.strip()
    if payload.source_reference:
        note = f"{note} | Source: {payload.source_reference.strip()}"
    return Input(
        value=payload.value,
        source="manual",
        status="user_supplied",
        methodology=note,
    )


def sanitize_evidence(obj: Any) -> Any:
    """Recursively strip private local filesystem paths from serialized outputs."""
    if isinstance(obj, dict):
        return {
            k: sanitize_evidence(v)
            for k, v in obj.items()
            if k not in {"document_path", "export_path", "storage_path"}
        }
    if isinstance(obj, list):
        return [sanitize_evidence(item) for item in obj]
    return obj


def _load_historical_inputs(
    db: Session,
    *,
    company: Company,
    basis: Basis,
    opening_end,
    analysis_run_id: UUID | None,
) -> HistoricalInputs:
    if analysis_run_id is None:
        return HistoricalInputs(
            basis=basis,
            end=opening_end,
            opening={},
            suggestions={},
            unavailable={},
        )
    run = db.get(AnalysisRun, analysis_run_id)
    if run is None:
        raise FVNotFoundError("Referenced analysis run not found")
    if run.status != "completed":
        raise FVConflictError("Referenced analysis run is not completed")
    fields = get_snapshot_fields(run)
    matching = [f for f in fields if f.key.basis == basis]
    if not matching:
        raise FVValidationError(
            "Analysis run contains no prepared fields matching the requested company/scope/standard/currency"
        )
    return historical_inputs(matching, basis, opening_end)


def _resolve_scenarios(
    name: str,
    annual: list[dict[str, Input]],
    raw_scenarios,
    use_suggestions: bool,
    use_illustrative: bool,
    history: HistoricalInputs,
) -> list[Scenario]:
    if raw_scenarios:
        scenarios = [
            Scenario(
                name=s.name,
                kind=s.kind,
                annual=tuple(
                    {k: _to_input(v) for k, v in y.items()} for y in s.annual
                ),
                use_suggestions=s.use_suggestions,
                illustration=s.illustration,
            )
            for s in raw_scenarios
        ]
    else:
        base = Scenario(
            name=f"{name} Base",
            kind="base",
            annual=tuple(annual),
            use_suggestions=use_suggestions,
        )
        scenarios = (
            [s for s in illustrative_scenarios(base, history=history) if s.kind != "custom"]
            if use_illustrative
            else [base]
        )
    if len({s.name for s in scenarios}) != len(scenarios):
        raise FVValidationError("Scenario names must be distinct")
    if any(len(s.annual) != len(annual) for s in scenarios):
        raise FVValidationError("All scenarios must share the configuration horizon")
    return scenarios


def create_config_from_request(
    db: Session, body: ForecastConfigCreateRequest, *, actor_id: UUID | None
) -> tuple[ForecastConfig, ForecastConfigVersion]:
    company = db.get(Company, body.company_id)
    if company is None:
        raise FVNotFoundError("Company not found")
    basis = Basis(
        company=company.legal_name,
        scope=body.scope,
        standard=body.standard,
        currency=body.currency,
    )
    history = _load_historical_inputs(
        db,
        company=company,
        basis=basis,
        opening_end=body.opening_end,
        analysis_run_id=body.analysis_run_id,
    )
    opening_overrides = {k: _to_input(v) for k, v in body.opening_overrides.items()}
    annual = [{k: _to_input(v) for k, v in y.items()} for y in body.annual_assumptions]
    try:
        scenarios = _resolve_scenarios(
            body.name,
            annual,
            body.scenarios,
            body.use_suggestions,
            body.use_illustrative_scenarios,
            history,
        )
        return create_forecast_config(
            db,
            company_id=company.id,
            name=body.name,
            history=history,
            opening_overrides=opening_overrides,
            annual_assumptions=annual,
            scenarios=scenarios,
            use_suggestions=body.use_suggestions,
            monetary_quantum=body.monetary_quantum,
            minimum_cash=body.minimum_cash,
            analysis_run_id=body.analysis_run_id,
            change_reason=body.change_reason,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise FVValidationError(str(exc)) from exc


def add_config_version_from_request(
    db: Session,
    config_id: UUID,
    body: ForecastConfigVersionCreateRequest,
    *,
    actor_id: UUID | None,
) -> ForecastConfigVersion:
    config = db.get(ForecastConfig, config_id)
    if config is None:
        raise FVNotFoundError("Forecast configuration not found")
    if len(body.annual_assumptions) != config.horizon_years:
        raise FVValidationError("Horizon must match existing configuration")
    company = db.get(Company, config.company_id)
    assert company is not None
    basis = Basis(
        company=company.legal_name,
        scope=config.scope,
        standard=config.standard,
        currency=config.currency,
    )
    history = _load_historical_inputs(
        db,
        company=company,
        basis=basis,
        opening_end=config.opening_end,
        analysis_run_id=body.analysis_run_id,
    )
    opening_overrides = {k: _to_input(v) for k, v in body.opening_overrides.items()}
    annual = [{k: _to_input(v) for k, v in y.items()} for y in body.annual_assumptions]
    try:
        scenarios = _resolve_scenarios(
            config.name,
            annual,
            body.scenarios,
            body.use_suggestions,
            body.use_illustrative_scenarios,
            history,
        )
        return append_forecast_config_version(
            db,
            config_id=config_id,
            history=history,
            opening_overrides=opening_overrides,
            annual_assumptions=annual,
            scenarios=scenarios,
            use_suggestions=body.use_suggestions,
            monetary_quantum=body.monetary_quantum,
            minimum_cash=body.minimum_cash,
            analysis_run_id=body.analysis_run_id,
            change_reason=body.change_reason,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise FVValidationError(str(exc)) from exc


def get_config_version(
    db: Session, config_id: UUID, version_num: int | None = None
) -> tuple[ForecastConfig, ForecastConfigVersion]:
    config = db.get(ForecastConfig, config_id)
    if config is None:
        raise FVNotFoundError("Forecast configuration not found")
    target = version_num if version_num is not None else config.current_version
    ver = db.scalar(
        select(ForecastConfigVersion).where(
            ForecastConfigVersion.config_id == config_id,
            ForecastConfigVersion.version == target,
        )
    )
    if ver is None:
        raise FVNotFoundError(f"Configuration version {target} not found")
    return config, ver


def _hydrate_version(ver: ForecastConfigVersion):
    history = HistoricalInputs.model_validate(ver.historical_snapshot_json)
    opening_overrides = {
        k: Input.model_validate(v) for k, v in ver.opening_overrides_json.items()
    }
    scenarios = [Scenario.model_validate(s) for s in ver.scenarios_json]
    min_cash = (
        [Decimal(v) for v in ver.minimum_cash_json]
        if ver.minimum_cash_json is not None
        else None
    )
    return history, opening_overrides, scenarios, min_cash


def compute_config_readiness(
    db: Session, config_id: UUID, version_num: int | None = None
):
    config, ver = get_config_version(db, config_id, version_num)
    history, opening_overrides, scenarios, _ = _hydrate_version(ver)
    base = scenarios[0]
    model = forecast(
        history,
        base.annual,
        opening_overrides=opening_overrides,
        use_suggestions=base.use_suggestions,
        monetary_quantum=ver.monetary_quantum,
    )
    return config, ver, history, readiness(history, model)


def execute_forecast_job(
    db: Session,
    *,
    config_id: UUID,
    request_data: dict[str, Any],
    actor_id: UUID | None,
    idempotency_key: str | None = None,
    before_commit: Callable[[Session, ForecastRun], None] | None = None,
) -> ForecastRun:
    """Execute forecast/scenario/sensitivity compute and persist atomically."""
    req = ForecastRunSubmitRequest.model_validate(request_data)
    _, ver = get_config_version(db, config_id, req.version)
    history, opening_overrides, scenarios, min_cash = _hydrate_version(ver)

    results = compare_scenarios(
        history,
        scenarios,
        opening_overrides=opening_overrides,
        minimum_cash=min_cash,
    )
    scen_by_name = {s.name: s for s in scenarios}
    sens_map: dict[str, Sensitivity] = {}
    for spec in req.sensitivities:
        target_scen = scen_by_name.get(spec.scenario_name)
        if target_scen is None:
            raise FVValidationError(
                f"Sensitivity scenario '{spec.scenario_name}' not found in configuration"
            )
        axes = [
            SensitivityAxis(
                assumption=a.assumption,
                start=a.start,
                stop=a.stop,
                step=a.step,
                year=a.year,
            )
            for a in spec.axes
        ]
        sens_map[spec.scenario_name] = sensitivity(
            history,
            target_scen,
            axes,
            spec.outcome,
            year=spec.year,
            opening_overrides=opening_overrides,
            minimum_cash=min_cash,
        )

    try:
        run, _ = persist_forecast_run(
            db,
            config_version=ver,
            scenario_results=results,
            sensitivities=sens_map,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise FVConflictError(str(exc)) from exc
    if before_commit is not None:
        before_commit(db, run)
    db.commit()
    return run


def _to_comparable(payload: ComparableCompanyPayload) -> ComparableCompanyInput:
    m = payload.market
    return ComparableCompanyInput(
        market=MarketSnapshot(
            basis=Basis(
                company=m.company,
                scope=m.scope,
                standard=m.standard,
                currency=m.currency,
            ),
            valuation_date=m.valuation_date,
            period_end=m.period_end,
            source=m.source,
            share_price=_to_input(m.share_price) if m.share_price else None,
            diluted_shares=_to_input(m.diluted_shares) if m.diluted_shares else None,
            market_cap=_to_input(m.market_cap) if m.market_cap else None,
            net_debt=_to_input(m.net_debt) if m.net_debt else None,
            minority_interest=_to_input(m.minority_interest)
            if m.minority_interest
            else None,
            preferred_equity=_to_input(m.preferred_equity)
            if m.preferred_equity
            else None,
            enterprise_value=_to_input(m.enterprise_value)
            if m.enterprise_value
            else None,
        ),
        revenue=_to_input(payload.revenue) if payload.revenue else None,
        ebitda_proxy=_to_input(payload.ebitda_proxy) if payload.ebitda_proxy else None,
        net_income=_to_input(payload.net_income) if payload.net_income else None,
        book_equity=_to_input(payload.book_equity) if payload.book_equity else None,
    )


def execute_valuation_job(
    db: Session,
    *,
    request_data: dict[str, Any],
    actor_id: UUID | None,
    idempotency_key: str | None = None,
    before_commit: Callable[[Session, Any], None] | None = None,
):
    """Execute DCF, comparable valuation, sensitivity and readiness and persist atomically."""
    req = ValuationRunSubmitRequest.model_validate(request_data)
    company = db.get(Company, req.company_id)
    if company is None:
        raise FVNotFoundError("Company not found")

    fc_run: ForecastRun | None = None
    scen_row: ForecastScenarioResultRow | None = None
    model: Forecast | None = None
    history: HistoricalInputs | None = None

    if req.forecast_run_id is not None:
        fc_run, rows = get_forecast_run(db, req.forecast_run_id)
        ver = db.get(ForecastConfigVersion, fc_run.config_version_id)
        assert ver is not None
        cfg = db.get(ForecastConfig, ver.config_id)
        assert cfg is not None
        if cfg.company_id != company.id:
            raise FVValidationError("Forecast run does not belong to requested company")
        if cfg.currency != req.currency:
            raise FVValidationError("Valuation currency must match forecast run currency")
        if req.scenario_name:
            scen_row = next(
                (r for r in rows if r.scenario_name == req.scenario_name), None
            )
            if scen_row is None:
                raise FVNotFoundError(
                    f"Scenario '{req.scenario_name}' not found in forecast run"
                )
        else:
            scen_row = next(
                (r for r in rows if r.scenario_kind == "base"), rows[0]
            )
        model = Forecast.model_validate(scen_row.forecast_json)
        history = HistoricalInputs.model_validate(ver.historical_snapshot_json)

    wacc_inputs = (
        WaccInputs(**{k: _to_input(v) for k, v in req.wacc.items()})
        if req.wacc
        else None
    )
    term_inputs = (
        TerminalInputs(
            method=req.terminal_method,
            exit_metric=req.exit_metric,
            **{k: _to_input(v) for k, v in req.terminal.items()},
        )
        if req.terminal
        else None
    )
    bridge_inputs = (
        EquityBridgeInputs(**{k: _to_input(v) for k, v in req.equity_bridge.items()})
        if req.equity_bridge
        else None
    )
    if req.valuation_nature == "market_calibrated" and req.target_comparable is None:
        raise FVValidationError(
            "market_calibrated valuation requires a sourced target_comparable market snapshot"
        )

    dcf_res = (
        dcf_valuation(model, wacc_inputs, term_inputs, bridge_inputs)
        if model is not None and wacc_inputs is not None and term_inputs is not None
        else None
    )
    dcf_sens = (
        dcf_sensitivity(
            model,
            ValuationAxis(**req.sensitivity_wacc_axis.model_dump()),
            ValuationAxis(**req.sensitivity_growth_axis.model_dump()),
            bridge=bridge_inputs,
            base_enterprise_value=dcf_res.enterprise_value if dcf_res else None,
        )
        if model is not None
        and req.sensitivity_wacc_axis is not None
        and req.sensitivity_growth_axis is not None
        else None
    )

    target_comp = (
        _to_comparable(req.target_comparable) if req.target_comparable else None
    )
    peer_comps = [_to_comparable(p) for p in req.peer_comparables]
    comp_res = (
        comparable_valuation(
            target_comp,
            peer_comps,
            max_period_gap_days=req.max_period_gap_days,
            max_valuation_date_gap_days=req.max_valuation_date_gap_days,
            allow_unconfirmed_standard=req.allow_unconfirmed_standard,
        )
        if target_comp is not None
        else None
    )

    if model is not None and history is not None:
        val_ready = valuation_readiness(
            history,
            model,
            wacc=wacc_inputs,
            terminal=term_inputs,
            bridge=bridge_inputs,
            target_market=target_comp.market if target_comp else None,
            target_financials=target_comp,
            eligible_peer_counts={c.multiple: c.eligible_count for c in comp_res}
            if comp_res
            else None,
        )
    else:
        basis = (
            target_comp.market.basis
            if target_comp
            else Basis(
                company=company.legal_name,
                scope="consolidated",
                standard=None,
                currency=req.currency,
            )
        )
        empty_hist = HistoricalInputs(
            basis=basis,
            end=req.valuation_date or (target_comp.market.period_end if target_comp else company.created_at.date()),
            opening={},
            suggestions={},
            unavailable={},
        )
        dummy_model = forecast(empty_hist, [{}, {}, {}])
        val_ready = valuation_readiness(
            empty_hist,
            dummy_model,
            wacc=wacc_inputs,
            terminal=term_inputs,
            bridge=bridge_inputs,
            target_market=target_comp.market if target_comp else None,
            target_financials=target_comp,
            eligible_peer_counts={c.multiple: c.eligible_count for c in comp_res}
            if comp_res
            else None,
        )

    try:
        val_run, _ = persist_valuation_run(
            db,
            company_id=company.id,
            currency=req.currency,
            valuation_nature=req.valuation_nature,
            assumptions=req.model_dump(mode="json", exclude={"idempotency_key"}),
            readiness=val_ready,
            dcf=dcf_res,
            comparables=comp_res,
            sensitivity=dcf_sens,
            forecast_run_id=fc_run.id if fc_run else None,
            scenario_result_id=scen_row.id if scen_row else None,
            valuation_date=req.valuation_date,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise FVConflictError(str(exc)) from exc
    if before_commit is not None:
        before_commit(db, val_run)
    db.commit()
    return val_run
