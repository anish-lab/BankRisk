"""Deterministic, read-only Stage 3G peer comparison and analytical benchmarking."""

import hashlib
from decimal import Decimal, localcontext
from math import ceil, floor

from backend.app.schemas.peers import (
    CompanyPeerSummary,
    ExcludedPeer,
    PeerComparisonReport,
    PeerMetricComparison,
    PeerObservation,
)
from backend.app.schemas.trends import TrendReport

STATISTICAL_METHODOLOGY = (
    "Linear-interpolation quantiles (R-7 / PERCENTILE.INC): h = p * (n - 1), "
    "Q(p) = x[floor(h)] + (h - floor(h)) * (x[ceil(h)] - x[floor(h)]). "
    "Quartiles/IQR/percentile require n >= 3 eligible peers. "
    "Target percentile uses tie-aware mid-rank empirical formula: "
    "((count(v < target) + 0.5 * count(v == target)) / n) * 100. "
    "Target rank uses standard competition ranking (1 = most favorable for "
    "higher_is_better/lower_is_better; ascending descriptive rank for contextual). "
    "Position labels (strength/weakness) require n >= 3 and never modify Stage 3F risk severities."
)

# (metric_code, domain, source, direction, is_proxy, unit)
PEER_SPECS = (
    # Liquidity
    ("current_ratio", "liquidity", "ratio", "higher_is_better", False, "ratio"),
    ("strict_cash_ratio", "liquidity", "ratio", "higher_is_better", False, "ratio"),
    ("quick_ratio", "liquidity", "ratio", "higher_is_better", False, "ratio"),
    # Profitability
    ("net_profit_margin", "profitability", "ratio", "higher_is_better", False, "percent"),
    ("pbt_margin", "profitability", "ratio", "higher_is_better", False, "percent"),
    ("ebit_proxy_margin", "profitability", "ratio", "higher_is_better", True, "percent"),
    ("employee_cost_ratio", "profitability", "ratio", "contextual", False, "percent"),
    ("roa", "profitability", "ratio", "higher_is_better", False, "percent"),
    ("roe_total_equity", "profitability", "ratio", "higher_is_better", False, "percent"),
    # Leverage & Solvency
    ("total_liabilities_to_equity", "leverage", "ratio", "lower_is_better", False, "ratio"),
    ("equity_ratio", "leverage", "ratio", "higher_is_better", False, "ratio"),
    ("debt_to_equity_incl_leases", "leverage", "ratio", "lower_is_better", False, "ratio"),
    ("interest_coverage_proxy", "leverage", "ratio", "higher_is_better", True, "multiple"),
    # Working Capital
    ("nwc_to_revenue", "working_capital", "wc", "contextual", False, "ratio"),
    ("dso", "working_capital", "wc", "lower_is_better", False, "days"),
    # Cash Flow
    ("fcf_margin", "cash_flow", "wc", "higher_is_better", False, "percent"),
    ("cfo_to_pat", "cash_flow", "wc", "higher_is_better", False, "ratio"),
    ("accruals_to_assets", "cash_flow", "wc", "lower_is_better", False, "ratio"),
    # Five-Year Performance
    ("revenue_operations", "five_year_performance", "cagr5", "higher_is_better", False, "percent"),
    ("profit_after_tax", "five_year_performance", "cagr5", "higher_is_better", False, "percent"),
    ("total_assets", "five_year_performance", "cagr5", "higher_is_better", False, "percent"),
)


def _quantile(sorted_vals: list[Decimal], p: Decimal) -> Decimal:
    """Exact Decimal R-7 linear interpolation quantile."""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("Cannot compute quantile of empty list")
    if n == 1:
        return sorted_vals[0]
    with localcontext() as ctx:
        ctx.prec = 50
        h = p * Decimal(n - 1)
        lo = floor(h)
        hi = ceil(h)
        if lo == hi:
            return sorted_vals[lo]
        frac = h - Decimal(lo)
        return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _midrank_percentile(sorted_vals: list[Decimal], target: Decimal) -> Decimal:
    """Exact Decimal tie-aware mid-rank empirical percentile in (0, 100)."""
    n = Decimal(len(sorted_vals))
    less = sum(1 for v in sorted_vals if v < target)
    equal = sum(1 for v in sorted_vals if v == target)
    with localcontext() as ctx:
        ctx.prec = 50
        return ((Decimal(less) + Decimal("0.5") * Decimal(equal)) / n) * Decimal(100)


