"""Synthetic Stage 3G peer comparison and statistical tests. No company data."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.analysis.peers import _midrank_percentile, _quantile, compare_peers
from backend.app.schemas.analysis import Basis
from backend.app.schemas.ratios import RatioResult
from backend.app.schemas.working_capital import WorkingCapitalResult
from scripts.benchmark_peers import compare_peer_benchmark

END = date(2025, 3, 31)
START = date(2024, 4, 1)


def make_ratio(
    company,
    code,
    value,
    *,
    scope="consolidated",
    standard="IND AS",
    currency="INR",
    end=END,
    status="COMPUTED",
    data_quality="validated",
    unit="ratio",
):
    return RatioResult(
        ratio_id=f"{company}_{code}_{end}_{standard}_{currency}",
        metric_code=code,
        category="profitability",
        formula="synthetic",
        unit=unit,
        basis=Basis(company=company, scope=scope, standard=standard, currency=currency),
        start=START,
        end=end,
        value=Decimal(value) if value is not None else None,
        status=status,
        data_quality=data_quality if status == "COMPUTED" else "unavailable",
        balance_basis="as_of",
        inputs=(),
        input_observation_ids=(),
    )


def make_wc(company, code, value, *, end=END, unit="days", standard="IND AS"):
    return WorkingCapitalResult(
        metric_id=f"{company}_{code}_{end}",
        metric_code=code,
        group="working_capital",
        formula="synthetic",
        unit=unit,
        basis=Basis(company=company, scope="consolidated", standard=standard, currency="INR"),
        start=START,
        end=end,
        period_days=365,
        value=Decimal(value),
        status="COMPUTED",
        data_quality="provisional",
        balance_basis="average_balance",
        inputs=(),
        input_observation_ids=(),
    )


def test_exact_quantile_and_midrank_percentile_math():
    vals = [Decimal(10), Decimal(20), Decimal(30), Decimal(40)]
    assert _quantile(vals, Decimal("0.25")) == Decimal("17.5")
    assert _quantile(vals, Decimal("0.5")) == Decimal(25)
    assert _quantile(vals, Decimal("0.75")) == Decimal("32.5")
    assert _midrank_percentile(vals, Decimal(10)) == Decimal("12.5")
    assert _midrank_percentile(vals, Decimal(20)) == Decimal("37.5")
    assert _midrank_percentile(vals, Decimal(40)) == Decimal("87.5")

    tied = [Decimal(10), Decimal(20), Decimal(20), Decimal(40)]
    assert _midrank_percentile(tied, Decimal(20)) == Decimal(50)


def test_four_peer_comparison_positions_and_contextual_metric():
    companies = ("A", "B", "C", "D")
    ratios = [
        make_ratio("A", "net_profit_margin", "0.25", unit="percent"),
        make_ratio("B", "net_profit_margin", "0.20", unit="percent"),
        make_ratio("C", "net_profit_margin", "0.15", unit="percent"),
        make_ratio("D", "net_profit_margin", "0.10", unit="percent"),
        # Contextual metric: employee_cost_ratio never strength or weakness
        make_ratio("A", "employee_cost_ratio", "0.50", unit="percent"),
        make_ratio("B", "employee_cost_ratio", "0.55", unit="percent"),
        make_ratio("C", "employee_cost_ratio", "0.58", unit="percent"),
        make_ratio("D", "employee_cost_ratio", "0.60", unit="percent"),
    ]
    wc = [
        make_wc("A", "dso", "50"),
        make_wc("B", "dso", "60"),
        make_wc("C", "dso", "70"),
        make_wc("D", "dso", "90"),
    ]
    report = compare_peers(
        companies=companies,
        period_end=END,
        ratios=ratios,
        wc_results=wc,
        target_company="A",
    )
    by_m = {c.metric_code: c for c in report.comparisons}

    npm = by_m["net_profit_margin"]
    assert npm.eligible_count == 4 and npm.excluded_count == 0
    assert npm.median_value == Decimal("0.175")
    assert npm.q1_value == Decimal("0.1375")
    assert npm.q3_value == Decimal("0.2125")
    assert npm.target_rank == 1
    assert npm.target_percentile == Decimal("87.5")
    assert npm.bps_vs_median == Decimal(750)
    assert npm.position == "relative_strength"
    assert npm.comparison_quality == "validated"

    emp = by_m["employee_cost_ratio"]
    assert emp.direction == "contextual"
    assert emp.position == "contextual"

    # lower_is_better: A has lowest DSO (50) -> rank 1 & relative_strength
    dso = by_m["dso"]
    assert dso.target_rank == 1 and dso.position == "relative_strength"
    assert dso.comparison_quality == "provisional"

    sum_a = next(s for s in report.company_summaries if s.company == "A")
    assert "net_profit_margin" in sum_a.strengths
    assert "dso" in sum_a.strengths
    assert "employee_cost_ratio" in sum_a.contextual_metrics
    assert "employee_cost_ratio" not in sum_a.strengths
    assert "employee_cost_ratio" not in sum_a.weaknesses


def test_small_peer_group_and_missing_exclusions():
    ratios = [
        make_ratio("A", "current_ratio", "2.0"),
        make_ratio("B", "current_ratio", "1.5"),
        make_ratio("C", "current_ratio", None, status="REVIEW_REQUIRED"),
    ]
    report = compare_peers(
        companies=("A", "B", "C", "D"),
        period_end=END,
        ratios=ratios,
        target_company="A",
    )
    cr = next(c for c in report.comparisons if c.metric_code == "current_ratio")
    assert cr.eligible_count == 2 and cr.excluded_count == 2
    assert cr.q1_value is None and cr.q3_value is None and cr.target_percentile is None
    assert cr.position == "insufficient_peers"
    assert "insufficient_peer_count_for_quartiles" in cr.reasons
    reasons = {e.company: e.reason for e in cr.excluded_peers}
    assert reasons["C"] == "review_required"
    assert reasons["D"] == "missing_metric"


def test_strict_basis_currency_period_and_standard_isolation():
    ratios = [
        make_ratio("A", "current_ratio", "2.0", standard="IND AS"),
        make_ratio("B", "current_ratio", "1.8", standard="IFRS"),
        make_ratio("C", "current_ratio", "2.2", standard=None),
        make_ratio("D", "current_ratio", "1.9", currency="USD"),
        make_ratio("E", "current_ratio", "2.1", scope="standalone"),
        make_ratio("F", "current_ratio", "2.5", end=date(2024, 12, 31)),
    ]
    # Strict default: only A matches!
    r_strict = compare_peers(
        companies=("A", "B", "C", "D", "E", "F"),
        period_end=END,
        ratios=ratios,
        target_company="A",
    )
    cr = next(c for c in r_strict.comparisons if c.metric_code == "current_ratio")
    assert [p.company for p in cr.included_peers] == ["A"]
    excl = {e.company: e.reason for e in cr.excluded_peers}
    assert excl["B"] == "standard_mismatch"
    assert excl["C"] == "standard_mismatch"
    assert excl["D"] == "currency_mismatch"
    assert excl["E"] == "scope_mismatch"
    assert excl["F"] == "period_mismatch"

    # Opt-in allow_unconfirmed_standard still blocks explicit IFRS vs IND AS!
    r_opt = compare_peers(
        companies=("A", "B", "C", "F"),
        period_end=END,
        ratios=ratios,
        target_company="A",
        max_period_gap_days=90,
        allow_unconfirmed_standard=True,
    )
    cr_opt = next(c for c in r_opt.comparisons if c.metric_code == "current_ratio")
    assert sorted(p.company for p in cr_opt.included_peers) == ["A", "C", "F"]
    assert cr_opt.unconfirmed_standard_included is True
    assert cr_opt.comparison_quality == "provisional"
    assert any(p.company == "F" and p.period_gap_days == 90 for p in cr_opt.included_peers)


def test_determinism_validation_errors_and_benchmark():
    ratios = [
        make_ratio("A", "current_ratio", "2.0"),
        make_ratio("B", "current_ratio", "1.5"),
        make_ratio("C", "current_ratio", "2.5"),
    ]
    r1 = compare_peers(companies=("A", "B", "C"), period_end=END, ratios=ratios, target_company="A")
    r2 = compare_peers(companies=("A", "B", "C"), period_end=END, ratios=list(reversed(ratios)), target_company="A")
    assert r1 == r2

    bench = compare_peer_benchmark(
        r1,
        [
            {
                "metric_code": "current_ratio",
                "eligible_count": "3",
                "median_value": "2.0",
                "q1_value": "1.75",
                "q3_value": "2.25",
                "target_rank": "2",
                "target_percentile": "50",
            }
        ],
    )
    assert bench["counts"]["match"] == 1

    with pytest.raises(ValueError, match="target_company"):
        compare_peers(companies=("A", "B"), period_end=END, target_company="Z")
