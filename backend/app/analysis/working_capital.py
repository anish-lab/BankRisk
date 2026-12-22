"""Deterministic, read-only Stage 3D working capital and cash flow analysis."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext
from typing import Literal

from backend.app.analysis.ratios import BalanceMode, _decimal_add, _decimal_div
from backend.app.analysis.validation import field_key, get_field, selected_evidence
from backend.app.schemas.working_capital import (
    AnalysisInput,
    WorkingCapitalPresentation,
    WorkingCapitalResult,
)

EBITDA_PROXY_ASSUMPTION = (
    "ebitda_proxy = profit_before_tax + finance_costs + depreciation_amortization; "
    "proxy metric rather than reported GAAP/Ind AS EBITDA"
)
CONTRACT_BALANCES_NOTE = (
    "contract_assets_and_liabilities_not_in_catalog_pending_reliable_extraction"
)

CASH_FLOW_PATTERNS = {
    ("+", "-", "-"): "operating_self_funded_reinvesting_and_returning",
    ("+", "-", "+"): "operating_and_external_financing_investing",
    ("+", "+", "-"): "operating_and_divesting_repaying",
    ("+", "+", "+"): "cash_accumulating_all_sources",
    ("-", "-", "+"): "externally_funded_investment_and_operations",
    ("-", "+", "+"): "divesting_and_externally_funded_operations",
    ("-", "+", "-"): "divesting_to_fund_operations_and_repayments",
    ("-", "-", "-"): "cash_depleting_all_uses",
}


@dataclass(frozen=True)
class _Input:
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

    def to_contract(self) -> AnalysisInput:
        ev = self.evidence
        source_status: Literal["reference_matched", "provisional", "unavailable"]
        if ev is None:
            source_status = "unavailable"
        elif ev.source_check == "matched":
            source_status = "reference_matched"
        else:
            source_status = "provisional"
        return AnalysisInput(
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


def _fetch(fields, basis, end, code, role, start=None) -> _Input:
    key = field_key(basis, end, code, start)
    field = get_field(fields, key)
    return _Input(code=code, role=role, field=field, evidence=selected_evidence(field))


def _decimal_mul(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = max(40, abs(a.adjusted()) + abs(b.adjusted()) + 30)
        return a * b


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


def _presentation_for(inputs, presentations, basis, start, end):
    hashes = {i.evidence.document_sha256 for i in inputs if i.eligible}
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


def _input_state(inputs):
    reasons = []
    has_review = False
    has_missing = False
    for inp in inputs:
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


def _avg(fields, basis, start, end, code: str, balance_mode: BalanceMode):
    closing = _fetch(fields, basis, end, code, f"{code}_closing")
    if balance_mode == "ending_balance":
        return (
            closing.value if closing.eligible else None,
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
        avg = _decimal_div(_decimal_add([opening.value, closing.value]), Decimal(2))
        return avg, inputs, "average_balance", [], []
    reasons = []
    if not opening.eligible and opening.field.status == "insufficient_data":
        reasons.append(f"prior_balance_missing:{code}@{prior_end}")
    return None, inputs, "average_balance", [], reasons


def _sign_char(val: Decimal) -> str:
    if val > 0:
        return "+"
    if val < 0:
        return "-"
    return "0"


def _outflow_magnitude(val: Decimal, sign_convention: str) -> Decimal:
    return -val if sign_convention == "outflow_negative" else val


def _make_result(
    *,
    metric_code: str,
    group: str,
    formula: str,
    unit: str,
    basis,
    start,
    end,
    period_days: int | None,
    balance_basis: str,
    inputs: list[_Input],
    val_index,
    rule_ids: tuple[str, ...],
    is_proxy: bool = False,
    numerator: Decimal | None = None,
    denominator: Decimal | None = None,
    value: Decimal | None = None,
    pattern_label: str | None = None,
    status: str | None = None,
    assumptions: list[str] | None = None,
    extra_reasons: list[str] | None = None,
    presentation: WorkingCapitalPresentation | None = None,
    denominator_rule: Literal["nonzero", "positive"] = "nonzero",
    scale_by_days: bool = False,
    allow_mixed_documents: bool = False,
) -> WorkingCapitalResult:
    assumptions = list(assumptions or ())
    reasons = list(extra_reasons or ())
    val_ids, val_statuses = _validation_links(val_index, rule_ids, basis, start, end)

    has_val_fail = any(s == "FAIL" for s in val_statuses.values())
    for rid, s in val_statuses.items():
        if s == "FAIL":
            reasons.append(f"validation_failed:{rid}")

    has_review, has_missing, inp_reasons = _input_state(inputs)
    reasons.extend(inp_reasons)

    if not allow_mixed_documents:
        doc_hashes = {i.evidence.document_sha256 for i in inputs if i.eligible}
        if len(doc_hashes) > 1:
            has_review = True
            reasons.append("mixed_document_presentations")

    if basis.standard is None:
        assumptions.append("accounting_standard_unconfirmed")

    if status is None:
        if has_val_fail or has_review:
            status = "REVIEW_REQUIRED"
        elif unit == "pattern":
            if pattern_label is None or has_missing:
                status = "INSUFFICIENT_DATA"
            else:
                status = "COMPUTED"
        elif has_missing or numerator is None or (
            unit not in ("money",) and denominator is None
        ):
            status = "INSUFFICIENT_DATA"
        elif unit == "money":
            value = numerator
            status = "COMPUTED"
        elif denominator == 0:
            status = "NOT_APPLICABLE"
            reasons.append("zero_denominator")
        elif denominator_rule == "positive" and denominator < 0:
            status = "NOT_APPLICABLE"
            reasons.append("negative_denominator")
        else:
            value = (
                _decimal_div(_decimal_mul(numerator, Decimal(period_days)), denominator)
                if scale_by_days and period_days is not None
                else _decimal_div(numerator, denominator)
            )
            status = "COMPUTED"
    elif status == "COMPUTED" and (has_val_fail or has_review):
        status = "REVIEW_REQUIRED"
        value = None
        pattern_label = None

    if status == "COMPUTED":
        all_matched = bool(inputs) and all(
            i.eligible and i.evidence.source_check == "matched" for i in inputs
        )
        all_rules_passed = bool(val_statuses) and all(
            s == "PASS" for s in val_statuses.values()
        )
        if all_matched and all_rules_passed:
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
        pattern_label = None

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
            str(period_days or ""),
            balance_basis,
            *(ic.model_dump_json() for ic in input_contracts),
            ",".join(val_ids),
            presentation.model_dump_json() if presentation else "",
        ]
    )
    return WorkingCapitalResult(
        metric_id=hashlib.sha256(identity.encode()).hexdigest(),
        metric_code=metric_code,
        group=group,
        formula=formula,
        unit=unit,
        basis=basis,
        start=start,
        end=end,
        period_days=period_days,
        is_proxy=is_proxy,
        value=value,
        pattern_label=pattern_label,
        numerator=numerator,
        denominator=denominator if unit not in ("money", "pattern") else None,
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


def _balance_wc(fields, basis, end, val_index, presentations):
    ca = _fetch(fields, basis, end, "total_current_assets", "minuend")
    cl = _fetch(fields, basis, end, "total_current_liabilities", "subtrahend")
    ar = _fetch(fields, basis, end, "trade_receivables", "component")
    inv = _fetch(fields, basis, end, "inventories", "component")
    ap = _fetch(fields, basis, end, "trade_payables", "deduction")
    p = _presentation_for([ca, cl, ar, inv, ap], presentations, basis, None, end)

    nwc = _decimal_add([ca.value, -cl.value]) if ca.eligible and cl.eligible else None
    results = [
        _make_result(
            metric_code="net_working_capital",
            group="working_capital",
            formula="total_current_assets - total_current_liabilities",
            unit="money",
            basis=basis,
            start=None,
            end=end,
            period_days=None,
            balance_basis="as_of",
            inputs=[ca, cl],
            val_index=val_index,
            rule_ids=("BS-002", "BS-003"),
            numerator=nwc,
            presentation=p,
        )
    ]

    owc_assumptions = [CONTRACT_BALANCES_NOTE]
    if inv.eligible:
        owc = (
            _decimal_add([ar.value, inv.value, -ap.value])
            if ar.eligible and ap.eligible
            else None
        )
        owc_inputs = [ar, inv, ap]
        owc_formula = "trade_receivables + inventories - trade_payables"
    elif inv.field.status == "insufficient_data" and p and p.inventories_zero_confirmed:
        owc = _decimal_add([ar.value, -ap.value]) if ar.eligible and ap.eligible else None
        owc_inputs = [ar, ap]
        owc_formula = "trade_receivables + 0[confirmed] - trade_payables"
        owc_assumptions.append("inventories_confirmed_zero_by_presentation")
    else:
        owc = None
        owc_inputs = [ar, inv, ap]
        owc_formula = "trade_receivables + inventories - trade_payables"

    results.append(
        _make_result(
            metric_code="operating_working_capital",
            group="working_capital",
            formula=owc_formula,
            unit="money",
            basis=basis,
            start=None,
            end=end,
            period_days=None,
            balance_basis="as_of",
            inputs=owc_inputs,
            val_index=val_index,
            rule_ids=("BS-002", "BS-003"),
            numerator=owc,
            assumptions=owc_assumptions,
            presentation=p,
        )
    )
    return results


def _flow_wc_and_cf(
    fields, basis, start, end, val_index, presentations, balance_mode: BalanceMode
):
    period_days = (end - start).days + 1
    results = []

    rev = _fetch(fields, basis, end, "revenue_operations", "denominator", start)
    cos = _fetch(fields, basis, end, "cost_of_sales", "denominator", start)
    pat = _fetch(fields, basis, end, "profit_after_tax", "numerator", start)
    pbt = _fetch(fields, basis, end, "profit_before_tax", "ebitda_component", start)
    fc = _fetch(fields, basis, end, "finance_costs", "ebitda_component", start)
    da = _fetch(fields, basis, end, "depreciation_amortization", "denominator", start)
    cfo = _fetch(fields, basis, end, "cash_flow_operations", "cfo", start)
    cfi = _fetch(fields, basis, end, "cash_flow_investing", "cfi", start)
    cff = _fetch(fields, basis, end, "cash_flow_financing", "cff", start)
    capex = _fetch(fields, basis, end, "capital_expenditure", "capex", start)
    divs = _fetch(fields, basis, end, "dividends_paid", "dividends", start)

    p = _presentation_for(
        [rev, pat, pbt, fc, da, cfo, cfi, cff, capex, divs],
        presentations,
        basis,
        start,
        end,
    )

    # NWC / Revenue
    ca_c = _fetch(fields, basis, end, "total_current_assets", "ca_closing")
    cl_c = _fetch(fields, basis, end, "total_current_liabilities", "cl_closing")
    if balance_mode == "ending_balance":
        nwc_val = (
            _decimal_add([ca_c.value, -cl_c.value])
            if ca_c.eligible and cl_c.eligible
            else None
        )
        nwc_inputs = [ca_c, cl_c, rev]
        nwc_mode = "ending_balance"
        nwc_assump = ["ending_balance_used_instead_of_average"]
        nwc_reasons = []
    else:
        prior_end = start - timedelta(days=1)
        ca_o = _fetch(fields, basis, prior_end, "total_current_assets", "ca_opening")
        cl_o = _fetch(
            fields, basis, prior_end, "total_current_liabilities", "cl_opening"
        )
        nwc_inputs = [ca_o, cl_o, ca_c, cl_c, rev]
        nwc_mode = "average_balance"
        nwc_assump = []
        nwc_reasons = []
        if ca_o.eligible and cl_o.eligible and ca_c.eligible and cl_c.eligible:
            nwc_o = _decimal_add([ca_o.value, -cl_o.value])
            nwc_c = _decimal_add([ca_c.value, -cl_c.value])
            nwc_val = _decimal_div(_decimal_add([nwc_o, nwc_c]), Decimal(2))
        else:
            nwc_val = None
            if not ca_o.eligible and ca_o.field.status == "insufficient_data":
                nwc_reasons.append(
                    f"prior_balance_missing:total_current_assets@{prior_end}"
                )
            if not cl_o.eligible and cl_o.field.status == "insufficient_data":
                nwc_reasons.append(
                    f"prior_balance_missing:total_current_liabilities@{prior_end}"
                )

    results.append(
        _make_result(
            metric_code="nwc_to_revenue",
            group="working_capital",
            formula=f"{'avg' if nwc_mode == 'average_balance' else 'ending'}(net_working_capital) / revenue_operations",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis=nwc_mode,
            inputs=nwc_inputs,
            val_index=val_index,
            rule_ids=("BS-002", "BS-003", "IS-001"),
            numerator=nwc_val,
            denominator=rev.value if rev.eligible else None,
            assumptions=nwc_assump,
            extra_reasons=nwc_reasons,
            presentation=p,
            denominator_rule="positive",
            allow_mixed_documents=(nwc_mode == "average_balance"),
        )
    )

    # DSO, DIO, DPO, CCC
    avg_ar, ar_in, ar_mode, ar_assump, ar_rsn = _avg(
        fields, basis, start, end, "trade_receivables", balance_mode
    )
    dso_res = _make_result(
        metric_code="dso",
        group="working_capital",
        formula=f"({'avg' if ar_mode == 'average_balance' else 'ending'}(trade_receivables) / revenue_operations) * period_days",
        unit="days",
        basis=basis,
        start=start,
        end=end,
        period_days=period_days,
        balance_basis=ar_mode,
        inputs=[*ar_in, rev],
        val_index=val_index,
        rule_ids=("IS-001",),
        numerator=avg_ar,
        denominator=rev.value if rev.eligible else None,
        assumptions=[*ar_assump, CONTRACT_BALANCES_NOTE],
        extra_reasons=ar_rsn,
        presentation=p,
        denominator_rule="positive",
        scale_by_days=True,
        allow_mixed_documents=(ar_mode == "average_balance"),
    )
    results.append(dso_res)

    avg_inv, inv_in, inv_mode, inv_assump, inv_rsn = _avg(
        fields, basis, start, end, "inventories", balance_mode
    )
    dio_res = _make_result(
        metric_code="dio",
        group="working_capital",
        formula=f"({'avg' if inv_mode == 'average_balance' else 'ending'}(inventories) / cost_of_sales) * period_days",
        unit="days",
        basis=basis,
        start=start,
        end=end,
        period_days=period_days,
        balance_basis=inv_mode,
        inputs=[*inv_in, cos],
        val_index=val_index,
        rule_ids=(),
        numerator=avg_inv,
        denominator=cos.value if cos.eligible else None,
        assumptions=inv_assump,
        extra_reasons=inv_rsn,
        presentation=p,
        denominator_rule="positive",
        scale_by_days=True,
        allow_mixed_documents=(inv_mode == "average_balance"),
    )
    results.append(dio_res)

    avg_ap, ap_in, ap_mode, ap_assump, ap_rsn = _avg(
        fields, basis, start, end, "trade_payables", balance_mode
    )
    dpo_res = _make_result(
        metric_code="dpo",
        group="working_capital",
        formula=f"({'avg' if ap_mode == 'average_balance' else 'ending'}(trade_payables) / cost_of_sales) * period_days",
        unit="days",
        basis=basis,
        start=start,
        end=end,
        period_days=period_days,
        balance_basis=ap_mode,
        inputs=[*ap_in, cos],
        val_index=val_index,
        rule_ids=(),
        numerator=avg_ap,
        denominator=cos.value if cos.eligible else None,
        assumptions=ap_assump,
        extra_reasons=ap_rsn,
        presentation=p,
        denominator_rule="positive",
        scale_by_days=True,
        allow_mixed_documents=(ap_mode == "average_balance"),
    )
    results.append(dpo_res)

    # CCC strictly requires all 3 components
    ccc_parts = [dso_res, dio_res, dpo_res]
    ccc_reasons = []
    if all(x.status == "COMPUTED" for x in ccc_parts):
        ccc_val = _decimal_add([dso_res.value, dio_res.value, -dpo_res.value])
        ccc_status = "COMPUTED"
    elif any(x.status == "REVIEW_REQUIRED" for x in ccc_parts):
        ccc_val = None
        ccc_status = "REVIEW_REQUIRED"
        ccc_reasons.append("component_review_required")
    else:
        ccc_val = None
        ccc_status = "INSUFFICIENT_DATA"
        ccc_reasons.extend(
            f"{x.metric_code}:{x.status}" for x in ccc_parts if x.status != "COMPUTED"
        )
    ccc_inputs = list({i.code: i for x in ccc_parts for i in (rev, cos)}.values())
    results.append(
        _make_result(
            metric_code="cash_conversion_cycle",
            group="working_capital",
            formula="dso + dio - dpo",
            unit="days",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis=ar_mode,
            inputs=[*ar_in, *inv_in, *ap_in, *ccc_inputs],
            val_index=val_index,
            rule_ids=("IS-001",),
            numerator=ccc_val,
            value=ccc_val,
            status=ccc_status,
            assumptions=[CONTRACT_BALANCES_NOTE],
            extra_reasons=ccc_reasons,
            presentation=p,
            allow_mixed_documents=(ar_mode == "average_balance"),
        )
    )

    # Cash Flow: FCF & FCF margin
    fcf_extra = []
    fcf_status = None
    capex_mag = None
    fcf_val = None
    if capex.eligible:
        if not (p and p.capital_expenditure_sign):
            fcf_extra.append("presentation_not_confirmed:capital_expenditure_sign")
            fcf_status = "REVIEW_REQUIRED"
        else:
            capex_mag = _outflow_magnitude(capex.value, p.capital_expenditure_sign)
            if cfo.eligible:
                fcf_val = _decimal_add([cfo.value, -capex_mag])

    fcf_res = _make_result(
        metric_code="free_cash_flow",
        group="cash_flow",
        formula="cash_flow_operations - capex_outflow",
        unit="money",
        basis=basis,
        start=start,
        end=end,
        period_days=period_days,
        balance_basis="flow",
        inputs=[cfo, capex],
        val_index=val_index,
        rule_ids=("CF-001",),
        numerator=fcf_val,
        status=fcf_status,
        extra_reasons=fcf_extra,
        presentation=p,
    )
    results.append(fcf_res)

    results.append(
        _make_result(
            metric_code="fcf_margin",
            group="cash_flow",
            formula="free_cash_flow / revenue_operations",
            unit="percent",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[cfo, capex, rev],
            val_index=val_index,
            rule_ids=("CF-001", "IS-001"),
            numerator=fcf_val,
            denominator=rev.value if rev.eligible else None,
            status=fcf_status if fcf_status == "REVIEW_REQUIRED" else None,
            extra_reasons=fcf_extra,
            presentation=p,
        )
    )

    # CFO / PAT
    results.append(
        _make_result(
            metric_code="cfo_to_pat",
            group="cash_flow",
            formula="cash_flow_operations / profit_after_tax",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[cfo, pat],
            val_index=val_index,
            rule_ids=("CF-001", "IS-004"),
            numerator=cfo.value if cfo.eligible else None,
            denominator=pat.value if pat.eligible else None,
            presentation=p,
            denominator_rule="positive",
        )
    )

    # CFO / EBITDA proxy
    ebitda_extra = []
    ebitda_status = None
    ebitda_proxy = None
    if not (p and p.da_finance_excluded_from_exceptional):
        ebitda_extra.append(
            "presentation_not_confirmed:da_finance_excluded_from_exceptional"
        )
        ebitda_status = "REVIEW_REQUIRED"
    elif pbt.eligible and fc.eligible and da.eligible:
        ebitda_proxy = _decimal_add([pbt.value, fc.value, da.value])

    results.append(
        _make_result(
            metric_code="cfo_to_ebitda_proxy",
            group="cash_flow",
            formula="cash_flow_operations / (profit_before_tax + finance_costs + depreciation_amortization)",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[cfo, pbt, fc, da],
            val_index=val_index,
            rule_ids=("CF-001", "IS-002"),
            is_proxy=True,
            numerator=cfo.value if cfo.eligible else None,
            denominator=ebitda_proxy,
            status=ebitda_status,
            assumptions=[EBITDA_PROXY_ASSUMPTION],
            extra_reasons=ebitda_extra,
            presentation=p,
            denominator_rule="positive",
        )
    )

    # Capex / D&A
    results.append(
        _make_result(
            metric_code="capex_to_da",
            group="cash_flow",
            formula="capex_outflow / depreciation_amortization",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[capex, da],
            val_index=val_index,
            rule_ids=("CF-001",),
            numerator=capex_mag,
            denominator=da.value if da.eligible else None,
            status=fcf_status if fcf_status == "REVIEW_REQUIRED" else None,
            extra_reasons=fcf_extra,
            presentation=p,
            denominator_rule="positive",
        )
    )

    # Accruals / avg total assets
    avg_ta, ta_in, ta_mode, ta_assump, ta_rsn = _avg(
        fields, basis, start, end, "total_assets", balance_mode
    )
    accruals = (
        _decimal_add([pat.value, -cfo.value]) if pat.eligible and cfo.eligible else None
    )
    results.append(
        _make_result(
            metric_code="accruals_to_assets",
            group="cash_flow",
            formula=f"(profit_after_tax - cash_flow_operations) / {'avg' if ta_mode == 'average_balance' else 'ending'}(total_assets)",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis=ta_mode,
            inputs=[pat, cfo, *ta_in],
            val_index=val_index,
            rule_ids=("BS-001", "CF-001", "IS-004"),
            numerator=accruals,
            denominator=avg_ta,
            assumptions=[
                "positive_accruals_mean_earnings_exceed_operating_cash_flow",
                *ta_assump,
            ],
            extra_reasons=ta_rsn,
            presentation=p,
            denominator_rule="positive",
            allow_mixed_documents=(ta_mode == "average_balance"),
        )
    )

    # Dividend payout (cash) vs CFO and FCF
    div_extra = []
    div_status = None
    div_mag = None
    if divs.eligible:
        if not (p and p.dividends_paid_sign):
            div_extra.append("presentation_not_confirmed:dividends_paid_sign")
            div_status = "REVIEW_REQUIRED"
        else:
            div_mag = _outflow_magnitude(divs.value, p.dividends_paid_sign)

    results.append(
        _make_result(
            metric_code="dividend_payout_to_cfo",
            group="cash_flow",
            formula="dividend_outflow / cash_flow_operations",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[divs, cfo],
            val_index=val_index,
            rule_ids=("CF-001",),
            numerator=div_mag,
            denominator=cfo.value if cfo.eligible else None,
            status=div_status,
            extra_reasons=div_extra,
            presentation=p,
            denominator_rule="positive",
        )
    )

    div_fcf_extra = [*div_extra, *fcf_extra]
    div_fcf_status = (
        "REVIEW_REQUIRED"
        if any(r.startswith("presentation_not_confirmed") for r in div_fcf_extra)
        else None
    )
    results.append(
        _make_result(
            metric_code="dividend_payout_to_fcf",
            group="cash_flow",
            formula="dividend_outflow / free_cash_flow",
            unit="ratio",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[divs, cfo, capex],
            val_index=val_index,
            rule_ids=("CF-001",),
            numerator=div_mag,
            denominator=fcf_val,
            status=div_fcf_status,
            extra_reasons=div_fcf_extra,
            presentation=p,
            denominator_rule="positive",
        )
    )

    # Cash flow pattern (descriptive classification only)
    pat_label = None
    if cfo.eligible and cfi.eligible and cff.eligible:
        signs = (_sign_char(cfo.value), _sign_char(cfi.value), _sign_char(cff.value))
        desc = CASH_FLOW_PATTERNS.get(signs, "zero_component_present")
        pat_label = f"({', '.join(signs)}) {desc}"
    results.append(
        _make_result(
            metric_code="cash_flow_pattern",
            group="cash_flow",
            formula="sign(cash_flow_operations, cash_flow_investing, cash_flow_financing)",
            unit="pattern",
            basis=basis,
            start=start,
            end=end,
            period_days=period_days,
            balance_basis="flow",
            inputs=[cfo, cfi, cff],
            val_index=val_index,
            rule_ids=("CF-001",),
            pattern_label=pat_label,
            assumptions=["descriptive_classification_only_not_a_credit_score"],
            presentation=p,
        )
    )

    return results


def analyze_working_capital(
    fields,
    validations=(),
    presentations=(),
    balance_mode: BalanceMode = "average_balance",
):
    """Run Stage 3D working capital and cash flow analysis read-only."""
    val_index = _index_validations(validations)
    contexts = {(k.basis, k.end) for k in fields}
    results = []
    for basis, end in sorted(
        contexts, key=lambda item: (item[0].model_dump_json(), item[1])
    ):
        results.extend(_balance_wc(fields, basis, end, val_index, presentations))
        starts = {
            k.start for k in fields if k.basis == basis and k.end == end and k.start
        }
        for start in sorted(starts):
            results.extend(
                _flow_wc_and_cf(
                    fields, basis, start, end, val_index, presentations, balance_mode
                )
            )
    return results