def _competition_rank(vals: list[Decimal], target: Decimal, direction: str) -> int:
    if direction == "higher_is_better":
        return 1 + sum(1 for v in vals if v > target)
    # lower_is_better & contextual both rank ascending
    return 1 + sum(1 for v in vals if v < target)


def _standard_compatible(
    candidate_std: str | None,
    reference_std: str | None,
    allow_unconfirmed_standard: bool,
) -> tuple[bool, bool]:
    """Return (compatible, unconfirmed_used). Never mix explicit IND AS and IFRS."""
    if candidate_std == reference_std:
        if reference_std is None:
            return True, True
        return True, False
    if allow_unconfirmed_standard and (candidate_std is None or reference_std is None):
        return True, True
    return False, False


def _select_candidate(
    items: list,
    period_end,
    scope: str,
    currency: str,
    reference_standard: str | None,
    max_period_gap_days: int,
    allow_unconfirmed_standard: bool,
    end_attr: str = "end",
):
    """Select the single best compatible observation for a company, or return exclusion."""
    scoped = [x for x in items if x.basis.scope == scope]
    if not scoped:
        return None, ExcludedPeer(
            company=items[0].basis.company if items else "unknown",
            reason="scope_mismatch",
            detail=f"No {scope} observation available",
        )
    company = scoped[0].basis.company
    cur_ok = [x for x in scoped if x.basis.currency == currency]
    if not cur_ok:
        return None, ExcludedPeer(
            company=company,
            reason="currency_mismatch",
            detail=f"Expected {currency}, found {sorted({x.basis.currency for x in scoped})}",
            currency=scoped[0].basis.currency,
        )
    std_matches = []
    unconfirmed_used = False
    for x in cur_ok:
        ok, unc = _standard_compatible(
            x.basis.standard, reference_standard, allow_unconfirmed_standard
        )
        if ok:
            std_matches.append((x, unc))
    if not std_matches:
        return None, ExcludedPeer(
            company=company,
            reason="standard_mismatch",
            detail=f"Expected standard {reference_standard!r}, found {sorted({str(x.basis.standard) for x in cur_ok})}",
            standard=cur_ok[0].basis.standard,
            currency=currency,
        )
    # Match period_end within max_period_gap_days, preferring exact date then explicit standard
    period_matches = []
    for x, unc in std_matches:
        p_end = getattr(x, end_attr)
        gap = abs((p_end - period_end).days)
        if gap <= max_period_gap_days:
            period_matches.append((gap, unc, x))
    if not period_matches:
        return None, ExcludedPeer(
            company=company,
            reason="period_mismatch",
            detail=f"No observation within {max_period_gap_days}d of {period_end}",
            standard=std_matches[0][0].basis.standard,
            currency=currency,
        )
    period_matches.sort(key=lambda t: (t[0], t[1]))
    gap, unconfirmed_used, chosen = period_matches[0]
    if chosen.status != "COMPUTED" or chosen.value is None:
        return None, ExcludedPeer(
            company=company,
            reason=chosen.status.lower(),
            detail=f"Metric status is {chosen.status}",
            source_status=chosen.status,
            standard=chosen.basis.standard,
            currency=chosen.basis.currency,
            period_end=getattr(chosen, end_attr),
        )
    return (chosen, gap, unconfirmed_used), None


def _position_label(
    direction: str,
    target_val: Decimal | None,
    q1: Decimal | None,
    q3: Decimal | None,
    rank: int | None,
    eligible_count: int,
) -> str:
    if target_val is None:
        return "target_excluded"
    if direction == "contextual":
        return "contextual"
    if eligible_count < 3 or q1 is None or q3 is None:
        return "insufficient_peers"
    if direction == "higher_is_better":
        if target_val >= q3 or rank == 1:
            return "relative_strength"
        if target_val <= q1:
            return "relative_weakness"
        return "near_peer_median"
    # lower_is_better
    if target_val <= q1 or rank == 1:
        return "relative_strength"
    if target_val >= q3:
        return "relative_weakness"
    return "near_peer_median"


