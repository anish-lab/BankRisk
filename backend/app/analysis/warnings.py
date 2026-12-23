"""Deterministic, explainable Stage 3F financial warnings and risk signals engine."""

import hashlib
from collections import defaultdict
from decimal import Decimal

from backend.app.schemas.trends import TrendReport
from backend.app.schemas.warnings import (
    ThresholdConfig,
    WarningEvidence,
    WarningReport,
    WarningSignal,
    load_thresholds,
)

CREDIT_DISCLAIMER = (
    "Screening signal for analyst review only; does not establish default probability, "
    "credit rating, or lending creditworthiness."
)


def _dq_from_evidence(evidence: list[WarningEvidence], default="unavailable") -> str:
    if not evidence:
        return default
    quals = {
        e.data_quality for e in evidence if e.status in ("COMPUTED", "PASS", "FAIL")
    }
    if not quals:
        return default
    return "validated" if quals == {"validated"} else "provisional"


def _make_signal(
    *,
    rule_id: str,
    category: str,
    signal_kind: str,
    cfg: ThresholdConfig,
    basis,
    period_end,
    root_metric: str,
    status: str,
    severity: str | None = None,
    persistence: str = "not_applicable",
    observed_value: Decimal | None = None,
    threshold_value: Decimal | None = None,
    trigger_formula: str,
    explanation: str,
    limitations: list[str] | None = None,
    evidence: list[WarningEvidence] | None = None,
    reasons: list[str] | None = None,
    data_quality_override: str | None = None,
) -> WarningSignal:
    ev_tuple = tuple(evidence or ())
    obs_ids = tuple(dict.fromkeys(oid for e in ev_tuple for oid in e.observation_ids))
    dedup_key = f"{basis.company}|{basis.scope}|{basis.standard}|{basis.currency}|{rule_id}|{period_end}|{root_metric}"
    identity = f"{dedup_key}|{status}|{severity}|{observed_value}|{','.join(obs_ids)}"
    dq = data_quality_override or (
        _dq_from_evidence(list(ev_tuple))
        if status in ("TRIGGERED", "CLEAR")
        else "unavailable"
    )
    return WarningSignal(
        warning_id=hashlib.sha256(identity.encode()).hexdigest(),
        dedup_key=dedup_key,
        rule_id=rule_id,
        category=category,
        signal_kind=signal_kind,
        threshold_version=cfg.version,
        basis=basis,
        period_end=period_end,
        status=status,
        severity=severity if status == "TRIGGERED" else None,
        persistence=persistence,
        observed_value=observed_value,
        threshold_value=threshold_value,
        trigger_formula=trigger_formula,
        explanation=explanation,
        limitations=tuple(dict.fromkeys(limitations or ())),
        data_quality=dq,
        evidence=ev_tuple,
        input_observation_ids=obs_ids,
        reasons=tuple(dict.fromkeys(reasons or ())),
        credit_disclaimer=CREDIT_DISCLAIMER,
    )


def _ev_ratio(r) -> WarningEvidence:
    return WarningEvidence(
        metric_code=r.metric_code,
        source_stage="3C",
        period_end=r.end,
        value=r.value,
        status=r.status,
        data_quality=r.data_quality,
        source_id=r.ratio_id,
        observation_ids=r.input_observation_ids,
    )


def _ev_wc(w) -> WarningEvidence:
    return WarningEvidence(
        metric_code=w.metric_code,
        source_stage="3D",
        period_end=w.end,
        value=w.value,
        status=w.status,
        data_quality=w.data_quality,
        source_id=w.metric_id,
        observation_ids=w.input_observation_ids,
    )


def _ev_yoy(y) -> WarningEvidence:
    return WarningEvidence(
        metric_code=f"{y.metric_code}_yoy",
        source_stage="3E",
        period_end=y.current_end,
        value=y.bps_change if y.bps_change is not None else y.absolute_change,
        status=y.status,
        data_quality=y.data_quality,
        observation_ids=y.input_observation_ids,
    )


