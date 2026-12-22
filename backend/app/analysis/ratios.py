"""Deterministic, read-only Stage 3C financial ratios engine."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext
from typing import Literal

from backend.app.analysis.validation import field_key, get_field, selected_evidence
from backend.app.schemas.ratios import RatioInput, RatioPresentation, RatioResult

BalanceMode = Literal["average_balance", "ending_balance"]

EBIT_PROXY_ASSUMPTION = (
    "ebit_proxy = profit_before_tax + finance_costs; finance_costs may include "
    "non-interest items and is not a guaranteed reported EBIT line"
)
EBITDA_PROXY_ASSUMPTION = (
    "ebitda_proxy = profit_before_tax + finance_costs + depreciation_amortization; "
    "proxy metric rather than reported GAAP/Ind AS EBITDA"
)
INTEREST_COVERAGE_PROXY_ASSUMPTION = (
    "interest_coverage_proxy uses ebit_proxy / finance_costs; distinct from "
    "cfo_to_cash_interest_paid which measures cash-flow coverage of cash interest paid"
)
CFO_INTEREST_ASSUMPTION = (
    "cfo_to_cash_interest_paid uses cash_flow_operations / abs(interest_paid); "
    "distinct from accrual EBIT-based interest_coverage_proxy"
)
TOTAL_EQUITY_ROE_ASSUMPTION = (
    "roe_total_equity uses total_equity including non-controlling interests; "
    "distinct from parent-only roe_parent"
)


@dataclass(frozen=True)
class ResolvedInput:
    code: str
    role: str
    field: object
    evidence: object | None

    @property
    def eligible(self) -> bool:
        return self.evidence is not None

    @property
    def value(self) -> Decimal | None:
        return self.field.value if self.eligible else None

    def to_contract(self) -> RatioInput:
        ev = self.evidence
        source_status: Literal["reference_matched", "provisional", "unavailable"]
        if ev is None:
            source_status = "unavailable"
        elif ev.source_check == "matched":
            source_status = "reference_matched"
        else:
            source_status = "provisional"
        return RatioInput(
            code=self.code,
            role=self.role,
            period_start=self.field.key.start,
            period_end=self.field.key.end,
            value=self.field.value if ev is not None else None,
            observation_id=ev.observation_id if ev is not None else None,
            document_sha256=ev.document_sha256 if ev is not None else None,
            field_status=self.field.status,
            source_status=source_status,
        )


def _fetch(fields, basis, end, code, role, start=None) -> ResolvedInput:
    key = field_key(basis, end, code, start)
    field = get_field(fields, key)
    evidence = selected_evidence(field)
    return ResolvedInput(code=code, role=role, field=field, evidence=evidence)


def _precision_for(*values: Decimal) -> int:
    nonzero = [v for v in values if v is not None]
    if not nonzero:
        return 32
    max_adj = max(v.adjusted() for v in nonzero)
    min_exp = min(v.as_tuple().exponent for v in nonzero)
    return max(40, max_adj - min_exp + 20)


def _decimal_add(values: list[Decimal]) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(*values)
        return sum(values, Decimal(0))


def _decimal_div(numerator: Decimal, denominator: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _precision_for(numerator, denominator)
        return numerator / denominator


def _index_validations(validations) -> dict[tuple, object]:
    index = {}
    for res in validations:
        t = res.target
        index[(res.rule_id, t.basis, t.start, t.end)] = res
    return index


def _validation_links(val_index, rule_ids, basis, start, end):
    ids = []
    statuses = {}
    for rid in rule_ids:
        key_start = None if rid.startswith("BS-") else start
        res = val_index.get((rid, basis, key_start, end))
        if res is not None:
            ids.append(res.validation_id)
            statuses[rid] = res.status
        else:
            statuses[rid] = "missing"
    return tuple(ids), statuses


def _presentation_for(resolved_inputs, presentations, basis, start, end):
    hashes = {i.evidence.document_sha256 for i in resolved_inputs if i.eligible}
    if len(hashes) != 1:
        return None
    matches = [
        p
        for p in presentations
        if p.document_sha256 in hashes
        and p.basis == basis
        and p.end == end
        and (start is None or p.start is None or p.start == start)
    ]
    return matches[0] if len(matches) == 1 else None


def _input_state(resolved_inputs):
    """Return blocking review reasons and missing reasons from inputs."""
    reasons = []
    has_review = False
    has_missing = False
    for inp in resolved_inputs:
        if inp.eligible:
            continue
        if inp.field.status == "review_required" or (
            inp.field.status == "provisional" and not inp.eligible
        ):
            has_review = True
            reasons.append(f"{inp.code}@{inp.field.key.end}: {inp.field.status}")
        else:
            has_missing = True
            reasons.append(f"{inp.code}@{inp.field.key.end}: insufficient_data")
    return has_review, has_missing, reasons


def _make_result(
    *,
    metric_code: str,
    category: str,
    formula: str,
    unit: str,
    basis,
    start,
    end,
    balance_basis: str,
    inputs: list[ResolvedInput],
    val_index,
    rule_ids: tuple[str, ...],
    is_proxy: bool = False,
    numerator: Decimal | None = None,
    denominator: Decimal | None = None,
    value: Decimal | None = None,
    status: str | None = None,
    assumptions: list[str] | None = None,
    extra_reasons: list[str] | None = None,
    presentation: RatioPresentation | None = None,
    require_validation_pass: bool = False,
    denominator_rule: Literal["nonzero", "positive"] = "nonzero",
    allow_mixed_documents: bool = False,
) -> RatioResult:
    assumptions = list(assumptions or ())
    reasons = list(extra_reasons or ())
    val_ids, val_statuses = _validation_links(val_index, rule_ids, basis, start, end)

    has_val_fail = any(s == "FAIL" for s in val_statuses.values())
    if has_val_fail:
        for rid, s in val_statuses.items():
            if s == "FAIL":
                reasons.append(f"validation_failed:{rid}")

    has_review, has_missing, inp_reasons = _input_state(inputs)
    reasons.extend(inp_reasons)

    # Check mixed source documents when not explicitly allowed (e.g., avg balances across two annual reports).
    if not allow_mixed_documents:
        doc_hashes = {i.evidence.document_sha256 for i in inputs if i.eligible}
        if len(doc_hashes) > 1:
            has_review = True
            reasons.append("mixed_document_presentations")

    # Add standard-unconfirmed note when standard is None.
    if basis.standard is None:
        assumptions.append("accounting_standard_unconfirmed")

    if status is None:
        if has_val_fail or has_review:
            status = "REVIEW_REQUIRED"
        elif has_missing or numerator is None or (
            unit != "money" and denominator is None
        ):
            status = "INSUFFICIENT_DATA"
        elif unit != "money":
            if denominator == 0:
                status = "NOT_APPLICABLE"
                reasons.append("zero_denominator")
            elif denominator_rule == "positive" and denominator < 0:
                status = "NOT_APPLICABLE"
                reasons.append("negative_denominator")
            else:
                value = _decimal_div(numerator, denominator)
                status = "COMPUTED"
        else:
            value = numerator
            status = "COMPUTED"
    elif status == "COMPUTED" and (has_val_fail or has_review):
        status = "REVIEW_REQUIRED"
        value = None

    if status == "COMPUTED":
        all_matched = bool(inputs) and all(
            i.eligible and i.evidence.source_check == "matched" for i in inputs
        )
        all_rules_passed = bool(val_statuses) and all(
            s == "PASS" for s in val_statuses.values()
        )
        if all_matched and (all_rules_passed or (not rule_ids and not require_validation_pass)):
            data_quality = "validated"
        else:
            data_quality = "provisional"
            if not all_matched:
                reasons.append("provisional_source_inputs")
            for rid, s in val_statuses.items():
                if s != "PASS":
                    reasons.append(f"validation_not_passed:{rid}:{s}")
    else:
        data_quality = "unavailable"
        value = None

    input_contracts = tuple(i.to_contract() for i in inputs)
    obs_ids = tuple(
        dict.fromkeys(i.evidence.observation_id for i in inputs if i.eligible)
    )
    identity = "|".join(
        [
            metric_code,
            formula,
            basis.model_dump_json(),
            str(start or ""),
            str(end),
            balance_basis,
            *(ic.model_dump_json() for ic in input_contracts),
            ",".join(val_ids),
            presentation.model_dump_json() if presentation else "",
        ]
    )
    return RatioResult(
        ratio_id=hashlib.sha256(identity.encode()).hexdigest(),
        metric_code=metric_code,
        category=category,
        formula=formula,
        unit=unit,
        basis=basis,
        start=start,
        end=end,
        is_proxy=is_proxy,
        value=value,
        numerator=numerator,
        denominator=denominator if unit != "money" else None,
        status=status,
        data_quality=data_quality,
        balance_basis=balance_basis,
        inputs=input_contracts,
        input_observation_ids=obs_ids,
        validation_ids=val_ids,
        validation_statuses=val_statuses,
        assumptions=tuple(dict.fromkeys(assumptions)),
        reasons=tuple(dict.fromkeys(reasons)),
        presentation=presentation,
    )


def _avg_balance(
    fields, basis, start, end, code: str, balance_mode: BalanceMode
) -> tuple[Decimal | None, list[ResolvedInput], str, list[str], list[str]]:
    closing = _fetch(fields, basis, end, code, f"{code}_closing")
    if balance_mode == "ending_balance":
        val = closing.value if closing.eligible else None
        return (
            val,
            [closing],
            "ending_balance",
            ["ending_balance_used_instead_of_average"],
            [],
        )
    if start is None:
        return None, [closing], "average_balance", [], ["flow_start_missing"]
    prior_end = start - timedelta(days=1)
    opening = _fetch(fields, basis, prior_end, code, f"{code}_opening")
    inputs = [opening, closing]
    if opening.eligible and closing.eligible:
        avg = _decimal_div(
            _decimal_add([opening.value, closing.value]), Decimal(2)
        )
        return avg, inputs, "average_balance", [], []
    reasons = []
    if not opening.eligible and opening.field.status == "insufficient_data":
        reasons.append(f"prior_balance_missing:{code}@{prior_end}")
    return None, inputs, "average_balance", [], reasons


def _resolve_gross_debt(
    fields, basis, end, presentations, include_leases: bool
) -> tuple[Decimal | None, list[ResolvedInput], list[str], list[str], RatioPresentation | None]:
    cur_b = _fetch(fields, basis, end, "current_borrowings", "current_borrowings")
    nc_b = _fetch(fields, basis, end, "non_current_borrowings", "non_current_borrowings")
    cur_mat = _fetch(fields, basis, end, "current_debt_maturities", "current_debt_maturities")
    inputs = [cur_b, nc_b]
    assumptions: list[str] = []
    reasons: list[str] = []

    p = _presentation_for(
        [cur_b, nc_b, cur_mat], presentations, basis, None, end
    )
    overlap = p.current_debt_maturities_overlap if p else None

    if cur_mat.eligible or cur_mat.field.status == "review_required":
        inputs.append(cur_mat)
        if overlap is None:
            reasons.append("presentation_not_confirmed:current_debt_maturities_overlap")
        elif overlap == "separate":
            assumptions.append("current_debt_maturities_added_as_separate")
        elif overlap == "included_in_current_borrowings":
            assumptions.append("current_debt_maturities_already_in_current_borrowings")
    elif overlap == "separate":
        inputs.append(cur_mat)
        reasons.append(f"current_debt_maturities@{end}: insufficient_data")
    elif overlap is None:
        assumptions.append("current_debt_maturities_not_separately_reported")

    if include_leases:
        cl = _fetch(fields, basis, end, "current_lease_liabilities", "current_lease_liabilities")
        ncl = _fetch(fields, basis, end, "non_current_lease_liabilities", "non_current_lease_liabilities")
        inputs.extend([cl, ncl])
        assumptions.append("includes_recognized_lease_liabilities")
        p = p or _presentation_for(inputs, presentations, basis, None, end)

    if any(r.startswith("presentation_not_confirmed") for r in reasons):
        return None, inputs, assumptions, reasons, p

    debt_terms: list[ResolvedInput] = [cur_b, nc_b]
    if overlap == "separate":
        debt_terms.append(cur_mat)
    if include_leases:
        debt_terms.extend([cl, ncl])

    if not all(t.eligible for t in debt_terms):
        return None, inputs, assumptions, reasons, p

    total = _decimal_add([t.value for t in debt_terms])
    return total, inputs, assumptions, reasons, p


def _balance_ratios(fields, basis, end, val_index, presentations):
    results = []
    # Liquidity
    ca = _fetch(fields, basis, end, "total_current_assets", "numerator")
    cl = _fetch(fields, basis, end, "total_current_liabilities", "denominator")
    inv = _fetch(fields, basis, end, "inventories", "numerator_deduction")
    cash = _fetch(fields, basis, end, "cash_cash_equivalents", "numerator")
    cinv = _fetch(fields, basis, end, "current_investments", "numerator")
    p_liq = _presentation_for([ca, cl, inv, cash, cinv], presentations, basis, None, end)

    results.append(
        _make_result(
            metric_code="current_ratio",
            category="liquidity",
            formula="total_current_assets / total_current_liabilities",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[ca, cl],
            val_index=val_index,
            rule_ids=("BS-002", "BS-003"),
            numerator=ca.value if ca.eligible else None,
            denominator=cl.value if cl.eligible else None,
            presentation=p_liq,
        )
    )

    if inv.eligible:
        quick_num = _decimal_add([ca.value, -inv.value]) if ca.eligible else None
        results.append(
            _make_result(
                metric_code="quick_ratio",
                category="liquidity",
                formula="(total_current_assets - inventories) / total_current_liabilities",
                unit="ratio",
                basis=basis,
                start=None,
                end=end,
                balance_basis="as_of",
                inputs=[ca, inv, cl],
                val_index=val_index,
                rule_ids=("BS-002", "BS-003"),
                numerator=quick_num,
                denominator=cl.value if cl.eligible else None,
                presentation=p_liq,
            )
        )
    elif inv.field.status == "insufficient_data" and p_liq and p_liq.inventories_zero_confirmed:
        results.append(
            _make_result(
                metric_code="quick_ratio",
                category="liquidity",
                formula="(total_current_assets - 0[confirmed]) / total_current_liabilities",
                unit="ratio",
                basis=basis,
                start=None,
                end=end,
                balance_basis="as_of",
                inputs=[ca, cl],
                val_index=val_index,
                rule_ids=("BS-002", "BS-003"),
                numerator=ca.value if ca.eligible else None,
                denominator=cl.value if cl.eligible else None,
                assumptions=["inventories_confirmed_zero_by_presentation"],
                presentation=p_liq,
            )
        )
    else:
        results.append(
            _make_result(
                metric_code="quick_ratio",
                category="liquidity",
                formula="(total_current_assets - inventories) / total_current_liabilities",
                unit="ratio",
                basis=basis,
                start=None,
                end=end,
                balance_basis="as_of",
                inputs=[ca, inv, cl],
                val_index=val_index,
                rule_ids=("BS-002", "BS-003"),
                presentation=p_liq,
            )
        )

    results.append(
        _make_result(
            metric_code="strict_cash_ratio",
            category="liquidity",
            formula="cash_cash_equivalents / total_current_liabilities",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[cash, cl],
            val_index=val_index,
            rule_ids=("BS-003",),
            numerator=cash.value if cash.eligible else None,
            denominator=cl.value if cl.eligible else None,
            assumptions=["excludes_current_investments_for_strict_liquidity"],
            presentation=p_liq,
        )
    )

    cash_ratio_extra = []
    cash_ratio_num = None
    cash_ratio_status = None
    if cinv.eligible and not (p_liq and p_liq.current_investments_liquid):
        cash_ratio_extra.append("presentation_not_confirmed:current_investments_liquid")
        cash_ratio_status = "REVIEW_REQUIRED"
    elif cash.eligible and cinv.eligible and p_liq and p_liq.current_investments_liquid:
        cash_ratio_num = _decimal_add([cash.value, cinv.value])
    results.append(
        _make_result(
            metric_code="cash_ratio",
            category="liquidity",
            formula="(cash_cash_equivalents + current_investments) / total_current_liabilities",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[cash, cinv, cl],
            val_index=val_index,
            rule_ids=("BS-003",),
            numerator=cash_ratio_num,
            denominator=cl.value if cl.eligible else None,
            status=cash_ratio_status,
            assumptions=["includes_current_investments_confirmed_liquid"]
            if p_liq and p_liq.current_investments_liquid
            else [],
            extra_reasons=cash_ratio_extra,
            presentation=p_liq,
        )
    )

    # Leverage
    eq = _fetch(fields, basis, end, "total_equity", "denominator")
    ta = _fetch(fields, basis, end, "total_assets", "denominator")
    tl = _fetch(fields, basis, end, "total_liabilities", "numerator")
    ncl = _fetch(fields, basis, end, "total_non_current_liabilities", "numerator")

    debt_ex, debt_ex_inputs, debt_ex_assump, debt_ex_reasons, p_ex = _resolve_gross_debt(
        fields, basis, end, presentations, include_leases=False
    )
    results.append(
        _make_result(
            metric_code="debt_to_equity_excl_leases",
            category="leverage",
            formula="gross_debt_excl_leases / total_equity",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[*debt_ex_inputs, eq],
            val_index=val_index,
            rule_ids=("BS-001",),
            numerator=debt_ex,
            denominator=eq.value if eq.eligible else None,
            status="REVIEW_REQUIRED"
            if any(r.startswith("presentation_not_confirmed") for r in debt_ex_reasons)
            else None,
            assumptions=debt_ex_assump,
            extra_reasons=debt_ex_reasons,
            presentation=p_ex,
            denominator_rule="positive",
        )
    )

    debt_in, debt_in_inputs, debt_in_assump, debt_in_reasons, p_in = _resolve_gross_debt(
        fields, basis, end, presentations, include_leases=True
    )
    results.append(
        _make_result(
            metric_code="debt_to_equity_incl_leases",
            category="leverage",
            formula="gross_debt_incl_leases / total_equity",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[*debt_in_inputs, eq],
            val_index=val_index,
            rule_ids=("BS-001",),
            numerator=debt_in,
            denominator=eq.value if eq.eligible else None,
            status="REVIEW_REQUIRED"
            if any(r.startswith("presentation_not_confirmed") for r in debt_in_reasons)
            else None,
            assumptions=debt_in_assump,
            extra_reasons=debt_in_reasons,
            presentation=p_in,
            denominator_rule="positive",
        )
    )

    results.append(
        _make_result(
            metric_code="debt_to_assets",
            category="leverage",
            formula="gross_debt_incl_leases / total_assets",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[*debt_in_inputs, ta],
            val_index=val_index,
            rule_ids=("BS-001",),
            numerator=debt_in,
            denominator=ta.value if ta.eligible else None,
            status="REVIEW_REQUIRED"
            if any(r.startswith("presentation_not_confirmed") for r in debt_in_reasons)
            else None,
            assumptions=debt_in_assump,
            extra_reasons=debt_in_reasons,
            presentation=p_in,
            denominator_rule="positive",
        )
    )

    if tl.field.status == "insufficient_data":
        tl_inputs = [cl, ncl, eq]
        tl_num = _decimal_add([cl.value, ncl.value]) if cl.eligible and ncl.eligible else None
        tl_formula = "(total_current_liabilities + total_non_current_liabilities) / total_equity"
        tl_assump = ["total_liabilities_summed_from_independent_subtotals"]
    else:
        tl_inputs = [tl, eq]
        tl_num = tl.value if tl.eligible else None
        tl_formula = "total_liabilities / total_equity"
        tl_assump = []
    results.append(
        _make_result(
            metric_code="total_liabilities_to_equity",
            category="leverage",
            formula=tl_formula,
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=tl_inputs,
            val_index=val_index,
            rule_ids=("BS-001", "BS-003"),
            numerator=tl_num,
            denominator=eq.value if eq.eligible else None,
            assumptions=tl_assump,
            presentation=p_liq,
            denominator_rule="positive",
        )
    )

    results.append(
        _make_result(
            metric_code="equity_ratio",
            category="leverage",
            formula="total_equity / total_assets",
            unit="ratio",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[eq, ta],
            val_index=val_index,
            rule_ids=("BS-001",),
            numerator=eq.value if eq.eligible else None,
            denominator=ta.value if ta.eligible else None,
            presentation=p_liq,
            denominator_rule="positive",
        )
    )

    nd_extra = list(debt_in_reasons)
    nd_assump = list(debt_in_assump)
    nd_status = None
    nd_val = None
    if any(r.startswith("presentation_not_confirmed") for r in nd_extra):
        nd_status = "REVIEW_REQUIRED"
    elif cinv.eligible and not (p_liq and p_liq.current_investments_liquid):
        nd_extra.append("presentation_not_confirmed:current_investments_liquid")
        nd_status = "REVIEW_REQUIRED"
    elif debt_in is not None and cash.eligible and cinv.eligible and p_liq and p_liq.current_investments_liquid:
        nd_val = _decimal_add([debt_in, -cash.value, -cinv.value])
        nd_assump.append("negative_value_indicates_net_cash_position")
        nd_assump.append("includes_current_investments_confirmed_liquid")
    results.append(
        _make_result(
            metric_code="net_debt",
            category="leverage",
            formula="gross_debt_incl_leases - (cash_cash_equivalents + current_investments)",
            unit="money",
            basis=basis,
            start=None,
            end=end,
            balance_basis="as_of",
            inputs=[*debt_in_inputs, cash, cinv],
            val_index=val_index,
            rule_ids=("BS-001",),
            numerator=nd_val,
            status=nd_status,
            assumptions=nd_assump,
            extra_reasons=nd_extra,
            presentation=p_in or p_liq,
        )
    )
    return results


def _flow_ratios(
    fields, basis, start, end, val_index, presentations, balance_mode: BalanceMode
):
    results = []
    rev = _fetch(fields, basis, end, "revenue_operations", "denominator", start)
    cos = _fetch(fields, basis, end, "cost_of_sales", "numerator_deduction", start)
    emp = _fetch(fields, basis, end, "employee_expense", "numerator", start)
    da = _fetch(fields, basis, end, "depreciation_amortization", "ebitda_addback", start)
    fc = _fetch(fields, basis, end, "finance_costs", "interest_or_addback", start)
    pbt = _fetch(fields, basis, end, "profit_before_tax", "numerator", start)
    tax = _fetch(fields, basis, end, "tax_expense", "tax_total", start)
    ctax = _fetch(fields, basis, end, "current_tax", "tax_component", start)
    dtax = _fetch(fields, basis, end, "deferred_tax", "tax_component", start)
    pat = _fetch(fields, basis, end, "profit_after_tax", "numerator", start)
    p_own = _fetch(fields, basis, end, "profit_attributable_owners", "numerator", start)
    cfo = _fetch(fields, basis, end, "cash_flow_operations", "numerator", start)
    ipaid = _fetch(fields, basis, end, "interest_paid", "denominator", start)

    p_flow = _presentation_for(
        [rev, pbt, pat, fc, da, ctax, dtax, cfo, ipaid],
        presentations,
        basis,
        start,
        end,
    )

    # Profitability
    results.append(
        _make_result(
            metric_code="net_profit_margin",
            category="profitability",
            formula="profit_after_tax / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[pat, rev],
            val_index=val_index,
            rule_ids=("IS-001", "IS-004"),
            numerator=pat.value if pat.eligible else None,
            denominator=rev.value if rev.eligible else None,
            presentation=p_flow,
        )
    )
    results.append(
        _make_result(
            metric_code="pbt_margin",
            category="profitability",
            formula="profit_before_tax / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[pbt, rev],
            val_index=val_index,
            rule_ids=("IS-001", "IS-002"),
            numerator=pbt.value if pbt.eligible else None,
            denominator=rev.value if rev.eligible else None,
            presentation=p_flow,
        )
    )
    ebit_proxy = _decimal_add([pbt.value, fc.value]) if pbt.eligible and fc.eligible else None
    results.append(
        _make_result(
            metric_code="ebit_proxy_margin",
            category="profitability",
            formula="(profit_before_tax + finance_costs) / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[pbt, fc, rev],
            val_index=val_index,
            rule_ids=("IS-001", "IS-002"),
            is_proxy=True,
            numerator=ebit_proxy,
            denominator=rev.value if rev.eligible else None,
            assumptions=[EBIT_PROXY_ASSUMPTION],
            presentation=p_flow,
        )
    )

    ebitda_extra = []
    ebitda_status = None
    ebitda_proxy = None
    if not (p_flow and p_flow.da_finance_excluded_from_exceptional):
        ebitda_extra.append("presentation_not_confirmed:da_finance_excluded_from_exceptional")
        ebitda_status = "REVIEW_REQUIRED"
    elif pbt.eligible and fc.eligible and da.eligible:
        ebitda_proxy = _decimal_add([pbt.value, fc.value, da.value])
    results.append(
        _make_result(
            metric_code="ebitda_proxy_margin",
            category="profitability",
            formula="(profit_before_tax + finance_costs + depreciation_amortization) / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[pbt, fc, da, rev],
            val_index=val_index,
            rule_ids=("IS-001", "IS-002"),
            is_proxy=True,
            numerator=ebitda_proxy,
            denominator=rev.value if rev.eligible else None,
            status=ebitda_status,
            assumptions=[EBITDA_PROXY_ASSUMPTION],
            extra_reasons=ebitda_extra,
            presentation=p_flow,
        )
    )

    gross_num = _decimal_add([rev.value, -cos.value]) if rev.eligible and cos.eligible else None
    results.append(
        _make_result(
            metric_code="gross_margin",
            category="profitability",
            formula="(revenue_operations - cost_of_sales) / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[rev, cos],
            val_index=val_index,
            rule_ids=("IS-001",),
            numerator=gross_num,
            denominator=rev.value if rev.eligible else None,
            presentation=p_flow,
        )
    )

    results.append(
        _make_result(
            metric_code="employee_cost_ratio",
            category="profitability",
            formula="employee_expense / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[emp, rev],
            val_index=val_index,
            rule_ids=("IS-001",),
            numerator=emp.value if emp.eligible else None,
            denominator=rev.value if rev.eligible else None,
            assumptions=[
                "interpret_with_historical_and_peer_context_not_standalone_risk"
            ],
            presentation=p_flow,
        )
    )

    # Effective tax rate
    if tax.field.status != "insufficient_data":
        etr_inputs = [tax, pbt]
        etr_num = tax.value if tax.eligible else None
        etr_formula = "tax_expense / profit_before_tax"
        etr_extra = []
        etr_status = None
        etr_assump = []
    else:
        etr_inputs = [ctax, dtax, pbt]
        etr_extra = []
        etr_status = None
        etr_assump = ["tax_expense_summed_from_current_and_deferred_tax"]
        etr_formula = "(current_tax + deferred_tax) / profit_before_tax"
        if not (p_flow and p_flow.tax_components_complete):
            etr_extra.append("presentation_not_confirmed:tax_components_complete")
            etr_status = "REVIEW_REQUIRED"
            etr_num = None
        elif ctax.eligible and dtax.eligible:
            etr_num = _decimal_add([ctax.value, dtax.value])
        else:
            etr_num = None
    results.append(
        _make_result(
            metric_code="effective_tax_rate",
            category="profitability",
            formula=etr_formula,
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=etr_inputs,
            val_index=val_index,
            rule_ids=("IS-003", "IS-004"),
            numerator=etr_num,
            denominator=pbt.value if pbt.eligible else None,
            status=etr_status,
            assumptions=etr_assump,
            extra_reasons=etr_extra,
            presentation=p_flow,
            denominator_rule="positive",
        )
    )

    # Return ratios & Asset turnover (average balance default)
    avg_ta, avg_ta_inputs, ta_mode, ta_assump, ta_reasons = _avg_balance(
        fields, basis, start, end, "total_assets", balance_mode
    )
    results.append(
        _make_result(
            metric_code="roa",
            category="profitability",
            formula=f"profit_after_tax / {'avg' if ta_mode == 'average_balance' else 'ending'}(total_assets)",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis=ta_mode,
            inputs=[pat, *avg_ta_inputs],
            val_index=val_index,
            rule_ids=("BS-001", "BS-002", "IS-004"),
            numerator=pat.value if pat.eligible else None,
            denominator=avg_ta,
            assumptions=ta_assump,
            extra_reasons=ta_reasons,
            presentation=p_flow,
            denominator_rule="positive",
            allow_mixed_documents=(ta_mode == "average_balance"),
        )
    )

    avg_eq, avg_eq_inputs, eq_mode, eq_assump, eq_reasons = _avg_balance(
        fields, basis, start, end, "total_equity", balance_mode
    )
    results.append(
        _make_result(
            metric_code="roe_total_equity",
            category="profitability",
            formula=f"profit_after_tax / {'avg' if eq_mode == 'average_balance' else 'ending'}(total_equity)",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis=eq_mode,
            inputs=[pat, *avg_eq_inputs],
            val_index=val_index,
            rule_ids=("BS-001", "IS-004"),
            numerator=pat.value if pat.eligible else None,
            denominator=avg_eq,
            assumptions=[TOTAL_EQUITY_ROE_ASSUMPTION, *eq_assump],
            extra_reasons=eq_reasons,
            presentation=p_flow,
            denominator_rule="positive",
            allow_mixed_documents=(eq_mode == "average_balance"),
        )
    )

    avg_peq, avg_peq_inputs, peq_mode, peq_assump, peq_reasons = _avg_balance(
        fields, basis, start, end, "equity_attributable_owners", balance_mode
    )
    results.append(
        _make_result(
            metric_code="roe_parent",
            category="profitability",
            formula=f"profit_attributable_owners / {'avg' if peq_mode == 'average_balance' else 'ending'}(equity_attributable_owners)",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            balance_basis=peq_mode,
            inputs=[p_own, *avg_peq_inputs],
            val_index=val_index,
            rule_ids=("BS-004", "IS-005"),
            numerator=p_own.value if p_own.eligible else None,
            denominator=avg_peq,
            assumptions=peq_assump,
            extra_reasons=peq_reasons,
            presentation=p_flow,
            denominator_rule="positive",
            allow_mixed_documents=(peq_mode == "average_balance"),
        )
    )

    # Coverage
    results.append(
        _make_result(
            metric_code="interest_coverage_proxy",
            category="coverage",
            formula="(profit_before_tax + finance_costs) / finance_costs",
            unit="multiple",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[pbt, fc],
            val_index=val_index,
            rule_ids=("IS-002",),
            is_proxy=True,
            numerator=ebit_proxy,
            denominator=fc.value if fc.eligible else None,
            assumptions=[EBIT_PROXY_ASSUMPTION, INTEREST_COVERAGE_PROXY_ASSUMPTION],
            presentation=p_flow,
            denominator_rule="positive",
        )
    )

    cfo_int_extra = []
    cfo_int_status = None
    cfo_int_denom = None
    if ipaid.eligible and not (p_flow and p_flow.interest_paid_sign):
        cfo_int_extra.append("presentation_not_confirmed:interest_paid_sign")
        cfo_int_status = "REVIEW_REQUIRED"
    elif ipaid.eligible and p_flow and p_flow.interest_paid_sign:
        cfo_int_denom = (
            -ipaid.value if p_flow.interest_paid_sign == "outflow_negative" else ipaid.value
        )
    results.append(
        _make_result(
            metric_code="cfo_to_cash_interest_paid",
            category="coverage",
            formula="cash_flow_operations / abs(interest_paid)",
            unit="multiple",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[cfo, ipaid],
            val_index=val_index,
            rule_ids=("CF-001",),
            numerator=cfo.value if cfo.eligible else None,
            denominator=cfo_int_denom,
            status=cfo_int_status,
            assumptions=[CFO_INTEREST_ASSUMPTION],
            extra_reasons=cfo_int_extra,
            presentation=p_flow,
            denominator_rule="positive",
        )
    )

    debt_in, debt_in_inputs, debt_in_assump, debt_in_reasons, p_debt = _resolve_gross_debt(
        fields, basis, end, presentations, include_leases=True
    )
    de_extra = [*debt_in_reasons, *ebitda_extra]
    de_status = (
        "REVIEW_REQUIRED"
        if any(r.startswith("presentation_not_confirmed") for r in de_extra)
        else None
    )
    results.append(
        _make_result(
            metric_code="debt_to_ebitda_proxy",
            category="coverage",
            formula="gross_debt_incl_leases / (profit_before_tax + finance_costs + depreciation_amortization)",
            unit="multiple",
            basis=basis,
            start=start,
            end=end,
            balance_basis="flow",
            inputs=[*debt_in_inputs, pbt, fc, da],
            val_index=val_index,
            rule_ids=("BS-001", "IS-002"),
            is_proxy=True,
            numerator=debt_in,
            denominator=ebitda_proxy,
            status=de_status,
            assumptions=[EBITDA_PROXY_ASSUMPTION, *debt_in_assump],
            extra_reasons=de_extra,
            presentation=p_flow or p_debt,
            denominator_rule="positive",
        )
    )

    # Efficiency
    results.append(
        _make_result(
            metric_code="asset_turnover",
            category="efficiency",
            formula=f"revenue_operations / {'avg' if ta_mode == 'average_balance' else 'ending'}(total_assets)",
            unit="multiple",
            basis=basis,
            start=start,
            end=end,
            balance_basis=ta_mode,
            inputs=[rev, *avg_ta_inputs],
            val_index=val_index,
            rule_ids=("BS-001", "IS-001"),
            numerator=rev.value if rev.eligible else None,
            denominator=avg_ta,
            assumptions=ta_assump,
            extra_reasons=ta_reasons,
            presentation=p_flow,
            denominator_rule="positive",
            allow_mixed_documents=(ta_mode == "average_balance"),
        )
    )
    return results


def compute_ratios(
    fields,
    validations=(),
    presentations=(),
    balance_mode: BalanceMode = "average_balance",
):
    """Compute Stage 3C ratios read-only across all observed bases and periods."""
    val_index = _index_validations(validations)
    contexts = {(k.basis, k.end) for k in fields}
    results = []
    for basis, end in sorted(
        contexts, key=lambda item: (item[0].model_dump_json(), item[1])
    ):
        results.extend(_balance_ratios(fields, basis, end, val_index, presentations))
        starts = {
            k.start
            for k in fields
            if k.basis == basis
            and k.end == end
            and k.start is not None
        }
        for start in sorted(starts):
            results.extend(
                _flow_ratios(
                    fields, basis, start, end, val_index, presentations, balance_mode
                )
            )
    return results
