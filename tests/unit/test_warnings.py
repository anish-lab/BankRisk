"""Synthetic Stage 3F financial warning and risk signal tests. No company data."""

from datetime import date
from decimal import Decimal

from backend.app.analysis.preparation import prepare
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.trends import analyze_trends
from backend.app.analysis.validation import validate
from backend.app.analysis.warnings import detect_warnings
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.extraction import SCALE
from backend.app.schemas.catalog import CATALOG, StatementType
from backend.app.schemas.ratios import RatioPresentation
from backend.app.schemas.warnings import load_thresholds
from backend.app.schemas.working_capital import WorkingCapitalPresentation

DOC = "e" * 64


def rec(code, value, end, start=None, *, standard="IND AS", unit="units", **changes):
    statement = CATALOG[code].statement
    if statement != StatementType.BALANCE and start is None:
        start = date(end.year - 1, 4, 1)
    row = {
        "code": code,
        "company": "Synthetic",
        "scope": "consolidated",
        "standard": standard,
        "currency": "INR",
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


def run_pipeline(rows, peer_medians=None, ratio_pres=(), wc_pres=()):
    f, _ = prepare(
        [
            (
                {"path": "synthetic.pdf", "sha256": DOC, "observations": list(rows)},
                "synthetic.json",
                "f" * 64,
                set(),
            )
        ]
    )
    vals = validate(f)
    ratios = compute_ratios(f, vals, ratio_pres)
    wc = analyze_working_capital(f, vals, wc_pres)
    trends = analyze_trends(f, ratios=ratios, wc_results=wc)
    report = detect_warnings(
        validations=vals,
        ratios=ratios,
        wc_results=wc,
        trends=trends,
        peer_medians=peer_medians,
    )
    return f, report


def get_sig(report, rule_id, end):
    return next(
        w for w in report.warnings if w.rule_id == rule_id and w.period_end == end
    )


def healthy_multi_year_rows():
    rows = []
    for i, yr in enumerate((2023, 2024, 2025)):
        e = date(yr, 3, 31)
        rev = Decimal(1000 + i * 100)
        emp = rev * Decimal(
            "0.55"
        )  # Structurally high IT services employee cost (stable 55%)
        pat = rev * Decimal("0.20")
        cfo = pat * Decimal("1.10")
        rows.extend(
            [
                rec("revenue_operations", str(rev), e),
                rec("employee_expense", str(emp), e),
                rec("finance_costs", "10", e),
                rec("profit_before_tax", str(rev * Decimal("0.25")), e),
                rec("profit_after_tax", str(pat), e),
                rec("cash_flow_operations", str(cfo), e),
                rec("total_current_assets", str(400 + i * 20), e),
                rec("total_current_liabilities", "200", e),
                rec("total_non_current_assets", str(600 + i * 30), e),
                rec("total_non_current_liabilities", "100", e),
                rec("total_assets", str(1000 + i * 50), e),
                rec("total_equity", str(700 + i * 50), e),
                rec("current_borrowings", "20", e),
                rec("non_current_borrowings", "80", e),
                rec("current_lease_liabilities", "10", e),
                rec("non_current_lease_liabilities", "20", e),
                rec("trade_receivables", str(100 + i * 10), e),
            ]
        )
    return rows


def test_healthy_company_zero_financial_risk_false_positives():
    _, report = run_pipeline(healthy_multi_year_rows())
    fin_triggered = [
        w
        for w in report.warnings
        if w.signal_kind == "financial_risk"
        and w.status == "TRIGGERED"
        and w.period_end == date(2025, 3, 31)
    ]
    assert not fin_triggered
    # Stable 55% employee cost ratio must stay CLEAR
    emp_sig = get_sig(report, "PROF-002", date(2025, 3, 31))
    assert emp_sig.status == "CLEAR"
    assert all("default probability" in w.credit_disclaimer for w in report.warnings)


def test_employee_cost_ratio_requires_historical_and_peer_context():
    rows = [
        rec("revenue_operations", "1000", date(2023, 3, 31)),
        rec("employee_expense", "500", date(2023, 3, 31)),  # 50%
        rec("profit_after_tax", "200", date(2023, 3, 31)),
        rec("revenue_operations", "1000", date(2024, 3, 31)),
        rec("employee_expense", "520", date(2024, 3, 31)),  # 52% (+200 bps)
        rec("profit_after_tax", "180", date(2024, 3, 31)),  # -200 bps
        rec("revenue_operations", "1000", date(2025, 3, 31)),
        rec("employee_expense", "545", date(2025, 3, 31)),  # 54.5% (+250 bps)
        rec("profit_after_tax", "150", date(2025, 3, 31)),  # -300 bps
    ]
    _, report = run_pipeline(
        rows, peer_medians={("employee_cost_ratio", date(2025, 3, 31)): Decimal("0.51")}
    )
    # Single year without prior trend stays INSUFFICIENT_DATA
    assert get_sig(report, "PROF-002", date(2023, 3, 31)).status == "INSUFFICIENT_DATA"
    # Persistent 2-year rise + margin compression triggers moderate
    sig25 = get_sig(report, "PROF-002", date(2025, 3, 31))
    assert sig25.status == "TRIGGERED" and sig25.severity == "moderate"
    assert sig25.persistence == "multi_period"


def test_liquidity_temporary_vs_persistent_critical():
    rows = [
        rec("total_current_assets", "240", date(2023, 3, 31)),
        rec("total_current_liabilities", "200", date(2023, 3, 31)),  # 1.20x
        rec("total_current_assets", "180", date(2024, 3, 31)),
        rec("total_current_liabilities", "200", date(2024, 3, 31)),  # 0.90x
        rec("total_current_assets", "120", date(2025, 3, 31)),
        rec(
            "total_current_liabilities", "200", date(2025, 3, 31)
        ),  # 0.60x (2 declining yrs)
    ]
    _, report = run_pipeline(rows)
    s25 = get_sig(report, "LIQ-001", date(2025, 3, 31))
    assert s25.status == "TRIGGERED"
    assert s25.severity == "critical"
    assert s25.persistence == "multi_period"

    # Single-period dip with no multi-year decline -> low
    rows_temp = [
        rec("total_current_assets", "300", date(2024, 3, 31)),
        rec("total_current_liabilities", "200", date(2024, 3, 31)),  # 1.50x
        rec("total_current_assets", "230", date(2025, 3, 31)),
        rec("total_current_liabilities", "200", date(2025, 3, 31)),  # 1.15x
    ]
    _, r_temp = run_pipeline(rows_temp)
    s_temp = get_sig(r_temp, "LIQ-001", date(2025, 3, 31))
    assert s_temp.status == "TRIGGERED" and s_temp.severity == "low"
    assert s_temp.persistence == "single_period"


def test_leverage_cash_conversion_divergence_and_dso_stretch():
    rows = []
    # 4 years so average-balance DSO yields 2 consecutive YoY stretch years (2024 & 2025)
    pats = [90, 100, 120, 145]
    cfos = [110, 100, 95, 85]
    ars = [70, 100, 160, 230]
    debts = [80, 100, 160, 250]
    for i, yr in enumerate((2022, 2023, 2024, 2025)):
        e = date(yr, 3, 31)
        rows.extend(
            [
                rec("revenue_operations", "1000", e),
                rec("profit_after_tax", str(pats[i]), e),
                rec("profit_before_tax", str(pats[i] + 30), e),
                rec("finance_costs", "120", e),
                rec("cash_flow_operations", str(cfos[i]), e),
                rec("trade_receivables", str(ars[i]), e),
                rec("total_assets", str(980 + i * 20), e),
                rec("total_equity", "100", e),
                rec("current_borrowings", str(debts[i] // 2), e),
                rec("non_current_borrowings", str(debts[i] - debts[i] // 2), e),
                rec("current_lease_liabilities", "25", e),
                rec("non_current_lease_liabilities", "25", e),
            ]
        )
    _, report = run_pipeline(rows)
    assert get_sig(report, "CFW-002", date(2024, 3, 31)).severity == "moderate"
    assert get_sig(report, "CFW-002", date(2025, 3, 31)).severity == "high"
    assert get_sig(report, "CFW-001", date(2025, 3, 31)).severity == "moderate"
    assert get_sig(report, "WC-001", date(2025, 3, 31)).severity == "high"
    assert get_sig(report, "LEV-001", date(2025, 3, 31)).severity == "critical"
    # (175 + 120) / 120 = 2.46x -> below 3.00x watch, above 2.00x low -> severity "low"
    assert get_sig(report, "COV-001", date(2025, 3, 31)).severity == "low"
    # Sustained 3-year CFO decline triggers HIST-001
    assert get_sig(report, "HIST-001", date(2025, 3, 31)).status == "TRIGGERED"


def test_data_quality_separated_from_financial_risk_and_missing_not_clear():
    # Corrupt total_assets so BS-001 & BS-002 FAIL; standard=None triggers DQ-002
    rows = [
        rec("total_assets", "9999", date(2025, 3, 31), standard=None),
        rec("total_current_assets", "400", date(2025, 3, 31), standard=None),
        rec("total_non_current_assets", "600", date(2025, 3, 31), standard=None),
        rec("total_current_liabilities", "200", date(2025, 3, 31), standard=None),
        rec("total_non_current_liabilities", "300", date(2025, 3, 31), standard=None),
        rec("total_equity", "500", date(2025, 3, 31), standard=None),
    ]
    _, report = run_pipeline(rows)
    dq1 = get_sig(report, "DQ-001", date(2025, 3, 31))
    assert dq1.signal_kind == "data_quality"
    assert dq1.severity == "high"
    # Missing revenue/margin stays INSUFFICIENT_DATA, never CLEAR
    assert get_sig(report, "PROF-001", date(2025, 3, 31)).status == "INSUFFICIENT_DATA"
    # Unconfirmed standard emits informational DQ-002
    assert any(
        w.rule_id == "DQ-002" and w.severity == "informational" for w in report.warnings
    )


def test_determinism_immutability_and_no_duplicates():
    rows = healthy_multi_year_rows()
    f, r1 = run_pipeline(rows)
    before = {k: v.model_dump_json() for k, v in f.items()}
    _, r2 = run_pipeline(rows)
    assert r1 == r2
    assert before == {k: v.model_dump_json() for k, v in f.items()}
    keys = [w.dedup_key for w in r1.warnings]
    assert len(keys) == len(set(keys))
    assert load_thresholds().version == "1.0"
    assert RatioPresentation and WorkingCapitalPresentation


def test_consistency_issue_preserves_exact_basis_in_warnings():
    rows = [
        rec("total_assets", "1000", date(2025, 3, 31), standard="IFRS", id="ta_ifrs"),
        rec(
            "total_assets",
            "1000",
            date(2025, 3, 31),
            standard="IND AS",
            id="ta_indas_1",
        ),
        rec(
            "total_assets",
            "1500",
            date(2025, 3, 31),
            standard="IND AS",
            id="ta_indas_2",
        ),
    ]
    _, report = run_pipeline(rows)
    rc = [
        w
        for w in report.warnings
        if w.rule_id == "DQ-002" and "restatement_conflict" in w.dedup_key
    ]
    assert len(rc) == 1
    assert rc[0].basis.standard == "IND AS"


def test_duplicate_consistency_details_are_order_independent():
    from backend.app.schemas.analysis import Basis
    from backend.app.schemas.trends import ConsistencyIssue, TrendReport

    basis = Basis(
        company="Synthetic", scope="consolidated", standard="IND AS", currency="INR"
    )
    issues = tuple(
        ConsistencyIssue(
            company=basis.company,
            basis=basis,
            issue_type="restatement_conflict",
            detail=detail,
            affected_ends=(date(2025, 3, 31),),
        )
        for detail in ("Assets conflict", "Equity conflict")
    )
    first = detect_warnings(trends=TrendReport(consistency_issues=issues))
    second = detect_warnings(
        trends=TrendReport(consistency_issues=tuple(reversed(issues)))
    )
    assert first == second
    assert len(first.warnings) == 1
    assert first.warnings[0].explanation == "Assets conflict\nEquity conflict"
