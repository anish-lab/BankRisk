"""Deterministic, read-only Stage 3E multi-period trends and growth analysis."""

from collections import defaultdict
from decimal import Decimal, localcontext
from itertools import pairwise

from backend.app.analysis.validation import selected_evidence
from backend.app.schemas.trends import (
    CAGRResult,
    ConsistencyIssue,
    ProfitVsCashResult,
    TrendPoint,
    TrendReport,
    TrendSeriesSummary,
    YoYChange,
)

# Metric definitions: (metric_code, category, source, is_margin_or_ratio, higher_is_worse)
BASE_SERIES_SPECS = (
    ("revenue_operations", "revenue_profit", "prepared", False, False),
    ("profit_before_tax", "revenue_profit", "prepared", False, False),
    ("profit_after_tax", "revenue_profit", "prepared", False, False),
    ("total_assets", "balance_sheet", "prepared", False, False),
    ("total_equity", "balance_sheet", "prepared", False, False),
    ("total_liabilities_effective", "balance_sheet", "derived_liab", False, True),
    ("gross_debt_excl_leases", "debt", "derived_debt", False, True),
    ("cash_flow_operations", "cash_flow", "prepared", False, False),
    ("cash_flow_investing", "cash_flow", "prepared", False, False),
    ("cash_flow_financing", "cash_flow", "prepared", False, False),
)

RATIO_SERIES_SPECS = (
    ("net_profit_margin", "margin", "ratio", True, False),
    ("pbt_margin", "margin", "ratio", True, False),
    ("ebit_proxy_margin", "margin", "ratio", True, False),
    ("ebitda_proxy_margin", "margin", "ratio", True, False),
    ("employee_cost_ratio", "margin", "ratio", True, True),
    ("current_ratio", "ratio", "ratio", False, False),
    ("roe_total_equity", "ratio", "ratio", True, False),
)

WC_SERIES_SPECS = (
    ("free_cash_flow", "cash_flow", "wc", False, False),
    ("dso", "ratio", "wc", False, True),
)

ALL_SPECS = BASE_SERIES_SPECS + RATIO_SERIES_SPECS + WC_SERIES_SPECS

MARGIN_COMPRESSION_BPS = Decimal(-100)  # > 1.00 pp drop
STABLE_TOLERANCE_RATIO = Decimal("0.01")  # within +/-1%
PROFIT_CASH_GAP_THRESHOLD = Decimal("0.10")  # > 10 pp divergence


def _precision_for(*values: Decimal) -> int:
    vals = [v for v in values if v is not None]
    if not vals:
        return 40
    return max(50, max(v.adjusted() for v in vals) - min(v.as_tuple().exponent for v in vals) + 20)


