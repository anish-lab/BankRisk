"""Synthetic Stage 3E multi-period trend and growth tests. No company data."""

from datetime import date
from decimal import Decimal

from backend.app.analysis.preparation import prepare
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.trends import analyze_trends
from backend.app.analysis.validation import validate
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.extraction import SCALE
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import CATALOG, StatementType
from scripts.benchmark_trends import compare_trends

DOC = "c" * 64


def rec(
    code,
    value,
    end,
    start=None,
    *,
    scope="consolidated",
    standard="IND AS",
    currency="INR",
    unit="units",
    **changes,
):
    statement = CATALOG[code].statement
    if statement != StatementType.BALANCE and start is None:
        start = date(end.year - 1, 4, 1)
    row = {
        "code": code,
        "company": "Synthetic",
        "scope": scope,
        "standard": standard,
        "currency": currency,
        "statement": statement,
        "start": None if statement == StatementType.BALANCE else str(start),
        "end": str(end),
        "sha256": DOC,
        "filename": "synthetic.pdf",
        "id": f"{code}_{end}_{scope}_{standard}",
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


def make_fields(rows):
    f, _ = prepare(
        [
            (
                {"path": "synthetic.pdf", "sha256": DOC, "observations": list(rows)},
                "synthetic.json",
                "d" * 64,
                set(),
            )
        ]
    )
    return f


def test_five_year_revenue_cagr_and_direction():
    # Exact 10% annual growth from 100 to 161.051 over 5 years
    vals = ["100", "110", "121", "133.1", "146.41", "161.051"]
    rows = [
        rec("revenue_operations", v, date(2021 + i, 3, 31))
        for i, v in enumerate(vals)
    ]
    f = make_fields(rows)
    report = analyze_trends(f)

    s = next(x for x in report.series if x.metric_code == "revenue_operations")
    assert s.origin == "reported"
    assert s.direction == "expanding"
    assert s.period_count == 6
    assert s.consecutive_deterioration_years == 0

    cagr = next(x for x in report.cagrs if x.metric_code == "revenue_operations")
    assert cagr.status == "COMPUTED"
    assert cagr.is_five_year_window is True
    assert cagr.years == Decimal(5)
    assert abs(cagr.value - Decimal("0.1")) < Decimal("1e-25")

    # Verify all revenue YoY changes are exactly +10%
    rev_yoys = [y for y in report.yoy_changes if y.metric_code == "revenue_operations"]
    assert len(rev_yoys) == 5
    assert all(
        y.percent_status == "COMPUTED" and y.percent_change == Decimal("0.1")
        for y in rev_yoys
    )


def test_negative_zero_and_sign_flip_growth_guards():
    rows = [
        rec("profit_after_tax", "-100", date(2021, 3, 31)),
        rec("profit_after_tax", "-60", date(2022, 3, 31)),   # loss narrowed
        rec("profit_after_tax", "-90", date(2023, 3, 31)),   # loss expanded
        rec("profit_after_tax", "20", date(2024, 3, 31)),    # turned profitable
        rec("profit_after_tax", "0", date(2025, 3, 31)),     # down 100%
        rec("profit_after_tax", "50", date(2026, 3, 31)),    # from zero base
    ]
    report = analyze_trends(make_fields(rows))
    yoys = {y.current_end: y for y in report.yoy_changes}

    y22 = yoys[date(2022, 3, 31)]
    assert y22.percent_status == "NOT_APPLICABLE" and y22.percent_change is None
    assert y22.absolute_change == Decimal(40) and y22.loss_outcome == "loss_narrowed"

    y23 = yoys[date(2023, 3, 31)]
    assert y23.percent_status == "NOT_APPLICABLE" and y23.percent_change is None
    assert y23.absolute_change == Decimal(-30) and y23.loss_outcome == "loss_expanded"
    assert "loss_expansion" in y23.deterioration_flags

    y24 = yoys[date(2024, 3, 31)]
    assert y24.percent_status == "NOT_APPLICABLE" and y24.loss_outcome == "turned_profitable"

    y25 = yoys[date(2025, 3, 31)]
    assert y25.percent_status == "COMPUTED" and y25.percent_change == Decimal(-1)

    y26 = yoys[date(2026, 3, 31)]
    assert y26.percent_status == "NOT_APPLICABLE" and "zero_starting_value" in y26.reasons

    # CAGR cannot start from negative value
    cagr = next(x for x in report.cagrs if x.metric_code == "profit_after_tax")
    assert cagr.status == "NOT_APPLICABLE"
    assert "non_positive_start_value" in cagr.reasons


def test_cfi_cff_negative_outflows_not_labeled_loss_expansion():
    rows = [
        rec("cash_flow_investing", "-50", date(2024, 3, 31)),
        rec("cash_flow_investing", "-90", date(2025, 3, 31)),
        rec("cash_flow_financing", "-100", date(2024, 3, 31)),
        rec("cash_flow_financing", "-150", date(2025, 3, 31)),
    ]
    report = analyze_trends(make_fields(rows))
    for code in ("cash_flow_investing", "cash_flow_financing"):
        y = next(x for x in report.yoy_changes if x.metric_code == code)
        assert y.percent_status == "NOT_APPLICABLE"
        assert y.loss_outcome == "not_applicable"
        assert "loss_expansion" not in y.deterioration_flags


def test_margin_compression_in_bps_and_profit_vs_cash():
    rows = [
        rec("revenue_operations", "1000", date(2024, 3, 31)),
        rec("profit_after_tax", "200", date(2024, 3, 31)),
        rec("cash_flow_operations", "200", date(2024, 3, 31)),
        rec("revenue_operations", "1000", date(2025, 3, 31)),
        rec("profit_after_tax", "150", date(2025, 3, 31)),   # margin 20% -> 15% (-500 bps)
        rec("cash_flow_operations", "190", date(2025, 3, 31)),  # CFO fell 5%, PAT fell 25%
    ]
    f = make_fields(rows)
    ratios = compute_ratios(f, validate(f))
    report = analyze_trends(f, ratios=ratios)

    npm_yoy = next(y for y in report.yoy_changes if y.metric_code == "net_profit_margin")
    assert npm_yoy.origin == "calculated"
    assert npm_yoy.bps_change == Decimal(-500)
    assert "margin_compression" in npm_yoy.deterioration_flags
    assert npm_yoy.percent_change is None

    pvc = report.profit_vs_cash[0]
    assert pvc.status == "COMPUTED"
    assert pvc.divergence_flag == "cfo_outpaced_profit"
    assert pvc.growth_gap_pct == Decimal("0.2")


def test_asset_liability_debt_growth_and_maturities_guard():
    rows = [
        rec("total_assets", "1000", date(2024, 3, 31)),
        rec("total_assets", "1100", date(2025, 3, 31)),          # +10%
        rec("total_current_liabilities", "200", date(2024, 3, 31)),
        rec("total_non_current_liabilities", "300", date(2024, 3, 31)),
        rec("total_current_liabilities", "250", date(2025, 3, 31)),
        rec("total_non_current_liabilities", "350", date(2025, 3, 31)),  # 500->600 (+20%)
        rec("current_borrowings", "50", date(2024, 3, 31)),
        rec("non_current_borrowings", "150", date(2024, 3, 31)),
        rec("current_borrowings", "80", date(2025, 3, 31)),
        rec("non_current_borrowings", "180", date(2025, 3, 31)),         # 200->260 (+30%)
    ]
    report = analyze_trends(make_fields(rows))
    liab_yoy = next(y for y in report.yoy_changes if y.metric_code == "total_liabilities_effective")
    assert liab_yoy.origin == "calculated"
    assert liab_yoy.percent_change == Decimal("0.2")
    assert "liabilities_growth_exceeds_asset_growth" in liab_yoy.deterioration_flags

    debt_yoy = next(y for y in report.yoy_changes if y.metric_code == "gross_debt_excl_leases")
    assert debt_yoy.percent_change == Decimal("0.3")
    assert "debt_growth_exceeds_asset_growth" in debt_yoy.deterioration_flags

    # Presence of current_debt_maturities without confirmation blocks gross_debt
    rows_mat = [*rows, rec("current_debt_maturities", "20", date(2025, 3, 31))]
    report_mat = analyze_trends(make_fields(rows_mat))
    debt_mat = next(y for y in report_mat.yoy_changes if y.metric_code == "gross_debt_excl_leases")
    assert debt_mat.status == "REVIEW_REQUIRED"


def test_period_length_mismatch_and_non_consecutive_gap():
    rows = [
        rec("revenue_operations", "500", date(2024, 3, 31), start=date(2023, 10, 1)),  # ~6m
        rec("revenue_operations", "1000", date(2025, 3, 31), start=date(2024, 4, 1)),  # 12m
        rec("total_assets", "1000", date(2022, 3, 31)),
        rec("total_assets", "1200", date(2024, 3, 31)),  # gap skips 2023
    ]
    report = analyze_trends(make_fields(rows))
    rev_yoy = next(y for y in report.yoy_changes if y.metric_code == "revenue_operations")
    assert rev_yoy.status == "REVIEW_REQUIRED"
    assert "period_length_mismatch" in rev_yoy.consistency_flags

    ta_yoy = next(y for y in report.yoy_changes if y.metric_code == "total_assets")
    assert ta_yoy.status == "REVIEW_REQUIRED"
    assert "non_consecutive_period" in ta_yoy.consistency_flags
    assert any(i.issue_type == "missing_intermediate_year" for i in report.consistency_issues)


def test_multiple_standards_and_scopes_separated():
    rows = [
        rec("total_assets", "1000", date(2024, 3, 31), standard="IND AS", scope="consolidated"),
        rec("total_assets", "1100", date(2025, 3, 31), standard="IFRS", scope="consolidated"),
        rec("total_assets", "800", date(2024, 3, 31), standard="IND AS", scope="standalone"),
    ]
    report = analyze_trends(make_fields(rows))
    issue_types = {i.issue_type for i in report.consistency_issues}
    assert "multiple_standards" in issue_types
    assert "multiple_scopes" in issue_types
    # Ensure no YoY mixes IND AS and IFRS
    assert not report.yoy_changes


def test_determinism_immutability_and_benchmark():
    rows = [
        rec("revenue_operations", "1000", date(2024, 3, 31)),
        rec("revenue_operations", "1100", date(2025, 3, 31)),
        rec("cash_flow_operations", "200", date(2024, 3, 31)),
        rec("cash_flow_operations", "240", date(2025, 3, 31)),
        rec("total_assets", "900", date(2024, 3, 31)),
        rec("total_assets", "1000", date(2025, 3, 31)),
    ]
    f = make_fields(rows)
    wc = analyze_working_capital(f)
    before = {k: v.model_dump_json() for k, v in f.items()}
    r1 = analyze_trends(f, wc_results=wc)
    r2 = analyze_trends(dict(reversed(list(f.items()))), wc_results=wc)
    assert r1 == r2
    assert before == {k: v.model_dump_json() for k, v in f.items()}

    bench = compare_trends(
        r1,
        [
            {
                "kind": "yoy",
                "company": "Synthetic",
                "scope": "consolidated",
                "metric_code": "revenue_operations",
                "start_end": "2024-03-31",
                "end_end": "2025-03-31",
                "status": "COMPUTED",
                "field": "percent_change",
                "expected_value": "0.1",
            },
            {
                "kind": "cagr",
                "company": "Synthetic",
                "scope": "consolidated",
                "metric_code": "revenue_operations",
                "start_end": "2024-03-31",
                "end_end": "2025-03-31",
                "status": "COMPUTED",
                "expected_value": "0.1",
            },
        ],
    )
    assert bench["counts"]["match"] == 2
    assert Basis(company="Synthetic", scope="consolidated", standard="IND AS", currency="INR")
