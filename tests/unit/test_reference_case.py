import json
from datetime import date
from decimal import Decimal

from scripts.run_reference_case import (
    ReferenceCaseConfig,
    ReferenceInput,
    run_reference_case,
)


def _ref(value, category="illustrative_assumption", note="Synthetic test input"):
    return ReferenceInput(value=value, category=category, methodology=note)


def test_generic_reference_case_runner_reconciles_and_keeps_market_unavailable(
    tmp_path,
):
    fields_path = tmp_path / "prepared_fields.json"
    fields_path.write_text(json.dumps([]), encoding="utf-8")
    opening = {
        "revenue": _ref(100, "source_remediated"),
        "cash": _ref(20, "source_remediated"),
        "receivables": _ref(0, "source_remediated"),
        "inventory": _ref(0, "source_remediated"),
        "fixed_assets": _ref(100, "source_remediated"),
        "payables": _ref(0, "source_remediated"),
        "debt": _ref(40, "source_remediated"),
        "retained_earnings": _ref(20, "source_remediated"),
        "total_assets": _ref(120, "source_remediated"),
        "total_liabilities": _ref(40, "source_remediated"),
        "total_equity": _ref(80, "source_remediated"),
    }
    annual_year = {
        "revenue_growth": _ref(0),
        "operating_margin_before_depreciation": _ref(".30"),
        "cost_of_sales_share": _ref(".40"),
        "tax_rate": _ref(".25"),
        "capex_share": _ref(".10"),
        "depreciation_rate": _ref(".10"),
        "receivable_days": _ref(0),
        "inventory_days": _ref(0),
        "payable_days": _ref(0),
        "closing_debt": _ref(40),
        "interest_rate": _ref(".05"),
        "dividend_payout": _ref(0),
    }
    config = ReferenceCaseConfig(
        name="Synthetic Reference",
        prepared_fields_path=str(fields_path),
        basis={
            "company": "Synthetic Co",
            "scope": "consolidated",
            "currency": "INR",
            "standard": "IND AS",
        },
        opening_end=date(2025, 3, 31),
        use_suggestions=False,
        opening_overrides=opening,
        annual_assumptions=(annual_year, annual_year, annual_year),
        minimum_cash=(Decimal(5), Decimal(5), Decimal(5)),
        wacc={
            "equity_weight": _ref(".8"),
            "debt_weight": _ref(".2"),
            "cost_of_equity": _ref(".11"),
            "cost_of_debt": _ref(".08"),
            "tax_rate": _ref(".25"),
        },
        terminal={"terminal_growth": _ref(".02")},
    )
    out = run_reference_case(config)
    assert out["valuation_nature"] == "illustrative_scenario_based_not_market_calibrated"
    assert out["base_readiness"]["complete"] is True
    assert out["base_readiness"]["failed_reconciliations"] == []
    assert [s["kind"] for s in out["scenarios"]] == [
        "base",
        "optimistic",
        "pessimistic",
    ]
    assert all(s["complete"] and not s["failed_reconciliations"] for s in out["scenarios"])
    # EV computes cleanly, equity bridge remains incomplete (no fabricated bridge inputs)
    assert Decimal(out["illustrative_dcf"]["enterprise_value"]) == Decimal("180.99")
    assert out["illustrative_dcf"]["equity_bridge"]["equity_value"] is None
    assert out["illustrative_dcf"]["equity_bridge"]["implied_value_per_share"] is None
    assert out["valuation_readiness"]["methodologies"]["dcf_per_share"] == "blocked"
    assert out["valuation_readiness"]["methodologies"]["comp_ev_to_revenue"] == "blocked"