def _d_sub(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(a, b)
        return a - b


def _d_add(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(a, b)
        return a + b


def _d_div(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(a, b)
        return a / b


def _d_mul(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(a, b)
        return a * b


def _d_cagr(start_val: Decimal, end_val: Decimal, years: Decimal) -> Decimal:
    """Exact Decimal CAGR using ln/exp — zero floating-point arithmetic."""
    with localcontext() as ctx:
        ctx.prec = 50
        ratio = end_val / start_val
        return (ratio.ln() / years).exp() - Decimal(1)


def _period_days(start, end) -> int | None:
    if start is None:
        return None
    return (end - start).days + 1


def _is_consecutive_annual(prior_end, current_end) -> bool:
    if current_end <= prior_end:
        return False
    delta = (current_end - prior_end).days
    return 360 <= delta <= 370


def _years_between(start_end, end_end) -> tuple[Decimal, bool, list[str]]:
    if start_end.month == end_end.month and start_end.day == end_end.day:
        y = end_end.year - start_end.year
        return Decimal(y), (y == 5), []
    days = Decimal((end_end - start_end).days)
    years = _d_div(days, Decimal("365.2425"))
    return years, False, ["non_anniversary_cagr_day_count_used"]


def _combine_dq(dq_a: str, dq_b: str) -> str:
    if "unavailable" in (dq_a, dq_b):
        return "unavailable"
    if dq_a == "validated" and dq_b == "validated":
        return "validated"
    return "provisional"


def _field_point(field, origin="reported") -> TrendPoint:
    ev = selected_evidence(field)
    if ev is not None:
        dq = "validated" if ev.source_check == "matched" else "provisional"
        return TrendPoint(
            start=field.key.start,
            end=field.key.end,
            period_days=_period_days(field.key.start, field.key.end),
            value=field.value,
            status="COMPUTED",
            data_quality=dq,
            origin=origin,
            observation_ids=(ev.observation_id,),
            document_sha256s=(ev.document_sha256,),
        )
    return TrendPoint(
        start=field.key.start,
        end=field.key.end,
        period_days=_period_days(field.key.start, field.key.end),
        value=None,
        status="REVIEW_REQUIRED" if field.status == "review_required" else "INSUFFICIENT_DATA",
        data_quality="unavailable",
        origin=origin,
    )


def _derive_liabilities_points(by_code_end, basis):
    """Use reported total_liabilities, or sum current + non-current ONLY when insufficient_data."""
    ends = sorted(
        {
            end
            for (b, c, end) in by_code_end
            if b == basis
            and c in ("total_liabilities", "total_current_liabilities", "total_non_current_liabilities")
        }
    )
    points = []
    for end in ends:
        tl = by_code_end.get((basis, "total_liabilities", end))
        if tl is not None and tl.status != "insufficient_data":
            points.append(_field_point(tl, origin="reported"))
            continue
        cl = by_code_end.get((basis, "total_current_liabilities", end))
        ncl = by_code_end.get((basis, "total_non_current_liabilities", end))
        if cl is not None and ncl is not None:
            p_cl = _field_point(cl, origin="calculated")
            p_ncl = _field_point(ncl, origin="calculated")
            if p_cl.status == "COMPUTED" and p_ncl.status == "COMPUTED":
                points.append(
                    TrendPoint(
                        end=end,
                        value=_d_add(p_cl.value, p_ncl.value),
                        status="COMPUTED",
                        data_quality=_combine_dq(p_cl.data_quality, p_ncl.data_quality),
                        origin="calculated",
                        observation_ids=tuple(
                            dict.fromkeys((*p_cl.observation_ids, *p_ncl.observation_ids))
                        ),
                        document_sha256s=tuple(
                            dict.fromkeys((*p_cl.document_sha256s, *p_ncl.document_sha256s))
                        ),
                    )
                )
            elif "REVIEW_REQUIRED" in (p_cl.status, p_ncl.status):
                points.append(
                    TrendPoint(
                        end=end,
                        status="REVIEW_REQUIRED",
                        data_quality="unavailable",
                        origin="calculated",
                    )
                )
            else:
                points.append(
                    TrendPoint(
                        end=end,
                        status="INSUFFICIENT_DATA",
                        data_quality="unavailable",
                        origin="calculated",
                    )
                )
        else:
            points.append(
                TrendPoint(
                    end=end,
                    status="INSUFFICIENT_DATA",
                    data_quality="unavailable",
                    origin="calculated",
                )
            )
    return points


def _derive_gross_debt_points(by_code_end, basis):
    """Sum current_borrowings + non_current_borrowings; guard current_debt_maturities overlap."""
    ends = sorted(
        {
            end
            for (b, c, end) in by_code_end
            if b == basis and c in ("current_borrowings", "non_current_borrowings", "current_debt_maturities")
        }
    )
    points = []
    for end in ends:
        cb = by_code_end.get((basis, "current_borrowings", end))
        ncb = by_code_end.get((basis, "non_current_borrowings", end))
        mat = by_code_end.get((basis, "current_debt_maturities", end))
        if mat is not None and mat.status != "insufficient_data":
            # Avoid silently double-counting or dropping current maturities without confirmation.
            points.append(
                TrendPoint(
                    end=end,
                    status="REVIEW_REQUIRED",
                    data_quality="unavailable",
                    origin="calculated",
                )
            )
            continue
        if cb is not None and ncb is not None:
            p_cb = _field_point(cb, origin="calculated")
            p_ncb = _field_point(ncb, origin="calculated")
            if p_cb.status == "COMPUTED" and p_ncb.status == "COMPUTED":
                points.append(
                    TrendPoint(
                        end=end,
                        value=_d_add(p_cb.value, p_ncb.value),
                        status="COMPUTED",
                        data_quality=_combine_dq(p_cb.data_quality, p_ncb.data_quality),
                        origin="calculated",
                        observation_ids=tuple(
                            dict.fromkeys((*p_cb.observation_ids, *p_ncb.observation_ids))
                        ),
                        document_sha256s=tuple(
                            dict.fromkeys((*p_cb.document_sha256s, *p_ncb.document_sha256s))
                        ),
                    )
                )
            elif "REVIEW_REQUIRED" in (p_cb.status, p_ncb.status):
                points.append(
                    TrendPoint(
                        end=end,
                        status="REVIEW_REQUIRED",
                        data_quality="unavailable",
                        origin="calculated",
                    )
                )
            else:
                points.append(
                    TrendPoint(
                        end=end,
                        status="INSUFFICIENT_DATA",
                        data_quality="unavailable",
                        origin="calculated",
                    )
                )
        else:
            points.append(
                TrendPoint(
                    end=end,
                    status="INSUFFICIENT_DATA",
                    data_quality="unavailable",
                    origin="calculated",
                )
            )
    return points


def _detect_basis_issues(fields) -> list[ConsistencyIssue]:
    issues = []
    by_company = defaultdict(lambda: {"standards": set(), "scopes": set(), "currencies": set(), "ends": set()})
    for key, field in fields.items():
        entry = by_company[key.basis.company]
        entry["standards"].add(key.basis.standard)
        entry["scopes"].add(key.basis.scope)
        entry["currencies"].add(key.basis.currency)
        entry["ends"].add(key.end)
        if field.status == "review_required" and any(
            "conflict" in r for r in field.reasons
        ):
            issues.append(
                ConsistencyIssue(
                    company=key.basis.company,
                    basis=key.basis,
                    issue_type="restatement_conflict",
                    detail=f"Conflicting candidates for {key.code}@{key.end} ({key.basis.scope}, {key.basis.standard})",
                    affected_ends=(key.end,),
                )
            )
    for company, info in sorted(by_company.items()):
        if len(info["standards"]) > 1:
            issues.append(
                ConsistencyIssue(
                    company=company,
                    issue_type="multiple_standards",
                    detail=f"Multiple accounting standards present: {sorted(str(s) for s in info['standards'])}; kept strictly separated",
                    affected_ends=tuple(sorted(info["ends"])),
                )
            )
        if len(info["scopes"]) > 1:
            issues.append(
                ConsistencyIssue(
                    company=company,
                    issue_type="multiple_scopes",
                    detail=f"Multiple consolidation scopes present: {sorted(info['scopes'])}; kept strictly separated",
                    affected_ends=tuple(sorted(info["ends"])),
                )
            )
        if len(info["currencies"]) > 1:
            issues.append(
                ConsistencyIssue(
                    company=company,
                    issue_type="multiple_currencies",
                    detail=f"Multiple currencies present: {sorted(info['currencies'])}; kept strictly separated",
                    affected_ends=tuple(sorted(info["ends"])),
                )
            )
    return issues


def _compute_yoy(
    metric_code: str,
    category: str,
    basis,
    p_prev: TrendPoint,
    p_curr: TrendPoint,
    is_margin_or_ratio: bool,
    higher_is_worse: bool,
) -> tuple[YoYChange, list[ConsistencyIssue]]:
    reasons: list[str] = []
    cons_flags: list[str] = []
    det_flags: list[str] = []
    issues: list[ConsistencyIssue] = []

    if basis.standard is None:
        reasons.append("accounting_standard_unconfirmed")

    if not _is_consecutive_annual(p_prev.end, p_curr.end):
        cons_flags.append("non_consecutive_period")
        issues.append(
            ConsistencyIssue(
                company=basis.company,
                basis=basis,
                issue_type="non_consecutive_period",
                detail=f"{metric_code}: gap between {p_prev.end} and {p_curr.end}",
                affected_ends=(p_prev.end, p_curr.end),
            )
        )

    if (
        p_prev.period_days is not None
        and p_curr.period_days is not None
        and abs(p_curr.period_days - p_prev.period_days) > 1
    ):
        cons_flags.append("period_length_mismatch")
        issues.append(
            ConsistencyIssue(
                company=basis.company,
                basis=basis,
                issue_type="period_length_mismatch",
                detail=f"{metric_code}: {p_prev.period_days}d vs {p_curr.period_days}d",
                affected_ends=(p_prev.end, p_curr.end),
            )
        )

    obs_ids = tuple(dict.fromkeys((*p_prev.observation_ids, *p_curr.observation_ids)))
    origin = "calculated" if "calculated" in (p_prev.origin, p_curr.origin) else "reported"

    if "REVIEW_REQUIRED" in (p_prev.status, p_curr.status) or "period_length_mismatch" in cons_flags:
        if "REVIEW_REQUIRED" in (p_prev.status, p_curr.status):
            reasons.append("upstream_input_review_required")
        if "period_length_mismatch" in cons_flags:
            reasons.append("non_comparable_period_length")
        return (
            YoYChange(
                metric_code=metric_code,
                category=category,
                origin=origin,
                basis=basis,
                prior_start=p_prev.start,
                prior_end=p_prev.end,
                prior_days=p_prev.period_days,
                current_start=p_curr.start,
                current_end=p_curr.end,
                current_days=p_curr.period_days,
                status="REVIEW_REQUIRED",
                data_quality="unavailable",
                consistency_flags=tuple(cons_flags),
                input_observation_ids=obs_ids,
                reasons=tuple(dict.fromkeys(reasons)),
            ),
            issues,
        )

    if p_prev.status != "COMPUTED" or p_curr.status != "COMPUTED":
        if p_prev.status != "COMPUTED":
            reasons.append(f"prior_unavailable:{p_prev.end}:{p_prev.status}")
        if p_curr.status != "COMPUTED":
            reasons.append(f"current_unavailable:{p_curr.end}:{p_curr.status}")
        return (
            YoYChange(
                metric_code=metric_code,
                category=category,
                origin=origin,
                basis=basis,
                prior_start=p_prev.start,
                prior_end=p_prev.end,
                prior_days=p_prev.period_days,
                current_start=p_curr.start,
                current_end=p_curr.end,
                current_days=p_curr.period_days,
                status="INSUFFICIENT_DATA",
                data_quality="unavailable",
                consistency_flags=tuple(cons_flags),
                input_observation_ids=obs_ids,
                reasons=tuple(dict.fromkeys(reasons)),
            ),
            issues,
        )

    if "non_consecutive_period" in cons_flags:
        return (
            YoYChange(
                metric_code=metric_code,
                category=category,
                origin=origin,
                basis=basis,
                prior_start=p_prev.start,
                prior_end=p_prev.end,
                prior_days=p_prev.period_days,
                current_start=p_curr.start,
                current_end=p_curr.end,
                current_days=p_curr.period_days,
                prior_value=p_prev.value,
                current_value=p_curr.value,
                status="REVIEW_REQUIRED",
                data_quality="unavailable",
                consistency_flags=tuple(cons_flags),
                input_observation_ids=obs_ids,
                reasons=("non_consecutive_period_cannot_compute_yoy", *reasons),
            ),
            issues,
        )

    prev_v = p_prev.value
    curr_v = p_curr.value
    abs_chg = _d_sub(curr_v, prev_v)
    pct_chg = None
    pct_status = "NOT_APPLICABLE"
    loss_outcome = "not_applicable"
    bps_chg = None

    if is_margin_or_ratio:
        bps_chg = _d_mul(abs_chg, Decimal(10000))
        if bps_chg < MARGIN_COMPRESSION_BPS and not higher_is_worse:
            det_flags.append("margin_compression")
        elif bps_chg > -MARGIN_COMPRESSION_BPS and higher_is_worse:
            det_flags.append("cost_ratio_deterioration")
        reasons.append("margin_change_reported_in_bps")
    elif prev_v > 0 and curr_v >= 0:
        pct_chg = _d_div(abs_chg, prev_v)
        pct_status = "COMPUTED"
    elif prev_v == 0:
        reasons.append("zero_starting_value")
        if curr_v < 0:
            loss_outcome = "turned_loss"
            det_flags.append("turned_loss")
    elif prev_v < 0 and curr_v < 0:
        reasons.append("negative_starting_value")
        if metric_code not in ("cash_flow_investing", "cash_flow_financing"):
            if curr_v > prev_v:
                loss_outcome = "loss_narrowed"
            elif curr_v < prev_v:
                loss_outcome = "loss_expanded"
                det_flags.append("loss_expansion")
            else:
                loss_outcome = "loss_unchanged"
    elif prev_v < 0 and curr_v >= 0:
        reasons.append("sign_flip_negative_to_nonnegative")
        if metric_code not in ("cash_flow_investing", "cash_flow_financing"):
            loss_outcome = "turned_profitable"
    else:
        # prev_v > 0 and curr_v < 0
        reasons.append("sign_flip_positive_to_negative")
        if metric_code not in ("cash_flow_investing", "cash_flow_financing"):
            loss_outcome = "turned_loss"
            det_flags.append("turned_loss")

    if not is_margin_or_ratio:
        if metric_code == "revenue_operations" and abs_chg < 0:
            det_flags.append("revenue_contraction")
        elif metric_code in ("profit_after_tax", "profit_before_tax") and abs_chg < 0:
            det_flags.append("profit_contraction")
        elif metric_code == "cash_flow_operations":
            if prev_v >= 0 and curr_v < 0:
                det_flags.append("cfo_turned_negative")
            elif abs_chg < 0:
                det_flags.append("cfo_contraction")
        elif metric_code == "free_cash_flow" and abs_chg < 0:
            det_flags.append("fcf_contraction")
        elif metric_code == "dso" and abs_chg > 0:
            det_flags.append("dso_stretch")
    elif metric_code == "current_ratio" and abs_chg < 0:
        det_flags.append("liquidity_ratio_decline")

    dq = _combine_dq(p_prev.data_quality, p_curr.data_quality)
    return (
        YoYChange(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            prior_start=p_prev.start,
            prior_end=p_prev.end,
            prior_days=p_prev.period_days,
            current_start=p_curr.start,
            current_end=p_curr.end,
            current_days=p_curr.period_days,
            prior_value=prev_v,
            current_value=curr_v,
            absolute_change=abs_chg,
            percent_change=pct_chg,
            bps_change=bps_chg,
            loss_outcome=loss_outcome,
            status="COMPUTED",
            percent_status=pct_status,
            data_quality=dq,
            deterioration_flags=tuple(dict.fromkeys(det_flags)),
            consistency_flags=tuple(cons_flags),
            input_observation_ids=obs_ids,
            reasons=tuple(dict.fromkeys(reasons)),
        ),
        issues,
    )


def _compute_cagr(
    metric_code: str,
    category: str,
    basis,
    p_start: TrendPoint,
    p_end: TrendPoint,
    has_missing_mid: bool,
) -> CAGRResult:
    origin = "calculated" if "calculated" in (p_start.origin, p_end.origin) else "reported"
    obs_ids = tuple(dict.fromkeys((*p_start.observation_ids, *p_end.observation_ids)))
    reasons: list[str] = []
    if basis.standard is None:
        reasons.append("accounting_standard_unconfirmed")
    if has_missing_mid:
        reasons.append("missing_intermediate_year")

    if p_end.end <= p_start.end:
        return CAGRResult(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            start_end=p_start.end,
            end_end=p_end.end,
            years=Decimal(0),
            intervals=0,
            is_five_year_window=False,
            status="NOT_APPLICABLE",
            data_quality="unavailable",
            input_observation_ids=obs_ids,
            reasons=("invalid_period_order", *reasons),
        )

    years, is_five, y_reasons = _years_between(p_start.end, p_end.end)
    reasons.extend(y_reasons)
    intervals = p_end.end.year - p_start.end.year

    if p_start.status != "COMPUTED" or p_end.status != "COMPUTED":
        return CAGRResult(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            start_end=p_start.end,
            end_end=p_end.end,
            years=years,
            intervals=intervals,
            is_five_year_window=is_five,
            status="INSUFFICIENT_DATA",
            data_quality="unavailable",
            input_observation_ids=obs_ids,
            reasons=tuple(dict.fromkeys(reasons)),
        )

    if years < 1:
        return CAGRResult(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            start_end=p_start.end,
            end_end=p_end.end,
            years=years,
            intervals=intervals,
            is_five_year_window=False,
            start_value=p_start.value,
            end_value=p_end.value,
            status="NOT_APPLICABLE",
            data_quality="unavailable",
            input_observation_ids=obs_ids,
            reasons=("horizon_less_than_one_year", *reasons),
        )

    if p_start.value <= 0:
        return CAGRResult(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            start_end=p_start.end,
            end_end=p_end.end,
            years=years,
            intervals=intervals,
            is_five_year_window=is_five,
            start_value=p_start.value,
            end_value=p_end.value,
            status="NOT_APPLICABLE",
            data_quality="unavailable",
            input_observation_ids=obs_ids,
            reasons=("non_positive_start_value", *reasons),
        )

    if p_end.value <= 0:
        return CAGRResult(
            metric_code=metric_code,
            category=category,
            origin=origin,
            basis=basis,
            start_end=p_start.end,
            end_end=p_end.end,
            years=years,
            intervals=intervals,
            is_five_year_window=is_five,
            start_value=p_start.value,
            end_value=p_end.value,
            status="NOT_APPLICABLE",
            data_quality="unavailable",
            input_observation_ids=obs_ids,
            reasons=("non_positive_end_value", *reasons),
        )

    val = _d_cagr(p_start.value, p_end.value, years)
    return CAGRResult(
        metric_code=metric_code,
        category=category,
        origin=origin,
        basis=basis,
        start_end=p_start.end,
        end_end=p_end.end,
        years=years,
        intervals=intervals,
        is_five_year_window=is_five,
        start_value=p_start.value,
        end_value=p_end.value,
        value=val,
        status="COMPUTED",
        data_quality=_combine_dq(p_start.data_quality, p_end.data_quality),
        input_observation_ids=obs_ids,
        reasons=tuple(dict.fromkeys(reasons)),
    )


def _classify_direction(yoy_list: list[YoYChange]) -> tuple[str, int, tuple[str, ...]]:
    computed = [y for y in yoy_list if y.status == "COMPUTED"]
    if not computed:
        return "insufficient_history", 0, ()

    # Count trailing consecutive deterioration years
    trailing = 0
    all_flags = []
    for y in computed:
        all_flags.extend(y.deterioration_flags)
    for y in reversed(computed):
        if y.deterioration_flags:
            trailing += 1
        else:
            break

    loss_outs = [y.loss_outcome for y in computed]
    if all(lo == "loss_narrowed" for lo in loss_outs):
        return "loss_narrowing", trailing, tuple(dict.fromkeys(all_flags))
    if all(lo == "loss_expanded" for lo in loss_outs):
        return "loss_expanding", trailing, tuple(dict.fromkeys(all_flags))

    changes = [y.absolute_change for y in computed]
    positives = sum(1 for c in changes if c > 0)
    negatives = sum(1 for c in changes if c < 0)

    # Check if all percent changes (where present) are within stable tolerance
    pcts = [y.percent_change for y in computed if y.percent_change is not None]
    if pcts and all(abs(p) <= STABLE_TOLERANCE_RATIO for p in pcts) and len(pcts) == len(computed):
        direction = "stable"
    elif positives > 0 and negatives == 0:
        direction = "expanding"
    elif negatives > 0 and positives == 0:
        direction = "contracting"
    elif positives == 0 and negatives == 0:
        direction = "stable"
    else:
        direction = "volatile"
    return direction, trailing, tuple(dict.fromkeys(all_flags))


def analyze_trends(fields, ratios=(), wc_results=()) -> TrendReport:
    """Compute Stage 3E multi-period trends, YoY changes, CAGRs and consistency checks."""
    by_code_end = {}
    bases = set()
    for key, field in fields.items():
        by_code_end[(key.basis, key.code, key.end)] = field
        bases.add(key.basis)

    ratio_index = {}
    for r in ratios:
        ratio_index[(r.basis, r.metric_code, r.end)] = r
        bases.add(r.basis)

    wc_index = {}
    for w in wc_results:
        wc_index[(w.basis, w.metric_code, w.end)] = w
        bases.add(w.basis)

    consistency_issues = _detect_basis_issues(fields)
    series_list: list[TrendSeriesSummary] = []
    yoy_all: list[YoYChange] = []
    cagr_all: list[CAGRResult] = []
    yoy_by_basis_code = {}

    for basis in sorted(bases, key=lambda b: b.model_dump_json()):
        for code, category, source, is_margin, higher_is_worse in ALL_SPECS:
            if source == "prepared":
                ends = sorted(end for (b, c, end) in by_code_end if b == basis and c == code)
                points = [_field_point(by_code_end[(basis, code, e)], origin="reported") for e in ends]
                origin = "reported"
            elif source == "derived_liab":
                points = _derive_liabilities_points(by_code_end, basis)
                origin = "calculated"
            elif source == "derived_debt":
                points = _derive_gross_debt_points(by_code_end, basis)
                origin = "calculated"
            elif source == "ratio":
                ends = sorted(end for (b, c, end) in ratio_index if b == basis and c == code)
                points = [
                    TrendPoint(
                        start=ratio_index[(basis, code, e)].start,
                        end=e,
                        period_days=_period_days(ratio_index[(basis, code, e)].start, e),
                        value=ratio_index[(basis, code, e)].value,
                        status=ratio_index[(basis, code, e)].status,
                        data_quality=ratio_index[(basis, code, e)].data_quality,
                        origin="calculated",
                        observation_ids=ratio_index[(basis, code, e)].input_observation_ids,
                        source_metric_id=ratio_index[(basis, code, e)].ratio_id,
                    )
                    for e in ends
                ]
                origin = "calculated"
            else:
                ends = sorted(end for (b, c, end) in wc_index if b == basis and c == code)
                points = [
                    TrendPoint(
                        start=wc_index[(basis, code, e)].start,
                        end=e,
                        period_days=wc_index[(basis, code, e)].period_days,
                        value=wc_index[(basis, code, e)].value,
                        status=wc_index[(basis, code, e)].status,
                        data_quality=wc_index[(basis, code, e)].data_quality,
                        origin="calculated",
                        observation_ids=wc_index[(basis, code, e)].input_observation_ids,
                        source_metric_id=wc_index[(basis, code, e)].metric_id,
                    )
                    for e in ends
                ]
                origin = "calculated"

            if not points:
                continue

            # Detect missing intermediate years among computed points
            avail_points = [p for p in points if p.status == "COMPUTED"]
            has_mid_gap = False
            for p1, p2 in pairwise(avail_points):
                if not _is_consecutive_annual(p1.end, p2.end):
                    has_mid_gap = True
                    consistency_issues.append(
                        ConsistencyIssue(
                            company=basis.company,
                            basis=basis,
                            issue_type="missing_intermediate_year",
                            detail=f"{code} ({basis.scope}, {basis.standard}): gap between {p1.end} and {p2.end}",
                            affected_ends=(p1.end, p2.end),
                        )
                    )

            yoy_list: list[YoYChange] = []
            for p_prev, p_curr in pairwise(points):
                yoy, y_issues = _compute_yoy(
                    code, category, basis, p_prev, p_curr, is_margin, higher_is_worse
                )
                yoy_list.append(yoy)
                consistency_issues.extend(y_issues)

            yoy_all.extend(yoy_list)
            yoy_by_basis_code[(basis, code)] = yoy_list

            # Cross-metric deterioration: liabilities or debt growing faster than assets
            if code in ("total_liabilities_effective", "gross_debt_excl_leases"):
                asset_yoys = {
                    y.current_end: y for y in yoy_by_basis_code.get((basis, "total_assets"), ())
                }
                updated = []
                for y in yoy_list:
                    ay = asset_yoys.get(y.current_end)
                    if (
                        y.percent_status == "COMPUTED"
                        and ay is not None
                        and ay.percent_status == "COMPUTED"
                        and y.percent_change > ay.percent_change
                        and y.percent_change > 0
                    ):
                        flag = (
                            "debt_growth_exceeds_asset_growth"
                            if code == "gross_debt_excl_leases"
                            else "liabilities_growth_exceeds_asset_growth"
                        )
                        y = y.model_copy(
                            update={
                                "deterioration_flags": tuple(
                                    dict.fromkeys((*y.deterioration_flags, flag))
                                )
                            }
                        )
                    updated.append(y)
                yoy_all[-len(yoy_list) :] = updated
                yoy_list = updated
                yoy_by_basis_code[(basis, code)] = updated

            # CAGRs for non-margin/non-ratio monetary series
            if not is_margin and source != "ratio" and code not in ("dso", "cash_flow_investing", "cash_flow_financing") and len(avail_points) >= 2:
                cagr_all.append(
                    _compute_cagr(
                        code, category, basis, avail_points[0], avail_points[-1], has_mid_gap
                    )
                )

            direction, trailing, det_flags = _classify_direction(yoy_list)
            series_list.append(
                TrendSeriesSummary(
                    metric_code=code,
                    category=category,
                    origin=origin,
                    basis=basis,
                    points=tuple(points),
                    period_count=len(points),
                    available_count=len(avail_points),
                    direction=direction,
                    consecutive_deterioration_years=trailing,
                    deterioration_flags=det_flags,
                )
            )

    # Profit growth vs cash generation (YoY aligned by end date)
    pvc_all: list[ProfitVsCashResult] = []
    for basis in sorted(bases, key=lambda b: b.model_dump_json()):
        pat_map = {
            (y.prior_end, y.current_end): y
            for y in yoy_by_basis_code.get((basis, "profit_after_tax"), ())
        }
        cfo_map = {
            (y.prior_end, y.current_end): y
            for y in yoy_by_basis_code.get((basis, "cash_flow_operations"), ())
        }
        for pair in sorted(set(pat_map) & set(cfo_map)):
            py = pat_map[pair]
            cy = cfo_map[pair]
            obs = tuple(dict.fromkeys((*py.input_observation_ids, *cy.input_observation_ids)))
            if py.status != "COMPUTED" or cy.status != "COMPUTED":
                pvc_all.append(
                    ProfitVsCashResult(
                        basis=basis,
                        prior_start=py.prior_start,
                        prior_end=py.prior_end,
                        current_start=py.current_start,
                        current_end=py.current_end,
                        divergence_flag="unavailable",
                        status="REVIEW_REQUIRED"
                        if "REVIEW_REQUIRED" in (py.status, cy.status)
                        else "INSUFFICIENT_DATA",
                        data_quality="unavailable",
                        input_observation_ids=obs,
                        reasons=("pat_or_cfo_yoy_unavailable",),
                    )
                )
                continue
            gap = None
            reasons = []
            if py.percent_status == "COMPUTED" and cy.percent_status == "COMPUTED":
                gap = _d_sub(cy.percent_change, py.percent_change)
                if gap > PROFIT_CASH_GAP_THRESHOLD:
                    div = "cfo_outpaced_profit"
                elif gap < -PROFIT_CASH_GAP_THRESHOLD:
                    div = "profit_outpaced_cfo"
                else:
                    div = "aligned"
            else:
                if (py.absolute_change > 0 and cy.absolute_change < 0) or (
                    py.absolute_change < 0 and cy.absolute_change > 0
                ):
                    div = "sign_divergence"
                else:
                    div = "aligned"
                reasons.append("pct_growth_gap_unavailable_nonpositive_base")
            pvc_all.append(
                ProfitVsCashResult(
                    basis=basis,
                    prior_start=py.prior_start,
                    prior_end=py.prior_end,
                    current_start=py.current_start,
                    current_end=py.current_end,
                    pat_abs_change=py.absolute_change,
                    pat_pct_change=py.percent_change,
                    cfo_abs_change=cy.absolute_change,
                    cfo_pct_change=cy.percent_change,
                    growth_gap_pct=gap,
                    divergence_flag=div,
                    status="COMPUTED",
                    data_quality=_combine_dq(py.data_quality, cy.data_quality),
                    input_observation_ids=obs,
                    reasons=tuple(reasons),
                )
            )

    return TrendReport(
        series=tuple(series_list),
        yoy_changes=tuple(yoy_all),
        cagrs=tuple(cagr_all),
        profit_vs_cash=tuple(pvc_all),
        consistency_issues=tuple(consistency_issues),
    )