def detect_warnings(
    *,
    validations=(),
    ratios=(),
    wc_results=(),
    trends: TrendReport | None = None,
    thresholds: ThresholdConfig | None = None,
    peer_medians: dict[tuple, Decimal] | None = None,
) -> WarningReport:
    """Detect explainable, deduplicated Stage 3F risk and data-quality signals."""
    cfg = thresholds or load_thresholds()
    t = cfg.thresholds
    peer_medians = peer_medians or {}
    trends = trends or TrendReport()

    ratio_idx: dict[tuple, object] = {}
    wc_idx: dict[tuple, object] = {}
    yoy_idx: dict[tuple, object] = {}
    series_idx: dict[tuple, object] = {}
    pvc_by_basis: dict[object, list] = defaultdict(list)
    bases_ends: set[tuple] = set()
    all_bases = set()

    for r in ratios:
        ratio_idx[(r.basis, r.metric_code, r.end)] = r
        bases_ends.add((r.basis, r.end))
        all_bases.add(r.basis)
    for w in wc_results:
        wc_idx[(w.basis, w.metric_code, w.end)] = w
        bases_ends.add((w.basis, w.end))
        all_bases.add(w.basis)
    for y in trends.yoy_changes:
        yoy_idx[(y.basis, y.metric_code, y.current_end)] = y
        all_bases.add(y.basis)
    for s in trends.series:
        series_idx[(s.basis, s.metric_code)] = s
        all_bases.add(s.basis)
    for p in trends.profit_vs_cash:
        pvc_by_basis[p.basis].append(p)
        all_bases.add(p.basis)
    for v in validations:
        all_bases.add(v.target.basis)
        bases_ends.add((v.target.basis, v.target.end))

    def trailing_yoy_count(basis, code, end, predicate) -> int:
        cnt = 0
        years = sorted(
            y.current_end
            for (b, c, _), y in yoy_idx.items()
            if b == basis and c == code and y.current_end <= end
        )
        for yr in reversed(years):
            item = yoy_idx[(basis, code, yr)]
            if item.status == "COMPUTED" and predicate(item):
                cnt += 1
            else:
                break
        return cnt

    def trailing_pvc_count(basis, end, predicate) -> int:
        items = sorted(
            (p for p in pvc_by_basis.get(basis, ()) if p.current_end <= end),
            key=lambda x: x.current_end,
        )
        cnt = 0
        for p in reversed(items):
            if p.status == "COMPUTED" and predicate(p):
                cnt += 1
            else:
                break
        return cnt

    candidates: list[WarningSignal] = []

    # ---- Per-(basis, period_end) financial risk rules ----
    for basis, end in sorted(bases_ends, key=lambda x: (x[0].model_dump_json(), x[1])):
        # 1. LIQ-001: Liquidity deterioration (combines current_ratio + NWC + YoY trend)
        cr = ratio_idx.get((basis, "current_ratio", end))
        nwc = wc_idx.get((basis, "net_working_capital", end))
        cr_yoy = yoy_idx.get((basis, "current_ratio", end))
        if cr is None or cr.status == "INSUFFICIENT_DATA":
            candidates.append(
                _make_signal(
                    rule_id="LIQ-001",
                    category="liquidity",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="current_ratio",
                    status="INSUFFICIENT_DATA",
                    trigger_formula="current_ratio level + YoY trend + net_working_capital",
                    explanation="Current ratio unavailable; missing data is not treated as healthy liquidity.",
                    evidence=[_ev_ratio(cr)] if cr else [],
                    reasons=["current_ratio_unavailable"],
                )
            )
        elif cr.status == "REVIEW_REQUIRED":
            candidates.append(
                _make_signal(
                    rule_id="LIQ-001",
                    category="liquidity",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="current_ratio",
                    status="REVIEW_REQUIRED",
                    trigger_formula="current_ratio level + YoY trend + net_working_capital",
                    explanation="Current ratio requires source/validation review before liquidity screening.",
                    evidence=[_ev_ratio(cr)],
                    reasons=list(cr.reasons),
                )
            )
        elif cr.status == "COMPUTED":
            ev = [_ev_ratio(cr)]
            if nwc is not None:
                ev.append(_ev_wc(nwc))
            if cr_yoy is not None:
                ev.append(_ev_yoy(cr_yoy))
            declining_yrs = trailing_yoy_count(
                basis, "current_ratio", end, lambda y: y.absolute_change < 0
            )
            neg_nwc = nwc is not None and nwc.status == "COMPUTED" and nwc.value < 0
            val = cr.value
            if val < t["liquidity"]["current_ratio_critical"] and declining_yrs >= 2:
                sev, pers = "critical", "multi_period"
                msg = f"Current ratio {val:.2f}x below {t['liquidity']['current_ratio_critical']}x with {declining_yrs} consecutive declining years."
            elif (
                val < t["liquidity"]["current_ratio_low"]
                and neg_nwc
                and declining_yrs >= 2
            ):
                sev, pers = "high", "multi_period"
                msg = f"Current ratio {val:.2f}x below 1.00x with negative NWC and {declining_yrs} declining years."
            elif val < t["liquidity"]["current_ratio_low"] or (
                val < t["liquidity"]["current_ratio_watch"] and declining_yrs >= 2
            ):
                sev = "moderate"
                pers = "multi_period" if declining_yrs >= 2 else "single_period"
                msg = f"Current ratio {val:.2f}x breaches liquidity screening context (declining years: {declining_yrs}, negative NWC: {neg_nwc})."
            elif val < t["liquidity"]["current_ratio_watch"] and declining_yrs == 1:
                sev, pers = "low", "single_period"
                msg = f"Temporary single-period liquidity softening: current ratio {val:.2f}x."
            else:
                sev, pers = None, "not_applicable"
                msg = (
                    f"Current ratio {val:.2f}x shows no liquidity deterioration signal."
                )
            candidates.append(
                _make_signal(
                    rule_id="LIQ-001",
                    category="liquidity",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="current_ratio",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=val,
                    threshold_value=t["liquidity"]["current_ratio_low"],
                    trigger_formula="current_ratio level + consecutive declines + net_working_capital",
                    explanation=msg,
                    limitations=[
                        "Single balance-sheet snapshot excludes undrawn bank lines and debt maturity schedule."
                    ],
                    evidence=ev,
                )
            )

        # 2. LEV-001: Leverage & debt concentration (requires trend/equity context)
        de = ratio_idx.get((basis, "debt_to_equity_incl_leases", end))
        if de is None or de.status != "COMPUTED":
            de_alt = ratio_idx.get((basis, "debt_to_equity_excl_leases", end))
            if de_alt is not None and de_alt.status == "COMPUTED":
                de = de_alt
        eq_ratio = ratio_idx.get((basis, "equity_ratio", end))
        debt_yoy = yoy_idx.get((basis, "gross_debt_excl_leases", end))
        if de is not None and de.status == "COMPUTED":
            ev = [_ev_ratio(de)]
            if eq_ratio is not None:
                ev.append(_ev_ratio(eq_ratio))
            if debt_yoy is not None:
                ev.append(_ev_yoy(debt_yoy))
            debt_faster_yrs = trailing_yoy_count(
                basis,
                "gross_debt_excl_leases",
                end,
                lambda y: "debt_growth_exceeds_asset_growth" in y.deterioration_flags,
            )
            low_eq = (
                eq_ratio is not None
                and eq_ratio.status == "COMPUTED"
                and eq_ratio.value < t["leverage"]["equity_ratio_low"]
            )
            val = de.value
            if val >= t["leverage"]["debt_to_equity_critical"] and debt_faster_yrs >= 2:
                sev, pers = "critical", "multi_period"
                msg = f"High leverage ({val:.2f}x) with debt growing faster than assets for {debt_faster_yrs} consecutive years."
            elif val >= t["leverage"]["debt_to_equity_high"] and (
                debt_faster_yrs >= 1 or low_eq
            ):
                sev, pers = (
                    "high",
                    "multi_period" if debt_faster_yrs >= 2 else "single_period",
                )
                msg = f"Leverage {val:.2f}x elevated alongside debt concentration/thin equity buffer."
            elif val >= t["leverage"]["debt_to_equity_watch"] and debt_faster_yrs >= 1:
                sev, pers = (
                    "moderate",
                    "multi_period" if debt_faster_yrs >= 2 else "single_period",
                )
                msg = f"Leverage {val:.2f}x rising faster than asset growth."
            elif val >= t["leverage"]["debt_to_equity_watch"]:
                sev, pers = "informational", "single_period"
                msg = f"Leverage {val:.2f}x above watch level without confirmed multi-year debt acceleration."
            elif debt_faster_yrs >= 2:
                sev, pers = "low", "multi_period"
                msg = f"Debt grew faster than assets for {debt_faster_yrs} consecutive years (leverage still {val:.2f}x)."
            else:
                sev, pers = None, "not_applicable"
                msg = f"No leverage escalation signal at {val:.2f}x."
            candidates.append(
                _make_signal(
                    rule_id="LEV-001",
                    category="leverage",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric=de.metric_code,
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=val,
                    threshold_value=t["leverage"]["debt_to_equity_high"],
                    trigger_formula="debt_to_equity + debt_growth_vs_assets + equity_ratio",
                    explanation=msg,
                    limitations=[
                        "Does not inspect debt covenants, collateral, maturity profile, or off-balance-sheet guarantees."
                    ],
                    evidence=ev,
                )
            )
        elif (
            de is not None
            and de.status == "NOT_APPLICABLE"
            and "negative_denominator" in de.reasons
        ):
            candidates.append(
                _make_signal(
                    rule_id="LEV-001",
                    category="leverage",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric=de.metric_code,
                    status="TRIGGERED",
                    severity="critical",
                    persistence="structural",
                    trigger_formula="negative total_equity with reportable debt",
                    explanation="Negative book equity renders debt-to-equity non-applicable and indicates severe capital erosion.",
                    evidence=[_ev_ratio(de)],
                    reasons=list(de.reasons),
                )
            )
        else:
            candidates.append(
                _make_signal(
                    rule_id="LEV-001",
                    category="leverage",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="debt_to_equity",
                    status="REVIEW_REQUIRED"
                    if de and de.status == "REVIEW_REQUIRED"
                    else "INSUFFICIENT_DATA",
                    trigger_formula="debt_to_equity + debt_growth_vs_assets + equity_ratio",
                    explanation="Debt-to-equity unavailable; missing borrowings are not assumed to be zero.",
                    evidence=[_ev_ratio(de)] if de else [],
                    reasons=list(de.reasons) if de else ["debt_to_equity_unavailable"],
                )
            )

        # 3. PROF-001: Profitability deterioration (margin compression + PAT trend)
        npm = ratio_idx.get((basis, "net_profit_margin", end))
        npm_yoy = yoy_idx.get((basis, "net_profit_margin", end))
        pat_yoy = yoy_idx.get((basis, "profit_after_tax", end))
        if npm is not None and npm.status == "COMPUTED":
            ev = [_ev_ratio(npm)]
            if npm_yoy is not None:
                ev.append(_ev_yoy(npm_yoy))
            if pat_yoy is not None:
                ev.append(_ev_yoy(pat_yoy))
            comp_yrs = trailing_yoy_count(
                basis,
                "net_profit_margin",
                end,
                lambda y: (
                    y.bps_change is not None
                    and y.bps_change < t["profitability"]["margin_compression_bps"]
                ),
            )
            loss_exp_yrs = trailing_yoy_count(
                basis,
                "profit_after_tax",
                end,
                lambda y: y.loss_outcome == "loss_expanded",
            )
            is_loss = npm.value < 0
            bps = (
                npm_yoy.bps_change if npm_yoy and npm_yoy.status == "COMPUTED" else None
            )
            if is_loss and loss_exp_yrs >= 2:
                sev, pers = "critical", "multi_period"
                msg = f"Persistent expanding net losses across {loss_exp_yrs} consecutive years (net margin {npm.value * 100:.2f}%)."
            elif is_loss and comp_yrs >= 1:
                sev, pers = (
                    "high",
                    "multi_period" if loss_exp_yrs >= 1 else "single_period",
                )
                msg = f"Net loss (margin {npm.value * 100:.2f}%) with margin deterioration."
            elif comp_yrs >= t["profitability"]["persistent_years"]:
                sev, pers = (
                    "high"
                    if (
                        bps
                        and bps <= t["profitability"]["margin_compression_severe_bps"]
                    )
                    else "moderate",
                    "multi_period",
                )
                msg = f"Net profit margin compressed for {comp_yrs} consecutive years (latest {bps:.0f} bps)."
            elif (
                bps is not None
                and bps <= t["profitability"]["margin_compression_severe_bps"]
            ):
                sev, pers = "moderate", "single_period"
                msg = f"Sharp single-year net margin compression ({bps:.0f} bps)."
            elif bps is not None and bps < t["profitability"]["margin_compression_bps"]:
                sev, pers = "low", "single_period"
                msg = f"Single-period net margin dip ({bps:.0f} bps); monitor persistence."
            else:
                sev, pers = None, "not_applicable"
                msg = f"No profitability deterioration signal (net margin {npm.value * 100:.2f}%)."
            candidates.append(
                _make_signal(
                    rule_id="PROF-001",
                    category="profitability",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="net_profit_margin",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=bps if bps is not None else npm.value,
                    threshold_value=t["profitability"]["margin_compression_bps"],
                    trigger_formula="net_profit_margin level + bps compression persistence + loss_outcome",
                    explanation=msg,
                    limitations=[
                        "Does not isolate one-off tax credits, FX gains, or exceptional items unless separately disclosed."
                    ],
                    evidence=ev,
                )
            )
        else:
            candidates.append(
                _make_signal(
                    rule_id="PROF-001",
                    category="profitability",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="net_profit_margin",
                    status="REVIEW_REQUIRED"
                    if npm and npm.status == "REVIEW_REQUIRED"
                    else "INSUFFICIENT_DATA",
                    trigger_formula="net_profit_margin level + bps compression persistence + loss_outcome",
                    explanation="Net profit margin unavailable for profitability screening.",
                    evidence=[_ev_ratio(npm)] if npm else [],
                )
            )

        # 4. PROF-002: Employee cost ratio deterioration (NEVER flags high ratio standalone!)
        emp = ratio_idx.get((basis, "employee_cost_ratio", end))
        emp_yoy = yoy_idx.get((basis, "employee_cost_ratio", end))
        if emp is not None and emp.status == "COMPUTED":
            ev = [_ev_ratio(emp)]
            if emp_yoy is not None:
                ev.append(_ev_yoy(emp_yoy))
            rise_yrs = trailing_yoy_count(
                basis,
                "employee_cost_ratio",
                end,
                lambda y: (
                    y.bps_change is not None
                    and y.bps_change
                    > t["profitability"]["employee_cost_deterioration_bps"]
                ),
            )
            bps = (
                emp_yoy.bps_change if emp_yoy and emp_yoy.status == "COMPUTED" else None
            )
            margin_fell = (
                npm_yoy is not None
                and npm_yoy.status == "COMPUTED"
                and npm_yoy.bps_change is not None
                and npm_yoy.bps_change < t["profitability"]["margin_compression_bps"]
            )
            peer_med = peer_medians.get(("employee_cost_ratio", end))
            above_peer = peer_med is not None and emp.value > peer_med
            if emp_yoy is None or emp_yoy.status != "COMPUTED":
                candidates.append(
                    _make_signal(
                        rule_id="PROF-002",
                        category="profitability",
                        signal_kind="financial_risk",
                        cfg=cfg,
                        basis=basis,
                        period_end=end,
                        root_metric="employee_cost_ratio",
                        status="INSUFFICIENT_DATA",
                        trigger_formula="employee_cost_ratio YoY deterioration + margin/peer context",
                        explanation="Historical employee cost trend unavailable; standalone ratio level is never flagged as risk.",
                        limitations=[
                            "Requires multi-period trend or peer median context."
                        ],
                        evidence=ev,
                        reasons=["employee_cost_history_unavailable"],
                    )
                )
            else:
                if rise_yrs >= t["profitability"]["persistent_years"] and (
                    margin_fell or above_peer
                ):
                    sev, pers = "moderate", "multi_period"
                    msg = f"Employee cost ratio deteriorated for {rise_yrs} consecutive years (latest +{bps:.0f} bps) alongside margin/peer pressure."
                elif (
                    bps is not None
                    and bps >= t["profitability"]["employee_cost_severe_bps"]
                    and (margin_fell or above_peer)
                ):
                    sev, pers = "low", "single_period"
                    msg = f"Employee cost ratio rose +{bps:.0f} bps YoY with accompanying margin compression or above-peer level."
                elif rise_yrs >= 1 and above_peer:
                    sev, pers = "informational", "single_period"
                    msg = f"Employee cost ratio ({emp.value * 100:.2f}%) rose +{bps:.0f} bps YoY and exceeds supplied peer median ({peer_med * 100:.2f}%)."
                else:
                    sev, pers = None, "not_applicable"
                    msg = f"No employee cost deterioration risk flagged (ratio {emp.value * 100:.2f}% evaluated with historical/peer context)."
                candidates.append(
                    _make_signal(
                        rule_id="PROF-002",
                        category="profitability",
                        signal_kind="financial_risk",
                        cfg=cfg,
                        basis=basis,
                        period_end=end,
                        root_metric="employee_cost_ratio",
                        status="TRIGGERED" if sev else "CLEAR",
                        severity=sev,
                        persistence=pers,
                        observed_value=bps,
                        threshold_value=t["profitability"][
                            "employee_cost_deterioration_bps"
                        ],
                        trigger_formula="employee_cost_ratio YoY bps rise + margin compression / peer context",
                        explanation=msg,
                        limitations=[
                            "High employee cost share is structural for services/IT companies and is never flagged standalone."
                        ],
                        evidence=ev,
                    )
                )

        # 5. CFW-001: Weak cash conversion (CFO/PAT + accruals + FCF + CFO history)
        c2p = wc_idx.get((basis, "cfo_to_pat", end))
        acc = wc_idx.get((basis, "accruals_to_assets", end))
        fcf = wc_idx.get((basis, "free_cash_flow", end))
        cfo_yoy = yoy_idx.get((basis, "cash_flow_operations", end))
        if c2p is not None and c2p.status == "COMPUTED":
            ev = [_ev_wc(c2p)]
            if acc is not None:
                ev.append(_ev_wc(acc))
            if fcf is not None:
                ev.append(_ev_wc(fcf))
            neg_cfo = c2p.value < 0
            neg_cfo_yrs = trailing_yoy_count(
                basis, "cash_flow_operations", end, lambda y: y.current_value < 0
            )
            high_acc = (
                acc is not None
                and acc.status == "COMPUTED"
                and acc.value > t["cash_conversion"]["accruals_to_assets_high"]
            )
            neg_fcf = fcf is not None and fcf.status == "COMPUTED" and fcf.value < 0
            cfo_fell = (
                cfo_yoy is not None
                and cfo_yoy.status == "COMPUTED"
                and cfo_yoy.absolute_change < 0
            )
            if neg_cfo and neg_cfo_yrs >= 2:
                sev, pers = "critical", "multi_period"
                msg = f"Negative operating cash flow while profitable across {neg_cfo_yrs} periods (CFO/PAT {c2p.value:.2f}x)."
            elif neg_cfo:
                sev, pers = "high", "single_period"
                msg = f"Negative operating cash flow despite positive PAT (CFO/PAT {c2p.value:.2f}x)."
            elif c2p.value < t["cash_conversion"]["cfo_to_pat_low"] and (
                high_acc or neg_fcf or cfo_fell
            ):
                sev, pers = "moderate", "single_period"
                msg = f"Weak cash conversion (CFO/PAT {c2p.value:.2f}x) reinforced by high accruals/negative FCF/CFO decline."
            elif c2p.value < t["cash_conversion"]["cfo_to_pat_watch"]:
                sev, pers = "low", "single_period"
                msg = f"Modest cash conversion softness (CFO/PAT {c2p.value:.2f}x); verify working-capital timing."
            else:
                sev, pers = None, "not_applicable"
                msg = f"Healthy cash conversion (CFO/PAT {c2p.value:.2f}x)."
            candidates.append(
                _make_signal(
                    rule_id="CFW-001",
                    category="cash_conversion",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="cfo_to_pat",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=c2p.value,
                    threshold_value=t["cash_conversion"]["cfo_to_pat_low"],
                    trigger_formula="cfo_to_pat + accruals_to_assets + free_cash_flow + CFO trend",
                    explanation=msg,
                    limitations=[
                        "Temporary tax/receivable timing differences can depress single-year CFO/PAT without underlying distress."
                    ],
                    evidence=ev,
                )
            )
        elif c2p is not None and c2p.status != "NOT_APPLICABLE":
            candidates.append(
                _make_signal(
                    rule_id="CFW-001",
                    category="cash_conversion",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="cfo_to_pat",
                    status=c2p.status,
                    trigger_formula="cfo_to_pat + accruals_to_assets + free_cash_flow",
                    explanation="Cash conversion ratio unavailable for screening.",
                    evidence=[_ev_wc(c2p)],
                )
            )

        # 6. CFW-002: Persistent profit-vs-CFO divergence
        pvc_item = next(
            (p for p in pvc_by_basis.get(basis, ()) if p.current_end == end), None
        )
        if pvc_item is not None and pvc_item.status == "COMPUTED":
            pers_div = trailing_pvc_count(
                basis,
                end,
                lambda p: (
                    p.divergence_flag in ("profit_outpaced_cfo", "sign_divergence")
                ),
            )
            if pers_div >= 3:
                sev, pers = "high", "multi_period"
                msg = f"Profit outpaced/diverged from CFO for {pers_div} consecutive years."
            elif pers_div >= t["cash_conversion"]["persistent_divergence_years"]:
                sev, pers = "moderate", "multi_period"
                msg = f"Persistent profit-vs-CFO divergence across {pers_div} consecutive years."
            elif pvc_item.divergence_flag == "sign_divergence":
                sev, pers = "moderate", "single_period"
                msg = "Profit and operating cash flow moved in opposite directions."
            elif pvc_item.divergence_flag == "profit_outpaced_cfo":
                sev, pers = "informational", "single_period"
                msg = "Single-period profit growth outpaced CFO growth; check persistence before escalating."
            else:
                sev, pers = None, "not_applicable"
                msg = "Profit and CFO growth are aligned or CFO outpaced profit."
            candidates.append(
                _make_signal(
                    rule_id="CFW-002",
                    category="cash_conversion",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="profit_vs_cfo_divergence",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=pvc_item.growth_gap_pct,
                    threshold_value=-t["cash_conversion"]["divergence_gap_ratio"],
                    trigger_formula="trailing consecutive profit_outpaced_cfo / sign_divergence years",
                    explanation=msg,
                    limitations=[
                        "Working-capital investments during rapid growth can temporarily lag CFO behind earnings."
                    ],
                    evidence=[
                        WarningEvidence(
                            metric_code="profit_vs_cfo",
                            source_stage="3E",
                            period_end=end,
                            value=pvc_item.growth_gap_pct,
                            status=pvc_item.status,
                            data_quality=pvc_item.data_quality,
                            observation_ids=pvc_item.input_observation_ids,
                        )
                    ],
                )
            )

        # 7. WC-001: Working capital deterioration (DSO stretch + cash conversion context)
        dso = wc_idx.get((basis, "dso", end))
        dso_yoy = yoy_idx.get((basis, "dso", end))
        if (
            dso is not None
            and dso.status == "COMPUTED"
            and dso_yoy is not None
            and dso_yoy.status == "COMPUTED"
        ):
            stretch_yrs = trailing_yoy_count(
                basis, "dso", end, lambda y: y.absolute_change > 0
            )
            chg = dso_yoy.absolute_change
            weak_cfo = (
                c2p is not None
                and c2p.status == "COMPUTED"
                and c2p.value < t["cash_conversion"]["cfo_to_pat_low"]
            )
            if (
                stretch_yrs >= t["working_capital"]["persistent_stretch_years"]
                and weak_cfo
            ):
                sev, pers = "high", "multi_period"
                msg = f"DSO stretched for {stretch_yrs} consecutive years (latest +{chg:.1f} days) alongside weak CFO/PAT."
            elif stretch_yrs >= t["working_capital"]["persistent_stretch_years"] or (
                chg >= t["working_capital"]["dso_stretch_high_days"] and weak_cfo
            ):
                sev, pers = (
                    "moderate",
                    "multi_period" if stretch_yrs >= 2 else "single_period",
                )
                msg = f"Receivables collection slowed ({chg:+.1f} days YoY, {stretch_yrs} rising year(s))."
            elif chg >= t["working_capital"]["dso_stretch_watch_days"]:
                sev, pers = "low", "single_period"
                msg = f"Single-period DSO increase ({chg:+.1f} days); monitor customer collections."
            else:
                sev, pers = None, "not_applicable"
                msg = f"No DSO stretch signal ({chg:+.1f} days YoY)."
            candidates.append(
                _make_signal(
                    rule_id="WC-001",
                    category="working_capital",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="dso",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=chg,
                    threshold_value=t["working_capital"]["dso_stretch_watch_days"],
                    trigger_formula="dso YoY change + consecutive stretch years + cfo_to_pat",
                    explanation=msg,
                    limitations=[
                        "Contract assets and unbilled receivables are not yet in the catalog and may shift true IT collection cycles."
                    ],
                    evidence=[_ev_wc(dso), _ev_yoy(dso_yoy)],
                )
            )
        elif dso is not None:
            candidates.append(
                _make_signal(
                    rule_id="WC-001",
                    category="working_capital",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="dso",
                    status="REVIEW_REQUIRED"
                    if dso.status == "REVIEW_REQUIRED"
                    else "INSUFFICIENT_DATA",
                    trigger_formula="dso YoY change + consecutive stretch years",
                    explanation="Insufficient historical DSO data for working capital deterioration screening.",
                    evidence=[_ev_wc(dso)],
                )
            )

        # 8. COV-001: Debt servicing & interest coverage concerns
        ic = ratio_idx.get((basis, "interest_coverage_proxy", end))
        cfo_int = ratio_idx.get((basis, "cfo_to_cash_interest_paid", end))
        d_ebitda = ratio_idx.get((basis, "debt_to_ebitda_proxy", end))
        if ic is not None and ic.status == "COMPUTED":
            ev = [_ev_ratio(ic)]
            if cfo_int is not None and cfo_int.status == "COMPUTED":
                ev.append(_ev_ratio(cfo_int))
            if d_ebitda is not None and d_ebitda.status == "COMPUTED":
                ev.append(_ev_ratio(d_ebitda))
            high_d_ebitda = (
                d_ebitda is not None
                and d_ebitda.status == "COMPUTED"
                and d_ebitda.value > t["debt_servicing"]["debt_to_ebitda_high"]
            )
            weak_cash_int = (
                cfo_int is not None
                and cfo_int.status == "COMPUTED"
                and cfo_int.value < t["debt_servicing"]["interest_coverage_low"]
            )
            val = ic.value
            if val < t["debt_servicing"]["interest_coverage_critical"] and (
                weak_cash_int or high_d_ebitda
            ):
                sev, pers = "critical", "structural"
                msg = f"Interest coverage proxy {val:.2f}x below 1.00x with weak cash interest/high debt-to-EBITDA proxy."
            elif val < t["debt_servicing"]["interest_coverage_high"]:
                sev, pers = "high", "single_period"
                msg = f"Weak accrual interest coverage proxy ({val:.2f}x)."
            elif val < t["debt_servicing"]["interest_coverage_low"] or high_d_ebitda:
                sev, pers = "moderate", "single_period"
                msg = f"Coverage pressure: interest coverage proxy {val:.2f}x (high debt/EBITDA proxy: {high_d_ebitda})."
            elif val < t["debt_servicing"]["interest_coverage_watch"]:
                sev, pers = "low", "single_period"
                msg = f"Interest coverage proxy {val:.2f}x below watch threshold."
            else:
                sev, pers = None, "not_applicable"
                msg = f"Strong interest coverage proxy ({val:.2f}x)."
            candidates.append(
                _make_signal(
                    rule_id="COV-001",
                    category="debt_servicing",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="interest_coverage_proxy",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence=pers,
                    observed_value=val,
                    threshold_value=t["debt_servicing"]["interest_coverage_low"],
                    trigger_formula="interest_coverage_proxy + cfo_to_cash_interest_paid + debt_to_ebitda_proxy",
                    explanation=msg,
                    limitations=[
                        "Uses accrual EBIT proxy (finance_costs may include non-interest charges); not a contractual DSCR."
                    ],
                    evidence=ev,
                )
            )
        elif ic is not None and ic.status != "NOT_APPLICABLE":
            candidates.append(
                _make_signal(
                    rule_id="COV-001",
                    category="debt_servicing",
                    signal_kind="financial_risk",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="interest_coverage_proxy",
                    status=ic.status,
                    trigger_formula="interest_coverage_proxy",
                    explanation="Interest coverage proxy unavailable.",
                    evidence=[_ev_ratio(ic)],
                )
            )

        # 12. DQ-003: Elevated review_required / insufficient_data share (data_quality!)
        period_ratios = [r for r in ratios if r.basis == basis and r.end == end]
        if period_ratios:
            n_tot = Decimal(len(period_ratios))
            n_rev = Decimal(
                sum(1 for r in period_ratios if r.status == "REVIEW_REQUIRED")
            )
            n_ins = Decimal(
                sum(1 for r in period_ratios if r.status == "INSUFFICIENT_DATA")
            )
            rev_share = n_rev / n_tot
            ins_share = n_ins / n_tot
            if rev_share >= t["data_quality"]["review_share_high"]:
                sev = "high"
                msg = f"{rev_share * 100:.0f}% of Stage 3C ratios require review (data/presentation gap, not credit risk)."
                obs_s, thr_s = rev_share, t["data_quality"]["review_share_high"]
            elif rev_share >= t["data_quality"]["review_share_moderate"]:
                sev = "moderate"
                msg = f"{rev_share * 100:.0f}% of Stage 3C ratios require review (data/presentation gap, not credit risk)."
                obs_s, thr_s = rev_share, t["data_quality"]["review_share_moderate"]
            elif ins_share >= t["data_quality"]["insufficient_share_low"]:
                sev = "low"
                msg = f"{ins_share * 100:.0f}% of Stage 3C ratios lack sufficient input data."
                obs_s, thr_s = ins_share, t["data_quality"]["insufficient_share_low"]
            else:
                sev = None
                msg = f"Ratio completeness acceptable (review {rev_share * 100:.0f}%, insufficient {ins_share * 100:.0f}%)."
                obs_s, thr_s = rev_share, t["data_quality"]["review_share_moderate"]
            candidates.append(
                _make_signal(
                    rule_id="DQ-003",
                    category="data_quality",
                    signal_kind="data_quality",
                    cfg=cfg,
                    basis=basis,
                    period_end=end,
                    root_metric="ratio_completeness",
                    status="TRIGGERED" if sev else "CLEAR",
                    severity=sev,
                    persistence="single_period",
                    observed_value=obs_s,
                    threshold_value=thr_s,
                    trigger_formula="review_required / insufficient_data ratio share",
                    explanation=msg,
                    limitations=[
                        "Reflects extraction/presentation coverage, not borrower credit risk."
                    ],
                    data_quality_override="validated"
                    if all(
                        r.data_quality == "validated"
                        for r in period_ratios
                        if r.status == "COMPUTED"
                    )
                    else "provisional",
                )
            )

    # ---- 9. HIST-001: Sustained historical deterioration across revenue & CFO ----
    for (basis, code), s in sorted(
        series_idx.items(), key=lambda x: (x[0][0].model_dump_json(), x[0][1])
    ):
        if code not in ("revenue_operations", "cash_flow_operations"):
            continue
        yrs = s.consecutive_deterioration_years
        if yrs >= t["historical"]["consecutive_deterioration_high_years"]:
            sev = "high"
        elif yrs >= t["historical"]["consecutive_deterioration_moderate_years"]:
            sev = "moderate"
        else:
            continue
        candidates.append(
            _make_signal(
                rule_id="HIST-001",
                category="historical_deterioration",
                signal_kind="financial_risk",
                cfg=cfg,
                basis=basis,
                period_end=s.points[-1].end if s.points else None,
                root_metric=code,
                status="TRIGGERED",
                severity=sev,
                persistence="multi_period",
                observed_value=Decimal(yrs),
                threshold_value=Decimal(
                    t["historical"]["consecutive_deterioration_moderate_years"]
                ),
                trigger_formula="consecutive_deterioration_years >= threshold",
                explanation=f"{code} deteriorated for {yrs} consecutive years (flags: {', '.join(s.deterioration_flags)}).",
                limitations=[
                    "Purely historical pattern; does not forecast future performance."
                ],
                data_quality_override="provisional",
            )
        )

    # ---- 10. DQ-001: Stage 3B Accounting validation failures ----
    fails_by_basis_end: dict[tuple, list] = defaultdict(list)
    for v in validations:
        if v.status == "FAIL":
            fails_by_basis_end[(v.target.basis, v.target.end)].append(v)
    for (basis, end), vlist in sorted(
        fails_by_basis_end.items(), key=lambda x: (x[0][0].model_dump_json(), x[0][1])
    ):
        sev = "high" if len(vlist) >= 2 else "moderate"
        candidates.append(
            _make_signal(
                rule_id="DQ-001",
                category="data_quality",
                signal_kind="data_quality",
                cfg=cfg,
                basis=basis,
                period_end=end,
                root_metric="accounting_validation_fail",
                status="TRIGGERED",
                severity=sev,
                persistence="multi_period" if len(vlist) >= 2 else "single_period",
                observed_value=Decimal(len(vlist)),
                threshold_value=Decimal(1),
                trigger_formula="count(Stage 3B ValidationResult.status == 'FAIL')",
                explanation=f"{len(vlist)} accounting validation check(s) failed: {', '.join(sorted(v.rule_id for v in vlist))}.",
                limitations=[
                    "Indicates extraction/source discrepancy rather than proven financial misstatement."
                ],
                evidence=[
                    WarningEvidence(
                        metric_code=v.rule_id,
                        source_stage="3B",
                        period_end=end,
                        value=v.difference,
                        status=v.status,
                        data_quality="provisional",
                        source_id=v.validation_id,
                        observation_ids=v.input_observation_ids,
                    )
                    for v in vlist
                ],
                data_quality_override="provisional",
            )
        )

    # ---- 11. DQ-002: Consistency issues & unconfirmed accounting standards ----
    basis_by_company = defaultdict(list)
    for b in sorted(all_bases, key=lambda x: x.model_dump_json()):
        basis_by_company[b.company].append(b)
        if b.standard is None:
            candidates.append(
                _make_signal(
                    rule_id="DQ-002",
                    category="data_quality",
                    signal_kind="data_quality",
                    cfg=cfg,
                    basis=b,
                    period_end=None,
                    root_metric="accounting_standard_unconfirmed",
                    status="TRIGGERED",
                    severity="informational",
                    persistence="structural",
                    trigger_formula="basis.standard is None",
                    explanation=f"Accounting standard is unconfirmed (None) for {b.company} ({b.scope}); verify before cross-company peer comparison.",
                    limitations=[
                        "Extraction did not capture an explicit standard header token."
                    ],
                    data_quality_override="provisional",
                )
            )
    for iss in trends.consistency_issues:
        b = iss.basis or basis_by_company.get(iss.company, [None])[0]
        if b is None:
            continue
        sev = (
            "moderate"
            if iss.issue_type == "restatement_conflict"
            else "low"
            if iss.issue_type
            in (
                "period_length_mismatch",
                "missing_intermediate_year",
                "non_consecutive_period",
            )
            else "informational"
        )
        candidates.append(
            _make_signal(
                rule_id="DQ-002",
                category="data_quality",
                signal_kind="data_quality",
                cfg=cfg,
                basis=b,
                period_end=iss.affected_ends[-1] if iss.affected_ends else None,
                root_metric=iss.issue_type,
                status="TRIGGERED",
                severity=sev,
                persistence="structural",
                trigger_formula=f"Stage 3E ConsistencyIssue.{iss.issue_type}",
                explanation=iss.detail,
                limitations=[
                    "Data/reporting consistency flag; not a financial-distress indicator."
                ],
                data_quality_override="provisional",
            )
        )

    # Deduplicate by canonical dedup_key (preserving highest severity if collided).
    sev_rank = {"informational": 0, "low": 1, "moderate": 2, "high": 3, "critical": 4}
    deduped: dict[str, WarningSignal] = {}
    suppressed = 0
    for sig in sorted(candidates, key=lambda signal: signal.model_dump_json()):
        prev = deduped.get(sig.dedup_key)
        if prev is None:
            deduped[sig.dedup_key] = sig
        else:
            suppressed += 1
            if (sev_rank.get(sig.severity or "", -1)) > (
                sev_rank.get(prev.severity or "", -1)
            ):
                deduped[sig.dedup_key] = sig
            elif (
                sig.rule_id == "DQ-002"
                and sig.severity == prev.severity
                and sig.explanation != prev.explanation
            ):
                deduped[sig.dedup_key] = prev.model_copy(
                    update={
                        "explanation": "\n".join(
                            sorted(
                                set(prev.explanation.split("\n")) | {sig.explanation}
                            )
                        )
                    }
                )

    ordered = sorted(
        deduped.values(),
        key=lambda s: (
            s.basis.company,
            s.basis.scope,
            str(s.basis.standard),
            str(s.period_end or ""),
            s.rule_id,
            s.dedup_key,
        ),
    )
    return WarningReport(
        threshold_version=cfg.version,
        disclaimer=cfg.disclaimer,
        warnings=tuple(ordered),
        suppressed_duplicates=suppressed,
    )
