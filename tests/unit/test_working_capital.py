"""Synthetic Stage 3D working capital and cash flow tests. No company data."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.preparation import prepare
from backend.app.analysis.validation import validate
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.extraction import SCALE
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import CATALOG, StatementType
from backend.app.schemas.working_capital import WorkingCapitalPresentation
from scripts.benchmark_working_capital import compare_wc

PRIOR_END = date(2024, 3, 31)
START = date(2024, 4, 1)
END = date(2025, 3, 31)
BASIS = Basis(
    company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
)
DOC = "b" * 64


def rec(code, value, end=END, start=START, unit="units", **changes):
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
        "id": f"{code}_{end}_{start}",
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
                "e" * 64,
                set(),
            )
        ],
        references=references,
    )
    return f


def make_pres(start=START, end=END, **changes):
    return WorkingCapitalPresentation.model_validate(
        {
            "document_sha256": DOC,
            "basis": BASIS,
            "start": start,
            "end": end,
            "pages": [1],
            "notes": "Synthetic WC/CF presentation",
            "capital_expenditure_sign": "outflow_negative",
            "dividends_paid_sign": "outflow_negative",
            "inventories_zero_confirmed": False,
            "da_finance_excluded_from_exceptional": True,
        }
        | changes
    )


def by_code(results, end=END):
    return {r.metric_code: r for r in results if r.end == end}


def base_rows():
    return [
        # Prior BS
        rec("total_current_assets", "300", end=PRIOR_END),
        rec("total_current_liabilities", "200", end=PRIOR_END),
        rec("trade_receivables", "90", end=PRIOR_END),
        rec("inventories", "40", end=PRIOR_END),
        rec("trade_payables", "50", end=PRIOR_END),
        rec("total_assets", "900", end=PRIOR_END),
        # Current BS
        rec("total_current_assets", "400"),
        rec("total_current_liabilities", "200"),
        rec("trade_receivables", "110"),
        rec("inventories", "60"),
        rec("trade_payables", "70"),
        rec("total_assets", "1100"),
        # Current IS
        rec("revenue_operations", "1000"),
        rec("cost_of_sales", "500"),
        rec("profit_before_tax", "200"),
        rec("finance_costs", "20"),
        rec("depreciation_amortization", "50"),
        rec("profit_after_tax", "150"),
        # Current CF
        rec("cash_flow_operations", "200"),
        rec("cash_flow_investing", "-80"),
        rec("cash_flow_financing", "-60"),
        rec("capital_expenditure", "-50"),
        rec("dividends_paid", "-30"),
    ]


def test_working_capital_and_ccc_exact_days():
    f = make_fields(base_rows())
    r = by_code(analyze_working_capital(f, validate(f), [make_pres()]))

    assert r["net_working_capital"].value == Decimal(200)
    assert r["operating_working_capital"].value == Decimal(100)
    assert any("contract_assets" in a for a in r["operating_working_capital"].assumptions)
    # avg NWC = (100 + 200)/2 = 150 -> 150 / 1000 = 0.15
    assert r["nwc_to_revenue"].value == Decimal("0.15")
    # FY2025 has 365 days; avg AR=100, avg INV=50, avg AP=60
    assert r["dso"].period_days == 365
    assert r["dso"].value == Decimal("36.5")
    assert r["dio"].value == Decimal("36.5")
    assert r["dpo"].value == Decimal("43.8")
    assert r["cash_conversion_cycle"].value == Decimal("29.2")


def test_leap_year_period_days_366():
    rows = [
        rec("trade_receivables", "100", end=date(2023, 3, 31)),
        rec("trade_receivables", "100", end=date(2024, 3, 31)),
        rec(
            "revenue_operations",
            "366",
            start=date(2023, 4, 1),
            end=date(2024, 3, 31),
        ),
    ]
    f = make_fields(rows)
    r = by_code(analyze_working_capital(f), end=date(2024, 3, 31))
    assert r["dso"].period_days == 366
    assert r["dso"].value == Decimal(100)


def test_missing_cost_of_sales_blocks_dio_dpo_ccc():
    rows = [x for x in base_rows() if x["code"] != "cost_of_sales"]
    f = make_fields(rows)
    r = by_code(analyze_working_capital(f, validate(f), [make_pres()]))
    assert r["dso"].status == "COMPUTED"
    assert r["dio"].status == "INSUFFICIENT_DATA"
    assert r["dpo"].status == "INSUFFICIENT_DATA"
    assert r["cash_conversion_cycle"].status == "INSUFFICIENT_DATA"


def test_owc_missing_vs_confirmed_zero_inventory():
    rows = [x for x in base_rows() if x["code"] != "inventories"]
    f = make_fields(rows)
    r_miss = by_code(analyze_working_capital(f, validate(f), [make_pres()]))
    assert r_miss["operating_working_capital"].status == "INSUFFICIENT_DATA"

    r_conf = by_code(
        analyze_working_capital(
            f, validate(f), [make_pres(inventories_zero_confirmed=True)]
        )
    )
    assert r_conf["operating_working_capital"].status == "COMPUTED"
    assert r_conf["operating_working_capital"].value == Decimal(40)


def test_cash_flow_metrics_and_sign_conventions():
    f = make_fields(base_rows())
    r_unconf = by_code(analyze_working_capital(f, validate(f), ()))
    assert r_unconf["free_cash_flow"].status == "REVIEW_REQUIRED"
    assert r_unconf["dividend_payout_to_cfo"].status == "REVIEW_REQUIRED"
    assert r_unconf["cfo_to_ebitda_proxy"].status == "REVIEW_REQUIRED"
    assert r_unconf["cfo_to_pat"].status == "COMPUTED"

    r = by_code(analyze_working_capital(f, validate(f), [make_pres()]))
    assert r["free_cash_flow"].value == Decimal(150)
    assert r["fcf_margin"].value == Decimal("0.15")
    assert abs(r["cfo_to_pat"].value - Decimal(200) / Decimal(150)) < Decimal("1e-25")
    assert r["cfo_to_ebitda_proxy"].is_proxy is True
    assert abs(r["cfo_to_ebitda_proxy"].value - Decimal(200) / Decimal(270)) < Decimal(
        "1e-25"
    )
    assert r["capex_to_da"].value == Decimal(1)
    assert r["accruals_to_assets"].value == Decimal("-0.05")
    assert r["dividend_payout_to_cfo"].value == Decimal("0.15")
    assert r["dividend_payout_to_fcf"].value == Decimal("0.2")
    assert r["cash_flow_pattern"].pattern_label.startswith("(+, -, -)")

    # Outflow positive sign convention gives identical FCF / dividend payout
    rows_pos = [
        rec("capital_expenditure", "50")
        if x["code"] == "capital_expenditure"
        else rec("dividends_paid", "30")
        if x["code"] == "dividends_paid"
        else x
        for x in base_rows()
    ]
    f_pos = make_fields(rows_pos)
    r_pos = by_code(
        analyze_working_capital(
            f_pos,
            validate(f_pos),
            [
                make_pres(
                    capital_expenditure_sign="outflow_positive",
                    dividends_paid_sign="outflow_positive",
                )
            ],
        )
    )
    assert r_pos["free_cash_flow"].value == Decimal(150)
    assert r_pos["dividend_payout_to_cfo"].value == Decimal("0.15")


def test_negative_denominators_and_zero_cash_pattern():
    rows = [
        rec("profit_after_tax", "-40")
        if x["code"] == "profit_after_tax"
        else rec("cash_flow_operations", "-20")
        if x["code"] == "cash_flow_operations"
        else rec("cash_flow_investing", "0")
        if x["code"] == "cash_flow_investing"
        else x
        for x in base_rows()
    ]
    f = make_fields(rows)
    r = by_code(analyze_working_capital(f, validate(f), [make_pres()]))
    assert r["cfo_to_pat"].status == "NOT_APPLICABLE"
    assert r["dividend_payout_to_cfo"].status == "NOT_APPLICABLE"
    assert r["dividend_payout_to_fcf"].status == "NOT_APPLICABLE"
    assert r["cash_flow_pattern"].pattern_label == "(-, 0, -) zero_component_present"


def test_validation_fail_gates_only_dependent_metrics():
    rows = [
        *[
            rec("total_assets", "9999")
            if x["code"] == "total_assets" and x["end"] == str(END)
            else x
            for x in base_rows()
        ],
        # Complete BS subtotals so BS-001 and BS-002 evaluate to FAIL
        rec("total_non_current_assets", "700"),
        rec("total_non_current_liabilities", "350"),
        rec("total_equity", "550"),
    ]
    f = make_fields(rows)
    r = by_code(analyze_working_capital(f, validate(f), [make_pres()]))
    assert r["accruals_to_assets"].status == "REVIEW_REQUIRED"
    assert r["net_working_capital"].status == "REVIEW_REQUIRED"
    assert r["free_cash_flow"].status == "COMPUTED"
    assert r["cfo_to_pat"].status == "COMPUTED"


def test_determinism_immutability_and_benchmark():
    f = make_fields(base_rows())
    vals = validate(f)
    before = {k: v.model_dump_json() for k, v in f.items()}
    res1 = analyze_working_capital(f, vals, [make_pres()])
    res2 = analyze_working_capital(dict(reversed(list(f.items()))), vals, [make_pres()])
    assert res1 == res2
    assert before == {k: v.model_dump_json() for k, v in f.items()}

    report = compare_wc(
        [by_code(res1)["cash_flow_pattern"], by_code(res1)["free_cash_flow"]],
        [
            {
                "metric_code": "cash_flow_pattern",
                "end": str(END),
                "status": "COMPUTED",
                "expected_pattern": "(+, -, -) operating_self_funded_reinvesting_and_returning",
            },
            {
                "metric_code": "free_cash_flow",
                "end": str(END),
                "status": "COMPUTED",
                "expected_value": "150",
            },
        ],
    )
    assert report["counts"]["match"] == 2


def test_presentation_validation_rejects_bad_dates():
    with pytest.raises(ValueError, match="start date"):
        make_pres(start=END, end=END)
    with pytest.raises(ValueError, match="positive"):
        make_pres(pages=[0])