def compare_peers(
    *,
    companies: tuple[str, ...],
    scope: str = "consolidated",
    currency: str = "INR",
    reference_standard: str | None = "IND AS",
    period_end,
    ratios=(),
    wc_results=(),
    trends: TrendReport | None = None,
    target_company: str | None = None,
    max_period_gap_days: int = 0,
    allow_unconfirmed_standard: bool = False,
) -> PeerComparisonReport:
    """Compare a specified peer group on strict basis/period/standard compatibility."""
    if not companies:
        raise ValueError("Peer group must contain at least one company")
    if max_period_gap_days < 0:
        raise ValueError("max_period_gap_days must be non-negative")
    if target_company is not None and target_company not in companies:
        raise ValueError("target_company must be included in companies")

    unique_companies = tuple(dict.fromkeys(companies))
    trends = trends or TrendReport()

    ratio_by_co_code: dict[tuple[str, str], list] = {}
    for r in ratios:
        ratio_by_co_code.setdefault((r.basis.company, r.metric_code), []).append(r)

    wc_by_co_code: dict[tuple[str, str], list] = {}
    for w in wc_results:
        wc_by_co_code.setdefault((w.basis.company, w.metric_code), []).append(w)

    cagr5_by_co_code: dict[tuple[str, str], list] = {}
    for c in trends.cagrs:
        if c.is_five_year_window:
            cagr5_by_co_code.setdefault((c.basis.company, c.metric_code), []).append(c)

    comparisons: list[PeerMetricComparison] = []
    summaries_map: dict[str, dict[str, list[str]]] = {
        co: {"strengths": [], "weaknesses": [], "contextual": [], "excluded": []}
        for co in unique_companies
    }

    for metric_code, domain, source, direction, is_proxy, unit in PEER_SPECS:
        if source == "ratio":
            bucket, end_attr, id_attr = ratio_by_co_code, "end", "ratio_id"
        elif source == "wc":
            bucket, end_attr, id_attr = wc_by_co_code, "end", "metric_id"
        else:
            bucket, end_attr, id_attr = cagr5_by_co_code, "end_end", None

        included: list[PeerObservation] = []
        excluded: list[ExcludedPeer] = []
        any_unconfirmed = False
        assumptions: list[str] = []
        reasons: list[str] = []

        for co in unique_companies:
            items = bucket.get((co, metric_code), [])
            if not items:
                excluded.append(
                    ExcludedPeer(
                        company=co,
                        reason="missing_metric",
                        detail=f"No {metric_code} record available for {co}",
                    )
                )
                continue
            picked, excl = _select_candidate(
                items=items,
                period_end=period_end,
                scope=scope,
                currency=currency,
                reference_standard=reference_standard,
                max_period_gap_days=max_period_gap_days,
                allow_unconfirmed_standard=allow_unconfirmed_standard,
                end_attr=end_attr,
            )
            if excl is not None:
                excluded.append(excl)
                continue
            chosen, gap, unc = picked
            if unc:
                any_unconfirmed = True
            included.append(
                PeerObservation(
                    company=co,
                    scope=chosen.basis.scope,
                    standard=chosen.basis.standard,
                    currency=chosen.basis.currency,
                    period_end=getattr(chosen, end_attr),
                    value=chosen.value,
                    status=chosen.status,
                    data_quality=chosen.data_quality,
                    source_id=getattr(chosen, id_attr) if id_attr else None,
                    observation_ids=chosen.input_observation_ids,
                    period_gap_days=gap,
                )
            )

        if any_unconfirmed:
            assumptions.append("unconfirmed_accounting_standard_included")
        if is_proxy:
            assumptions.append("proxy_metric_comparison")
        if direction == "contextual":
            assumptions.append("contextual_rank_not_strength_weakness")

        n = len(included)
        vals = sorted(o.value for o in included)
        min_v = q1_v = med_v = q3_v = max_v = iqr_v = None
        if n >= 1:
            min_v = vals[0]
            max_v = vals[-1]
            med_v = _quantile(vals, Decimal("0.5"))
        if n >= 3:
            q1_v = _quantile(vals, Decimal("0.25"))
            q3_v = _quantile(vals, Decimal("0.75"))
            with localcontext() as ctx:
                ctx.prec = 50
                iqr_v = q3_v - q1_v
        elif n == 2:
            reasons.append("insufficient_peer_count_for_quartiles")
        elif n == 1:
            reasons.append("single_peer_only")
        else:
            reasons.append("no_eligible_peers")

        # Overall comparison quality
        if n == 0:
            comp_quality = "unavailable"
        elif (
            not any_unconfirmed
            and reference_standard is not None
            and all(o.data_quality == "validated" for o in included)
        ):
            comp_quality = "validated"
        else:
            comp_quality = "provisional"

        # Target-specific stats (defaults to first company when target_company is None)
        focus = target_company
        target_obs = next((o for o in included if o.company == focus), None) if focus else None
        t_val = target_obs.value if target_obs else None
        t_rank = (
            _competition_rank(vals, t_val, direction)
            if t_val is not None and n >= 2
            else (1 if t_val is not None else None)
        )
        t_pct = _midrank_percentile(vals, t_val) if t_val is not None and n >= 3 else None
        delta_med = None
        bps_med = None
        if t_val is not None and med_v is not None:
            with localcontext() as ctx:
                ctx.prec = 50
                delta_med = t_val - med_v
                if unit == "percent":
                    bps_med = delta_med * Decimal(10000)

        pos = _position_label(direction, t_val, q1_v, q3_v, t_rank, n)
        metric_label = f"{metric_code}_cagr_5y" if source == "cagr5" else metric_code

        if focus is None:
            expl = f"{n}/{len(unique_companies)} eligible peers compared (median={med_v})."
        elif target_obs is None:
            expl = f"{focus} excluded from {metric_label} comparison; {n}/{len(unique_companies)} peers eligible."
        else:
            expl = (
                f"{focus}: {t_val:.4f} (rank {t_rank}/{n}, median {med_v:.4f}, "
                f"position={pos}); {len(excluded)} peer(s) excluded."
            )

        # Populate per-company summaries for every requested company
        for co in unique_companies:
            co_obs = next((o for o in included if o.company == co), None)
            if co_obs is None:
                summaries_map[co]["excluded"].append(metric_label)
                continue
            co_rank = _competition_rank(vals, co_obs.value, direction) if n >= 2 else 1
            co_pos = _position_label(direction, co_obs.value, q1_v, q3_v, co_rank, n)
            if co_pos == "relative_strength":
                summaries_map[co]["strengths"].append(metric_label)
            elif co_pos == "relative_weakness":
                summaries_map[co]["weaknesses"].append(metric_label)
            elif co_pos == "contextual":
                summaries_map[co]["contextual"].append(metric_label)

        identity = "|".join(
            [
                metric_label,
                scope,
                str(reference_standard),
                currency,
                str(period_end),
                str(max_period_gap_days),
                str(allow_unconfirmed_standard),
                ",".join(f"{o.company}:{o.value}" for o in included),
                ",".join(e.company for e in excluded),
                str(target_company),
            ]
        )
        comparisons.append(
            PeerMetricComparison(
                comparison_id=hashlib.sha256(identity.encode()).hexdigest(),
                metric_code=metric_label,
                domain=domain,
                direction=direction,
                is_proxy=is_proxy,
                unit=unit,
                scope=scope,
                reference_standard=reference_standard,
                currency=currency,
                period_end=period_end,
                max_period_gap_days=max_period_gap_days,
                unconfirmed_standard_included=any_unconfirmed,
                methodology=STATISTICAL_METHODOLOGY,
                peers_requested=len(unique_companies),
                eligible_count=n,
                excluded_count=len(excluded),
                included_peers=tuple(included),
                excluded_peers=tuple(excluded),
                min_value=min_v,
                q1_value=q1_v,
                median_value=med_v,
                q3_value=q3_v,
                max_value=max_v,
                iqr_value=iqr_v,
                target_company=focus,
                target_value=t_val,
                target_rank=t_rank,
                target_percentile=t_pct,
                delta_vs_median=delta_med,
                bps_vs_median=bps_med,
                position=pos,
                explanation=expl,
                comparison_quality=comp_quality,
                assumptions=tuple(dict.fromkeys(assumptions)),
                reasons=tuple(dict.fromkeys(reasons)),
            )
        )

    summaries = tuple(
        CompanyPeerSummary(
            company=co,
            scope=scope,
            period_end=period_end,
            strengths=tuple(summaries_map[co]["strengths"]),
            weaknesses=tuple(summaries_map[co]["weaknesses"]),
            contextual_metrics=tuple(summaries_map[co]["contextual"]),
            unavailable_or_excluded=tuple(summaries_map[co]["excluded"]),
        )
        for co in unique_companies
    )

    return PeerComparisonReport(
        statistical_methodology=STATISTICAL_METHODOLOGY,
        comparisons=tuple(comparisons),
        company_summaries=summaries,
    )
