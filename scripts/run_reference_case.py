"""Generic local runner for a reproducible forecast, scenario and illustrative DCF case."""

import argparse
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field

from backend.app.analysis.forecast import (
    Amount,
    Input,
    historical_inputs,
)
from backend.app.analysis.forecast_readiness import readiness
from backend.app.analysis.forecast_scenarios import (
    Scenario,
    compare_scenarios,
    illustrative_scenarios,
)
from backend.app.analysis.valuation import (
    EquityBridgeInputs,
    TerminalInputs,
    ValuationAxis,
    WaccInputs,
    dcf_sensitivity,
    dcf_valuation,
    valuation_readiness,
)
from backend.app.schemas.analysis import Basis, PreparedField
from backend.app.schemas.catalog import Contract, Text


class ReferenceInput(Contract):
    value: Amount
    methodology: Text
    category: Literal["source_remediated", "historical_derived", "illustrative_assumption"]
    source_reference: Text | None = None


class ReferenceCaseConfig(Contract):
    name: Text
    prepared_fields_path: str
    basis: Basis
    opening_end: date
    use_suggestions: bool = True
    monetary_quantum: Amount = Decimal("0.01")
    opening_overrides: dict[str, ReferenceInput] = Field(default_factory=dict)
    annual_assumptions: tuple[dict[str, ReferenceInput], ...] = Field(
        min_length=3, max_length=5
    )
    minimum_cash: tuple[Amount, ...] | None = None
    wacc: dict[str, ReferenceInput] | None = None
    terminal: dict[str, ReferenceInput] | None = None
    terminal_method: Literal["perpetual_growth", "exit_multiple"] = "perpetual_growth"
    exit_metric: Literal["ebitda_proxy", "ebit", "revenue"] = "ebitda_proxy"
    equity_bridge: dict[str, ReferenceInput] = Field(default_factory=dict)
    sensitivity_wacc_axis: ValuationAxis | None = None
    sensitivity_growth_axis: ValuationAxis | None = None
    unavailable_items: dict[str, str] = Field(default_factory=dict)


def _to_manual_input(item: ReferenceInput) -> Input:
    parts = [f"[{item.category}] {item.methodology}"]
    if item.source_reference:
        parts.append(f"Source: {item.source_reference}")
    return Input(
        value=item.value,
        source="manual",
        status="user_supplied",
        methodology=" | ".join(parts),
    )


def run_reference_case(config: ReferenceCaseConfig) -> dict:
    """Execute a reference forecast, scenario comparison and optional illustrative DCF."""
    raw_fields = json.loads(
        Path(config.prepared_fields_path).read_text(encoding="utf-8")
    )
    fields = [PreparedField.model_validate(row) for row in raw_fields]
    history = historical_inputs(fields, config.basis, config.opening_end)
    opening_overrides = {
        name: _to_manual_input(item)
        for name, item in config.opening_overrides.items()
    }
    base_annual = tuple(
        {name: _to_manual_input(item) for name, item in year.items()}
        for year in config.annual_assumptions
    )
    base_scenario = Scenario(
        name=f"{config.name} Base",
        kind="base",
        annual=base_annual,
        use_suggestions=config.use_suggestions,
    )
    # Generate base, optimistic and pessimistic scenarios (drop unused editable custom copy).
    presets = tuple(
        s
        for s in illustrative_scenarios(base_scenario, history=history)
        if s.kind != "custom"
    )
    scenario_results = compare_scenarios(
        history,
        presets,
        opening_overrides=opening_overrides,
        minimum_cash=config.minimum_cash,
    )
    base_result = scenario_results[0]
    base_model = base_result.forecast
    base_readiness = readiness(history, base_model)

    wacc_inputs = (
        WaccInputs(
            **{k: _to_manual_input(v) for k, v in config.wacc.items()}
        )
        if config.wacc is not None
        else None
    )
    terminal_inputs = (
        TerminalInputs(
            method=config.terminal_method,
            exit_metric=config.exit_metric,
            **{k: _to_manual_input(v) for k, v in config.terminal.items()},
        )
        if config.terminal is not None
        else None
    )
    bridge_inputs = (
        EquityBridgeInputs(
            **{k: _to_manual_input(v) for k, v in config.equity_bridge.items()}
        )
        if config.equity_bridge
        else None
    )

    dcf_result = (
        dcf_valuation(base_model, wacc_inputs, terminal_inputs, bridge_inputs)
        if wacc_inputs is not None and terminal_inputs is not None
        else None
    )
    dcf_sens = (
        dcf_sensitivity(
            base_model,
            config.sensitivity_wacc_axis,
            config.sensitivity_growth_axis,
            bridge=bridge_inputs,
            base_enterprise_value=dcf_result.enterprise_value if dcf_result else None,
        )
        if config.sensitivity_wacc_axis is not None
        and config.sensitivity_growth_axis is not None
        else None
    )
    val_ready = valuation_readiness(
        history,
        base_model,
        wacc=wacc_inputs,
        terminal=terminal_inputs,
        bridge=bridge_inputs,
    )

    return {
        "case_name": config.name,
        "valuation_nature": "illustrative_scenario_based_not_market_calibrated",
        "basis": config.basis.model_dump(mode="json"),
        "opening_end": config.opening_end.isoformat(),
        "historical_opening_recovered_from_stage3a": sorted(history.opening),
        "opening_overrides_supplied": {
            k: v.model_dump(mode="json") for k, v in config.opening_overrides.items()
        },
        "historical_suggestions_available": sorted(history.suggestions),
        "unavailable_items": config.unavailable_items,
        "base_readiness": base_readiness.model_dump(mode="json"),
        "base_forecast": base_model.model_dump(mode="json"),
        "scenarios": [
            {
                "name": sr.scenario.name,
                "kind": sr.scenario.kind,
                "illustration": sr.scenario.illustration,
                "complete": sr.readiness.complete,
                "failed_reconciliations": [
                    f.model_dump(mode="json")
                    for f in sr.readiness.failed_reconciliations
                ],
                "funding": sr.funding.model_dump(mode="json"),
                "comparison": [c.model_dump(mode="json") for c in sr.comparison],
            }
            for sr in scenario_results
        ],
        "illustrative_dcf": (
            dcf_result.model_dump(mode="json") if dcf_result is not None else None
        ),
        "illustrative_dcf_sensitivity": (
            dcf_sens.model_dump(mode="json") if dcf_sens is not None else None
        ),
        "valuation_readiness": val_ready.model_dump(mode="json"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = ReferenceCaseConfig.model_validate_json(
        args.config.read_text(encoding="utf-8")
    )
    output = run_reference_case(config)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(
        f"Wrote reference case '{config.name}' to {args.output} "
        f"(base_complete={output['base_readiness']['complete']}, "
        f"dcf_status={output['illustrative_dcf']['status'] if output['illustrative_dcf'] else 'unavailable'})"
    )


if __name__ == "__main__":
    main()
