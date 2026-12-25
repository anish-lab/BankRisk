"""Repository operations for immutable forecast and valuation persistence (Block D2)."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.analysis.forecast import HistoricalInputs, Input
from backend.app.analysis.forecast_scenarios import (
    Scenario,
    ScenarioResult,
    Sensitivity,
)
from backend.app.analysis.valuation import (
    ComparableMultipleResult,
    DcfResult,
    DcfSensitivity,
    ValuationReadiness,
)

from .models import (
    AuditEvent,
    ForecastConfig,
    ForecastConfigVersion,
    ForecastRun,
    ForecastScenarioResultRow,
    ValuationRun,
)

FORECAST_ENGINE_VERSION = "block-ab-v1"
VALUATION_METHODOLOGY_VERSION = "block-c-v1"


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _dump_inputs_map(inputs: Mapping[str, Input]) -> dict[str, Any]:
    return {k: v.model_dump(mode="json") for k, v in sorted(inputs.items())}


def _dump_config_snapshot(
    *,
    history: HistoricalInputs,
    opening_overrides: Mapping[str, Input],
    annual_assumptions: Sequence[Mapping[str, Input]],
    scenarios: Sequence[Scenario],
    use_suggestions: bool,
    monetary_quantum: Decimal,
    minimum_cash: Sequence[Decimal] | None,
) -> dict[str, Any]:
    return {
        "history": history.model_dump(mode="json"),
        "opening_overrides": _dump_inputs_map(opening_overrides),
        "annual_assumptions": [_dump_inputs_map(y) for y in annual_assumptions],
        "scenarios": [s.model_dump(mode="json") for s in scenarios],
        "use_suggestions": use_suggestions,
        "monetary_quantum": str(monetary_quantum),
        "minimum_cash": None
        if minimum_cash is None
        else [str(v) for v in minimum_cash],
    }


def create_forecast_config(
    session: Session,
    *,
    company_id: UUID,
    name: str,
    history: HistoricalInputs,
    opening_overrides: Mapping[str, Input] | None = None,
    annual_assumptions: Sequence[Mapping[str, Input]],
    scenarios: Sequence[Scenario],
    use_suggestions: bool = False,
    monetary_quantum: Decimal = Decimal("0.01"),
    minimum_cash: Sequence[Decimal] | None = None,
    analysis_run_id: UUID | None = None,
    change_reason: str = "Initial forecast configuration",
    actor_id: UUID | None = None,
) -> tuple[ForecastConfig, ForecastConfigVersion]:
    """Create a forecast configuration header and its immutable version 1 snapshot."""
    if not name or not name.strip():
        raise ValueError("Forecast configuration name must be non-empty")
    if not change_reason or not change_reason.strip():
        raise ValueError("Change reason must be non-empty")
    if not 3 <= len(annual_assumptions) <= 5:
        raise ValueError("Forecast horizon must be 3 to 5 years")

    overrides = dict(opening_overrides or {})
    snap = _dump_config_snapshot(
        history=history,
        opening_overrides=overrides,
        annual_assumptions=annual_assumptions,
        scenarios=scenarios,
        use_suggestions=use_suggestions,
        monetary_quantum=monetary_quantum,
        minimum_cash=minimum_cash,
    )
    sha = _canonical_sha256(snap)

    config = ForecastConfig(
        company_id=company_id,
        name=name.strip(),
        scope=history.basis.scope,
        standard=history.basis.standard,
        currency=history.basis.currency.upper(),
        opening_end=history.end,
        horizon_years=len(annual_assumptions),
        current_version=1,
        created_by=actor_id,
    )
    session.add(config)
    session.flush()

    version = ForecastConfigVersion(
        config_id=config.id,
        version=1,
        supersedes_id=None,
        config_sha256=sha,
        analysis_run_id=analysis_run_id,
        use_suggestions=use_suggestions,
        monetary_quantum=monetary_quantum,
        historical_snapshot_json=snap["history"],
        opening_overrides_json=snap["opening_overrides"],
        annual_assumptions_json=snap["annual_assumptions"],
        scenarios_json=snap["scenarios"],
        minimum_cash_json=snap["minimum_cash"],
        change_reason=change_reason.strip(),
        created_by=actor_id,
    )
    session.add(version)
    session.flush()
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="forecast_config_created",
            entity_type="forecast_config",
            entity_id=str(config.id),
            after_json={"version": 1, "config_sha256": sha, "name": config.name},
        )
    )
    session.flush()
    return config, version


def append_forecast_config_version(
    session: Session,
    *,
    config_id: UUID,
    history: HistoricalInputs,
    opening_overrides: Mapping[str, Input] | None = None,
    annual_assumptions: Sequence[Mapping[str, Input]],
    scenarios: Sequence[Scenario],
    use_suggestions: bool = False,
    monetary_quantum: Decimal = Decimal("0.01"),
    minimum_cash: Sequence[Decimal] | None = None,
    analysis_run_id: UUID | None = None,
    change_reason: str,
    actor_id: UUID | None = None,
) -> ForecastConfigVersion:
    """Append a new immutable version superseding the current version; never overwrites."""
    if not change_reason or not change_reason.strip():
        raise ValueError("Change reason must be non-empty")
    config = session.scalar(
        select(ForecastConfig).where(ForecastConfig.id == config_id).with_for_update()
    )
    if config is None:
        raise LookupError(f"ForecastConfig {config_id} not found")
    if len(annual_assumptions) != config.horizon_years:
        raise ValueError("Config version must match configuration horizon_years")

    prev = session.scalar(
        select(ForecastConfigVersion).where(
            ForecastConfigVersion.config_id == config_id,
            ForecastConfigVersion.version == config.current_version,
        )
    )
    overrides = dict(opening_overrides or {})
    snap = _dump_config_snapshot(
        history=history,
        opening_overrides=overrides,
        annual_assumptions=annual_assumptions,
        scenarios=scenarios,
        use_suggestions=use_suggestions,
        monetary_quantum=monetary_quantum,
        minimum_cash=minimum_cash,
    )
    sha = _canonical_sha256(snap)
    next_version = config.current_version + 1
    version = ForecastConfigVersion(
        config_id=config_id,
        version=next_version,
        supersedes_id=prev.id if prev else None,
        config_sha256=sha,
        analysis_run_id=analysis_run_id,
        use_suggestions=use_suggestions,
        monetary_quantum=monetary_quantum,
        historical_snapshot_json=snap["history"],
        opening_overrides_json=snap["opening_overrides"],
        annual_assumptions_json=snap["annual_assumptions"],
        scenarios_json=snap["scenarios"],
        minimum_cash_json=snap["minimum_cash"],
        change_reason=change_reason.strip(),
        created_by=actor_id,
    )
    session.add(version)
    config.current_version = next_version
    session.flush()
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="forecast_config_versioned",
            entity_type="forecast_config_version",
            entity_id=str(version.id),
            before_json={"version": prev.version, "config_sha256": prev.config_sha256}
            if prev
            else None,
            after_json={
                "version": next_version,
                "config_sha256": sha,
                "reason": change_reason.strip(),
            },
        )
    )
    session.flush()
    return version


def get_forecast_config(
    session: Session, config_id: UUID
) -> tuple[ForecastConfig, list[ForecastConfigVersion]]:
    config = session.get(ForecastConfig, config_id)
    if config is None:
        raise LookupError(f"ForecastConfig {config_id} not found")
    versions = list(
        session.scalars(
            select(ForecastConfigVersion)
            .where(ForecastConfigVersion.config_id == config_id)
            .order_by(ForecastConfigVersion.version.asc())
        )
    )
    return config, versions


def persist_forecast_run(
    session: Session,
    *,
    config_version: ForecastConfigVersion,
    scenario_results: Sequence[ScenarioResult],
    sensitivities: Mapping[str, Sensitivity] | None = None,
    idempotency_key: str | None = None,
    engine_version: str = FORECAST_ENGINE_VERSION,
    actor_id: UUID | None = None,
) -> tuple[ForecastRun, bool]:
    """Atomically persist a forecast run and all scenario results with deduplication."""
    if not scenario_results:
        raise ValueError("Cannot persist a forecast run with zero scenario results")
    sens_map = sensitivities or {}
    payload_for_hash = {
        "config_sha256": config_version.config_sha256,
        "engine_version": engine_version,
        "scenarios": [sr.scenario.model_dump(mode="json") for sr in scenario_results],
        "sensitivities": {
            k: v.model_dump(mode="json") for k, v in sorted(sens_map.items())
        },
    }
    input_sha = _canonical_sha256(payload_for_hash)

    if idempotency_key is not None:
        by_key = session.scalar(
            select(ForecastRun).where(
                ForecastRun.created_by == actor_id,
                ForecastRun.idempotency_key == idempotency_key,
            )
        )
        if by_key is not None:
            if (
                by_key.input_sha256 != input_sha
                or by_key.config_version_id != config_version.id
            ):
                raise ValueError(
                    "Idempotency key was already used with different forecast inputs"
                )
            return by_key, False

    existing = session.scalar(
        select(ForecastRun).where(
            ForecastRun.config_version_id == config_version.id,
            ForecastRun.input_sha256 == input_sha,
        )
    )
    if existing is not None:
        return existing, False

    run = ForecastRun(
        config_version_id=config_version.id,
        input_sha256=input_sha,
        idempotency_key=idempotency_key,
        engine_version=engine_version,
        status="completed",
        complete=all(sr.readiness.complete for sr in scenario_results),
        has_unbalanced=any(
            bool(sr.readiness.failed_reconciliations) for sr in scenario_results
        ),
        created_by=actor_id,
    )
    try:
        with session.begin_nested():
            session.add(run)
            session.flush()
    except IntegrityError:
        if idempotency_key is not None:
            by_key = session.scalar(
                select(ForecastRun).where(
                    ForecastRun.created_by == actor_id,
                    ForecastRun.idempotency_key == idempotency_key,
                )
            )
            if by_key is not None:
                if (
                    by_key.input_sha256 != input_sha
                    or by_key.config_version_id != config_version.id
                ):
                    raise ValueError(
                        "Idempotency key was already used with different forecast inputs"
                    ) from None
                return by_key, False
        existing = session.scalar(
            select(ForecastRun).where(
                ForecastRun.config_version_id == config_version.id,
                ForecastRun.input_sha256 == input_sha,
            )
        )
        if existing is not None:
            return existing, False
        raise

    for sr in scenario_results:
        sens = sens_map.get(sr.scenario.name)
        session.add(
            ForecastScenarioResultRow(
                forecast_run_id=run.id,
                scenario_name=sr.scenario.name,
                scenario_kind=sr.scenario.kind,
                complete=sr.readiness.complete,
                has_unbalanced=bool(sr.readiness.failed_reconciliations),
                peak_funding_requirement=sr.funding.peak_requirement,
                first_shortfall_date=sr.funding.first_shortfall,
                shortfall_timing=sr.funding.shortfall_timing,
                borrowing_treatment=sr.funding.borrowing_treatment,
                scenario_json=sr.scenario.model_dump(mode="json"),
                forecast_json=sr.forecast.model_dump(mode="json"),
                readiness_json=sr.readiness.model_dump(mode="json"),
                funding_json=sr.funding.model_dump(mode="json"),
                comparison_json=[c.model_dump(mode="json") for c in sr.comparison],
                sensitivity_json=sens.model_dump(mode="json") if sens else None,
            )
        )
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="forecast_run_persisted",
            entity_type="forecast_run",
            entity_id=str(run.id),
            after_json={
                "config_version_id": str(config_version.id),
                "input_sha256": input_sha,
                "engine_version": engine_version,
                "scenario_count": len(scenario_results),
            },
        )
    )
    session.flush()
    return run, True


def get_forecast_run(
    session: Session, run_id: UUID
) -> tuple[ForecastRun, list[ForecastScenarioResultRow]]:
    run = session.get(ForecastRun, run_id)
    if run is None:
        raise LookupError(f"ForecastRun {run_id} not found")
    rows = list(
        session.scalars(
            select(ForecastScenarioResultRow)
            .where(ForecastScenarioResultRow.forecast_run_id == run_id)
            .order_by(ForecastScenarioResultRow.scenario_name.asc())
        )
    )
    return run, rows


def list_forecast_runs(
    session: Session, *, config_id: UUID | None = None, limit: int = 50
) -> list[ForecastRun]:
    stmt = select(ForecastRun)
    if config_id is not None:
        stmt = stmt.join(
            ForecastConfigVersion,
            ForecastRun.config_version_id == ForecastConfigVersion.id,
        ).where(ForecastConfigVersion.config_id == config_id)
    return list(
        session.scalars(stmt.order_by(ForecastRun.created_at.desc()).limit(limit))
    )


def persist_valuation_run(
    session: Session,
    *,
    company_id: UUID,
    currency: str,
    valuation_nature: str,
    assumptions: Mapping[str, Any],
    readiness: ValuationReadiness,
    dcf: DcfResult | None = None,
    comparables: Sequence[ComparableMultipleResult] | None = None,
    sensitivity: DcfSensitivity | None = None,
    forecast_run_id: UUID | None = None,
    scenario_result_id: UUID | None = None,
    valuation_date: date | None = None,
    idempotency_key: str | None = None,
    methodology_version: str = VALUATION_METHODOLOGY_VERSION,
    actor_id: UUID | None = None,
) -> tuple[ValuationRun, bool]:
    """Atomically persist an immutable valuation run with deduplication."""
    dcf_payload = dcf.model_dump(mode="json") if dcf else None
    comp_payload = (
        [c.model_dump(mode="json") for c in comparables]
        if comparables is not None
        else None
    )
    sens_payload = sensitivity.model_dump(mode="json") if sensitivity else None
    ready_payload = readiness.model_dump(mode="json")
    assumptions_payload = json.loads(json.dumps(assumptions, default=str))

    input_sha = _canonical_sha256(
        {
            "company_id": str(company_id),
            "forecast_run_id": str(forecast_run_id) if forecast_run_id else None,
            "scenario_result_id": str(scenario_result_id)
            if scenario_result_id
            else None,
            "methodology_version": methodology_version,
            "valuation_nature": valuation_nature,
            "valuation_date": valuation_date.isoformat() if valuation_date else None,
            "currency": currency.upper(),
            "assumptions": assumptions_payload,
        }
    )

    if idempotency_key is not None:
        by_key = session.scalar(
            select(ValuationRun).where(
                ValuationRun.created_by == actor_id,
                ValuationRun.idempotency_key == idempotency_key,
            )
        )
        if by_key is not None:
            if (
                by_key.input_sha256 != input_sha
                or by_key.company_id != company_id
            ):
                raise ValueError(
                    "Idempotency key was already used with different valuation inputs"
                )
            return by_key, False

    existing = session.scalar(
        select(ValuationRun).where(
            ValuationRun.company_id == company_id,
            ValuationRun.input_sha256 == input_sha,
        )
    )
    if existing is not None:
        return existing, False

    status = dcf.status if dcf is not None else "incomplete"
    val_run = ValuationRun(
        company_id=company_id,
        forecast_run_id=forecast_run_id,
        scenario_result_id=scenario_result_id,
        input_sha256=input_sha,
        idempotency_key=idempotency_key,
        methodology_version=methodology_version,
        valuation_nature=valuation_nature,
        valuation_date=valuation_date,
        currency=currency.upper(),
        status=status,
        wacc=dcf.wacc if dcf else None,
        enterprise_value=dcf.enterprise_value if dcf else None,
        equity_value=dcf.equity_bridge.equity_value if dcf else None,
        implied_value_per_share=dcf.equity_bridge.implied_value_per_share
        if dcf
        else None,
        assumptions_json=assumptions_payload,
        dcf_json=dcf_payload,
        comparables_json=comp_payload,
        sensitivity_json=sens_payload,
        readiness_json=ready_payload,
        created_by=actor_id,
    )
    try:
        with session.begin_nested():
            session.add(val_run)
            session.flush()
    except IntegrityError:
        if idempotency_key is not None:
            by_key = session.scalar(
                select(ValuationRun).where(
                    ValuationRun.created_by == actor_id,
                    ValuationRun.idempotency_key == idempotency_key,
                )
            )
            if by_key is not None:
                if (
                    by_key.input_sha256 != input_sha
                    or by_key.company_id != company_id
                ):
                    raise ValueError(
                        "Idempotency key was already used with different valuation inputs"
                    ) from None
                return by_key, False
        existing = session.scalar(
            select(ValuationRun).where(
                ValuationRun.company_id == company_id,
                ValuationRun.input_sha256 == input_sha,
            )
        )
        if existing is not None:
            return existing, False
        raise
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="valuation_run_persisted",
            entity_type="valuation_run",
            entity_id=str(val_run.id),
            after_json={
                "company_id": str(company_id),
                "forecast_run_id": str(forecast_run_id) if forecast_run_id else None,
                "input_sha256": input_sha,
                "methodology_version": methodology_version,
                "status": status,
            },
        )
    )
    session.flush()
    return val_run, True


def list_valuation_runs(
    session: Session, *, company_id: UUID | None = None, limit: int = 50
) -> list[ValuationRun]:
    stmt = select(ValuationRun)
    if company_id is not None:
        stmt = stmt.where(ValuationRun.company_id == company_id)
    return list(
        session.scalars(stmt.order_by(ValuationRun.created_at.desc()).limit(limit))
    )
