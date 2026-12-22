"""Synthetic Stage 3C financial ratio tests. No company data."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.preparation import prepare
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.validation import validate
from backend.app.extraction import SCALE
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import CATALOG, StatementType
from backend.app.schemas.ratios import RatioPresentation
from scripts.benchmark_ratios import compare_ratios

PRIOR_END = date(2024, 3, 31)
START = date(2024, 4, 1)
END = date(2025, 3, 31)
BASIS = Basis(
    company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
)
DOC = "a" * 64


def rec(code, value, end=END, start=START, unit="units", ref_matched=False, **changes):
    statement = CATALOG[code].statement
    row = {
        "code": code,
        "company": BASIS.company,
        "scope": BASIS.scope,
        "standard": BASIS.standard,
        "currency": BASIS.currency,
        "statement": statement,
        "start": None if statement == StatementType.BALANCE else str(start),
        "end": str(end),
        "sha256": DOC,
        "filename": "synthetic.pdf",
        "id": f"{code}_{end}",
        "page": 1,
        "source": {"format": "pdf", "document_name": "synthetic.pdf", "page": 1},
        "label": code,
        "raw": value,
        "value": value,
        "normalized": str(Decimal(value) * SCALE[unit]) if value is not None else None,
        "unit": unit,
        "status": "unreviewed",
        "origin": "extracted",
        "method": "pdf",
        "issues": [],
    }
    row.update(changes)
    return row


def make_fields(rows, references=()):
    f, _ = prepare(
        [
            (
                {"path": "synthetic.pdf", "sha256": DOC, "observations": list(rows)},
                "synthetic.json",
                "f" * 64,
                set(),
            )
        ],
        references=references,
    )
    return f


def make_pres(**changes):
    return RatioPresentation.model_validate(
        {
            "document_sha256": DOC,
            "basis": BASIS,
            "start": START,
            "end": END,
            "pages": [1],
            "notes": "Synthetic ratio presentation",
            "current_debt_maturities_overlap": "included_in_current_borrowings",
            "interest_paid_sign": "outflow_negative",
            "current_investments_liquid": True,
            "inventories_zero_confirmed": False,
            "tax_components_complete": True,
            "da_finance_excluded_from_exceptional": True,
        }
        | changes
    )


def by_code(results, end=END):
    return {r.metric_code: r for r in results if r.end == end}


def base_rows():
    return [
        # Prior BS
        rec("total_assets", "900", end=PRIOR_END),
        rec("total_equity", "450", end=PRIOR_END),
        rec("equity_attributable_owners", "400", end=PRIOR_END),
        # Current BS
        rec("cash_cash_equivalents", "100"),
        rec("current_investments", "50"),
        rec("inventories", "40"),
        rec("total_current_assets", "400"),
        rec("total_non_current_assets", "700"),
        rec("total_assets", "1100"),
        rec("current_borrowings", "60"),
        rec("non_current_borrowings", "140"),
        rec("current_lease_liabilities", "20"),
        rec("non_current_lease_liabilities", "30"),
        rec("total_current_liabilities", "200"),
        rec("total_non_current_liabilities", "350"),
        rec("total_liabilities", "550"),
        rec("total_equity", "550"),
        rec("equity_attributable_owners", "500"),
        # Current IS
        rec("revenue_operations", "1000"),
        rec("other_income", "50"),
        rec("total_income", "1050"),
        rec("employee_expense", "400"),
        rec("depreciation_amortization", "50"),
        rec("finance_costs", "20"),
        rec("total_expenses", "850"),
        rec("profit_before_tax", "200"),
        rec("current_tax", "60"),
        rec("deferred_tax", "-10"),
        rec("profit_after_tax", "150"),
        rec("profit_attributable_owners", "135"),
        # Current CF
        rec("cash_flow_operations", "180"),
        rec("interest_paid", "-18"),
    ]


def test_profitability_proxies_and_returns():
    f = make_fields(base_rows())
    r = by_code(compute_ratios(f, validate(f), [make_pres()]))

    assert r["net_profit_margin"].value == Decimal("0.15")
    assert r["pbt_margin"].value == Decimal("0.2")
    assert r["ebit_proxy_margin"].value == Decimal("0.22")
    assert r["ebit_proxy_margin"].is_proxy is True
    assert "finance_costs" in r["ebit_proxy_margin"].assumptions[0]

    assert r["ebitda_proxy_margin"].value == Decimal("0.27")
    assert r["ebitda_proxy_margin"].is_proxy is True

    assert r["gross_margin"].status == "INSUFFICIENT_DATA"
    assert r["employee_cost_ratio"].value == Decimal("0.4")
    assert r["effective_tax_rate"].value == Decimal("0.25")

    # Average balances: TA = (900+1100)/2 = 1000; TE = (450+550)/2 = 500; PE = 450
    assert r["roa"].value == Decimal("0.15")
    assert r["roa"].balance_basis == "average_balance"
    assert r["roe_total_equity"].value == Decimal("0.3")
    assert r["roe_parent"].value == Decimal("0.3")
    assert r["asset_turnover"].value == Decimal(1)


def test_ebitda_proxy_requires_presentation_confirmation():
    f = make_fields(base_rows())
    r = by_code(compute_ratios(f, validate(f), ()))
    assert r["ebitda_proxy_margin"].status == "REVIEW_REQUIRED"
    assert r["debt_to_ebitda_proxy"].status == "REVIEW_REQUIRED"
    assert r["effective_tax_rate"].status == "REVIEW_REQUIRED"
    assert r["ebit_proxy_margin"].status == "COMPUTED"
    assert r["ebit_proxy_margin"].is_proxy is True


def test_cfo_to_cash_interest_paid_and_distinctness():
    f = make_fields(base_rows())
    r_unconf = by_code(compute_ratios(f, validate(f), ()))
    assert r_unconf["cfo_to_cash_interest_paid"].status == "REVIEW_REQUIRED"

    r_neg = by_code(
        compute_ratios(f, validate(f), [make_pres(interest_paid_sign="outflow_negative")])
    )
    assert r_neg["cfo_to_cash_interest_paid"].value == Decimal(10)
    assert r_neg["interest_coverage_proxy"].value == Decimal(11)
    assert r_neg["interest_coverage_proxy"].is_proxy is True
    assert r_neg["cfo_to_cash_interest_paid"].is_proxy is False

    # Outflow positive convention
    rows_pos = [
        rec("interest_paid", "18") if x["code"] == "interest_paid" else x
        for x in base_rows()
    ]
    f_pos = make_fields(rows_pos)
    r_pos = by_code(
        compute_ratios(
            f_pos, validate(f_pos), [make_pres(interest_paid_sign="outflow_positive")]
        )
    )
    assert r_pos["cfo_to_cash_interest_paid"].value == Decimal(10)


def test_liquidity_and_leverage_and_net_debt():
    f = make_fields(base_rows())
    r = by_code(compute_ratios(f, validate(f), [make_pres()]))

    assert r["current_ratio"].value == Decimal(2)
    assert r["quick_ratio"].value == Decimal("1.8")
    assert r["strict_cash_ratio"].value == Decimal("0.5")
    assert r["cash_ratio"].value == Decimal("0.75")

    # Debt excl leases = 60 + 140 = 200; incl leases = 250
    assert abs(r["debt_to_equity_excl_leases"].value - Decimal(200) / Decimal(550)) < Decimal("1e-25")
    assert abs(r["debt_to_equity_incl_leases"].value - Decimal(250) / Decimal(550)) < Decimal("1e-25")
    assert abs(r["debt_to_assets"].value - Decimal(250) / Decimal(1100)) < Decimal("1e-25")
    assert r["total_liabilities_to_equity"].value == Decimal(1)
    assert r["equity_ratio"].value == Decimal("0.5")
    assert r["net_debt"].value == Decimal(100)
    assert abs(r["debt_to_ebitda_proxy"].value - Decimal(250) / Decimal(270)) < Decimal("1e-25")


def test_negative_net_debt_is_net_cash():
    rows = [
        rec("cash_cash_equivalents", "400") if x["code"] == "cash_cash_equivalents" else x
        for x in base_rows()
    ]
    f = make_fields(rows)
    r = by_code(compute_ratios(f, validate(f), [make_pres()]))
    assert r["net_debt"].status == "COMPUTED"
    assert r["net_debt"].value == Decimal(-200)
    assert "negative_value_indicates_net_cash_position" in r["net_debt"].assumptions


def test_quick_ratio_missing_vs_confirmed_zero_inventory():
    rows = [x for x in base_rows() if x["code"] != "inventories"]
    f = make_fields(rows)
    r_miss = by_code(compute_ratios(f, validate(f), [make_pres()]))
    assert r_miss["quick_ratio"].status == "INSUFFICIENT_DATA"

    r_conf = by_code(
        compute_ratios(
            f, validate(f), [make_pres(inventories_zero_confirmed=True)]
        )
    )
    assert r_conf["quick_ratio"].status == "COMPUTED"
    assert r_conf["quick_ratio"].value == Decimal(2)


def test_cash_ratio_requires_liquid_investment_confirmation():
    f = make_fields(base_rows())
    r = by_code(compute_ratios(f, validate(f), ()))
    assert r["strict_cash_ratio"].status == "COMPUTED"
    assert r["cash_ratio"].status == "REVIEW_REQUIRED"
    assert r["net_debt"].status == "REVIEW_REQUIRED"


def test_current_debt_maturities_double_count_guard():
    rows = [*base_rows(), rec("current_debt_maturities", "25")]
    f = make_fields(rows)

    r_unconf = by_code(
        compute_ratios(
            f,
            validate(f),
            [make_pres(current_debt_maturities_overlap=None)],
        )
    )
    assert r_unconf["debt_to_equity_excl_leases"].status == "REVIEW_REQUIRED"

    r_incl = by_code(
        compute_ratios(
            f,
            validate(f),
            [make_pres(current_debt_maturities_overlap="included_in_current_borrowings")],
        )
    )
    assert r_incl["debt_to_equity_excl_leases"].numerator == Decimal(200)

    r_sep = by_code(
        compute_ratios(
            f,
            validate(f),
            [make_pres(current_debt_maturities_overlap="separate")],
        )
    )
    assert r_sep["debt_to_equity_excl_leases"].numerator == Decimal(225)


def test_zero_and_negative_denominators_and_negative_pat():
    rows = [
        x
        for x in base_rows()
        if x["code"] not in ("total_equity", "revenue_operations", "profit_before_tax", "profit_after_tax", "finance_costs", "interest_paid", "depreciation_amortization")
    ]
    rows.extend(
        [
            rec("total_equity", "-100"),
            rec("total_equity", "-200", end=PRIOR_END),
            rec("revenue_operations", "0"),
            rec("profit_before_tax", "-50"),
            rec("profit_after_tax", "-40"),
            rec("finance_costs", "0"),
            rec("interest_paid", "0"),
            rec("depreciation_amortization", "10"),
        ]
    )
    f = make_fields(rows)
    # Pass no validation results so negative-denominator logic is isolated from BS-001 failure.
    r = by_code(compute_ratios(f, (), [make_pres()]))

    assert r["net_profit_margin"].status == "NOT_APPLICABLE"
    assert "zero_denominator" in r["net_profit_margin"].reasons
    assert r["effective_tax_rate"].status == "NOT_APPLICABLE"
    assert "negative_denominator" in r["effective_tax_rate"].reasons
    assert r["debt_to_equity_excl_leases"].status == "NOT_APPLICABLE"
    assert r["roe_total_equity"].status == "NOT_APPLICABLE"
    assert r["interest_coverage_proxy"].status == "NOT_APPLICABLE"
    assert r["cfo_to_cash_interest_paid"].status == "NOT_APPLICABLE"
    assert r["debt_to_ebitda_proxy"].status == "NOT_APPLICABLE"

    # Negative PAT with positive revenue is retained cleanly
    rows2 = [
        rec("revenue_operations", "1000") if x["code"] == "revenue_operations" else x
        for x in rows
    ]
    r2 = by_code(compute_ratios(make_fields(rows2), (), [make_pres()]))
    assert r2["net_profit_margin"].status == "COMPUTED"
    assert r2["net_profit_margin"].value == Decimal("-0.04")


def test_total_liabilities_fallback_only_when_insufficient_not_review():
    rows_missing = [x for x in base_rows() if x["code"] != "total_liabilities"]
    f_miss = make_fields(rows_missing)
    r_miss = by_code(compute_ratios(f_miss, validate(f_miss), [make_pres()]))
    assert r_miss["total_liabilities_to_equity"].status == "COMPUTED"
    assert r_miss["total_liabilities_to_equity"].value == Decimal(1)

    rows_rev = [
        rec("total_liabilities", "550", status="review_required", issues=["manual_review"])
        if x["code"] == "total_liabilities"
        else x
        for x in base_rows()
    ]
    f_rev = make_fields(rows_rev)
    r_rev = by_code(compute_ratios(f_rev, validate(f_rev), [make_pres()]))
    assert r_rev["total_liabilities_to_equity"].status == "REVIEW_REQUIRED"


def test_tax_expense_review_required_not_bypassed():
    rows = [
        *base_rows(),
        rec("tax_expense", "50", status="review_required", issues=["manual_review"]),
    ]
    f = make_fields(rows)
    r = by_code(compute_ratios(f, validate(f), [make_pres()]))
    assert r["effective_tax_rate"].status == "REVIEW_REQUIRED"


def test_missing_prior_balance_vs_ending_mode():
    rows = [x for x in base_rows() if x["end"] != str(PRIOR_END)]
    f = make_fields(rows)
    r_avg = by_code(compute_ratios(f, validate(f), [make_pres()]))
    assert r_avg["roa"].status == "INSUFFICIENT_DATA"
    assert any(x.startswith("prior_balance_missing:") for x in r_avg["roa"].reasons)

    r_end = by_code(
        compute_ratios(f, validate(f), [make_pres()], balance_mode="ending_balance")
    )
    assert r_end["roa"].status == "COMPUTED"
    assert r_end["roa"].balance_basis == "ending_balance"
    assert abs(r_end["roa"].value - Decimal(150) / Decimal(1100)) < Decimal("1e-25")


def test_validation_fail_gates_only_dependent_ratios():
    # Corrupt total_assets so BS-001 & BS-002 FAIL, while IS-001 / BS-003 stay valid
    rows = [
        rec("total_assets", "9999") if x["code"] == "total_assets" and x["end"] == str(END) else x
        for x in base_rows()
    ]
    f = make_fields(rows)
    vals = validate(f)
    r = by_code(compute_ratios(f, vals, [make_pres()]))

    assert r["current_ratio"].status == "REVIEW_REQUIRED"
    assert "validation_failed:BS-002" in r["current_ratio"].reasons
    assert r["equity_ratio"].status == "REVIEW_REQUIRED"
    assert r["net_profit_margin"].status == "COMPUTED"
    assert r["strict_cash_ratio"].status == "COMPUTED"


def test_validated_vs_provisional_data_quality_and_immutability():
    rows = [
        rec("total_current_assets", "400"),
        rec("total_non_current_assets", "700"),
        rec("total_assets", "1100"),
        rec("total_current_liabilities", "200"),
        rec("total_non_current_liabilities", "350"),
        rec("total_liabilities", "550"),
    ]
    refs = [
        {
            "status": "confirmed",
            "sha256": DOC,
            "company": BASIS.company,
            "scope": BASIS.scope,
            "statement": "balance_sheet",
            "code": row["code"],
            "label": row["code"],
            "end": str(END),
            "start": "",
            "page": "1",
            "filename": "synthetic.pdf",
            "currency": "INR",
            "unit": "units",
            "value": row["value"],
        }
        for row in rows
    ]
    f = make_fields(rows, references=refs)
    vals = validate(f)
    before = {k: v.model_dump_json() for k, v in f.items()}
    res1 = compute_ratios(f, vals)
    res2 = compute_ratios(dict(reversed(list(f.items()))), vals)
    assert res1 == res2
    assert before == {k: v.model_dump_json() for k, v in f.items()}
    assert by_code(res1)["current_ratio"].data_quality == "validated"

    # Benchmark comparator rejects mismatched value or data_quality
    report = compare_ratios(
        [by_code(res1)["current_ratio"]],
        [
            {
                "metric_code": "current_ratio",
                "end": str(END),
                "status": "COMPUTED",
                "expected_value": "2",
                "data_quality": "validated",
            }
        ],
    )
    assert report["counts"]["match"] == 1


def test_mixed_units_exact_decimal_precision():
    rows = [
        rec("total_current_assets", "40.0", unit="crores"),
        rec("total_current_liabilities", "200.0", unit="millions"),
    ]
    f = make_fields(rows)
    r = by_code(compute_ratios(f))
    assert r["current_ratio"].status == "COMPUTED"
    assert r["current_ratio"].value == Decimal(2)


def test_presentation_validation_rejects_bad_dates():
    with pytest.raises(ValueError, match="start date"):
        make_pres(start=END, end=END)
    with pytest.raises(ValueError, match="positive"):
        make_pres(pages=[0])
