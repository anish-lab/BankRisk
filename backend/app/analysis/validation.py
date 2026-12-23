"""Independent, non-mutating accounting checks over reported source observations."""

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext

from backend.app.analysis.preparation import is_usable, resolve
from backend.app.extraction import SCALE, number
from backend.app.schemas.analysis import FieldKey
from backend.app.schemas.catalog import CATALOG, StatementType
from backend.app.schemas.validation import (
    ValidationInput,
    ValidationResult,
)


@dataclass(frozen=True)
class Rule:
    code: str
    target: FieldKey
    terms: tuple[tuple[FieldKey, int], ...]
    presentation_requirements: tuple[str, ...] = ()
    allow_prior: bool = False
    review_reason: str | None = None


def field_key(basis, end, code, start=None):
    statement = CATALOG[code].statement
    return FieldKey(
        basis=basis,
        statement=statement,
        code=code,
        end=end,
        start=None if statement == StatementType.BALANCE else start,
    )


def selected_evidence(field):
    if field.status != "provisional" or field.value is None or not field.selected_id:
        return None
    selected = [e for e in field.evidence if e.observation_id == field.selected_id]
    if not selected:
        return None
    evidence = selected[0]
    if (
        any(e != evidence for e in selected)
        or not is_usable(evidence)
        or evidence.source_check == "mismatch"
        or evidence.normalized_value != field.value
        or evidence.unit not in SCALE
    ):
        return None
    raw = evidence.reported_value if evidence.correction else number(evidence.raw_text)
    if raw is None or raw != evidence.reported_value:
        return None
    with localcontext() as ctx:
        ctx.prec = max(32, len(raw.as_tuple().digits) + 12)
        if raw * SCALE[evidence.unit] != field.value:
            return None
    return evidence


def precision_bound(evidence):
    """Half the last displayed digit converted to normalized currency units."""
    raw = evidence.reported_value if evidence.correction else number(evidence.raw_text)
    with localcontext() as ctx:
        ctx.prec = max(32, len(raw.as_tuple().digits) + 12)
        return Decimal(5).scaleb(raw.as_tuple().exponent - 1) * SCALE[evidence.unit]


def get_field(fields, key):
    field = fields.get(key)
    return field if field is not None else resolve(key, ())


def presentation_for(fields, keys, presentations):
    """Only a single reviewed report presentation can authorize a bridge."""
    known = [selected_evidence(get_field(fields, k)) for k in keys]
    hashes = {e.document_sha256 for e in known if e}
    if len(hashes) != 1:
        return None
    anchor = keys[0]
    matches = [
        p
        for p in presentations
        if p.document_sha256 in hashes
        and p.basis == anchor.basis
        and p.end == anchor.end
        and (anchor.start is None or anchor.start == p.start)
    ]
    return matches[0] if len(matches) == 1 else None


def formula_text(rule):
    parts = []
    for key, coefficient in rule.terms:
        term = f"{key.code}[{key.end}]"
        if coefficient not in (-1, 1):
            term = f"{abs(coefficient)} * {term}"
        parts.append((" - " if coefficient < 0 else " + ") + term)
    return (
        f"{rule.target.code}[{rule.target.end}] = {''.join(parts).removeprefix(' + ')}"
    )


def evaluate(fields, rule, presentations=()):
    """Never use a reconciliation residual or another validation as an input."""
    keys = (rule.target, *(k for k, _ in rule.terms))
    if (
        not rule.terms
        or len(set(keys)) != len(keys)
        or any(c == 0 for _, c in rule.terms)
    ):
        raise ValueError("Circular, repeated or empty equation operands")
    if len({k.basis for k in keys}) != 1:
        raise ValueError("Incompatible reporting basis")
    allowed_ends = {rule.target.end}
    if rule.allow_prior and rule.target.start:
        allowed_ends.add(rule.target.start - timedelta(days=1))
    if any(k.end not in allowed_ends for k in keys):
        raise ValueError("Incompatible reporting dates")
    if len({k.start for k in keys if k.end == rule.target.end and k.start}) > 1:
        raise ValueError("Incompatible flow reporting periods")
    inputs = []
    selected = []
    for key, role, coefficient in [
        (rule.target, "actual", 1),
        *((k, "expected", c) for k, c in rule.terms),
    ]:
        field = get_field(fields, key)
        if field.key != key:
            raise ValueError("Prepared field key differs from requested key")
        evidence = selected_evidence(field)
        inputs.append(
            ValidationInput(
                role=role,
                coefficient=coefficient,
                field=field,
                source_eligible=evidence is not None,
                rounding_bound=precision_bound(evidence) if evidence else None,
            )
        )
        selected.append(evidence)
    ids = tuple(e.observation_id for e in selected if e)
    reasons = [rule.review_reason] if rule.review_reason else []
    if len(ids) != len(set(ids)):
        reasons.append("circular_or_reused_source_observation")
    unavailable = [i for i in inputs if not i.source_eligible]
    if any(
        i.field.status == "review_required"
        or (i.field.status == "provisional" and not i.source_eligible)
        for i in unavailable
    ):
        reasons.append("unresolved_or_nonindependent_input")
    if len({e.document_sha256 for e in selected if e}) > 1:
        reasons.append("mixed_document_presentations")
    presentation = presentation_for(fields, keys, presentations)
    if rule.presentation_requirements and not all(
        presentation and getattr(presentation, r, None)
        for r in rule.presentation_requirements
    ):
        # Missing input takes precedence over unknown applicability when no arithmetic is possible.
        if not unavailable:
            reasons.append("presentation_not_confirmed")
        else:
            reasons.append("presentation_not_confirmed_for_incomplete_check")
    actual = inputs[0].field.value if inputs[0].source_eligible else None
    expected = difference = tolerance = None
    outcome = None
    block_expected = bool(
        set(reasons) - {"presentation_not_confirmed_for_incomplete_check"}
    )
    if (
        not block_expected
        and (
            not rule.presentation_requirements
            or all(
                presentation and getattr(presentation, r, None)
                for r in rule.presentation_requirements
            )
        )
        and all(i.source_eligible for i in inputs[1:])
    ):
        amounts = [i.field.value for i in inputs if i.source_eligible]
        bounds = [i.rounding_bound for i in inputs if i.source_eligible]
        with localcontext() as ctx:
            # Preserve all significant digits during normalization, subtraction and tolerance.
            ctx.prec = max(
                32,
                max(v.adjusted() for v in amounts + bounds)
                - min(v.as_tuple().exponent for v in amounts + bounds)
                + 10,
            )
            expected = sum(
                (i.field.value * i.coefficient for i in inputs[1:]), Decimal(0)
            )
            if actual is not None:
                difference = actual - expected
                tolerance = sum(
                    (abs(i.coefficient) * i.rounding_bound for i in inputs), Decimal(0)
                )
                outcome = (
                    "exact"
                    if difference == 0
                    else (
                        "within_rounding"
                        if abs(difference) <= tolerance
                        else "outside_rounding"
                    )
                )
    if block_expected:
        status = "REVIEW_REQUIRED"
    elif unavailable:
        status = "INSUFFICIENT_DATA"
    elif outcome is None:
        status = "REVIEW_REQUIRED"
    else:
        status = "FAIL" if outcome == "outside_rounding" else "PASS"
    reasons.extend(
        f"{i.field.key.code}@{i.field.key.end}: {i.field.status}" for i in unavailable
    )
    source_status = (
        "reference_matched"
        if status in ("PASS", "FAIL")
        and all(e.source_check == "matched" for e in selected)
        else "provisional"
        if status in ("PASS", "FAIL")
        else "unavailable"
    )
    identity = "|".join(
        [
            rule.code,
            formula_text(rule),
            rule.target.model_dump_json(),
            *(i.field.model_dump_json() for i in inputs),
            presentation.model_dump_json() if presentation else "",
        ]
    )
    return ValidationResult(
        validation_id=hashlib.sha256(identity.encode()).hexdigest(),
        rule_id=rule.code,
        formula=formula_text(rule),
        target=rule.target,
        status=status,
        actual=actual,
        expected=expected,
        difference=difference,
        tolerance=tolerance,
        rounding_outcome=outcome,
        inputs=tuple(inputs),
        input_observation_ids=ids,
        reasons=tuple(reasons),
        presentation=presentation,
        source_data_status=source_status,
        actual_origin="manually_corrected"
        if selected[0] and selected[0].correction
        else "extracted",
    )


def balance_rules(fields, basis, end):
    def k(code):
        return field_key(basis, end, code)

    def make(code, actual, *terms, requires=()):
        return Rule(code, k(actual), tuple((k(t), 1) for t in terms), requires)

    liabilities = get_field(fields, k("total_liabilities"))
    terms = (
        ("total_current_liabilities", "total_non_current_liabilities")
        if liabilities.status == "insufficient_data"
        else ("total_liabilities",)
    )
    rules = [
        make("BS-001", "total_assets", *terms, "total_equity"),
        make(
            "BS-002", "total_assets", "total_current_assets", "total_non_current_assets"
        ),
        make(
            "BS-003",
            "total_liabilities",
            "total_current_liabilities",
            "total_non_current_liabilities",
        ),
        make("BS-005", "total_assets", "total_equity_liabilities"),
    ]
    if basis.scope == "consolidated":
        rules.append(
            make(
                "BS-004",
                "total_equity",
                "equity_attributable_owners",
                "non_controlling_interests",
            )
        )
        rules.append(
            make(
                "BS-006",
                "equity_attributable_owners",
                "equity_share_capital",
                "other_equity",
                requires=("equity_components_complete",),
            )
        )
        rules.append(
            make(
                "BS-007",
                "total_equity",
                "equity_share_capital",
                "other_equity",
                "non_controlling_interests",
                requires=("equity_components_complete",),
            )
        )
    else:
        rules.append(
            make(
                "BS-004",
                "total_equity",
                "equity_share_capital",
                "other_equity",
                requires=("equity_components_complete",),
            )
        )
    return rules


def income_rules(fields, basis, start, end, presentations):
    def k(code):
        return field_key(basis, end, code, start)

    def make(code, actual, terms, requires=()):
        return Rule(code, k(actual), tuple((k(t), c) for t, c in terms), requires)

    p = presentation_for(
        fields,
        [k("profit_before_tax"), k("total_income"), k("total_expenses")],
        presentations,
    )
    pretax = [("total_income", 1), ("total_expenses", -1)]
    if p and p.pretax_bridge in (
        "add_signed_exceptional",
        "subtract_exceptional_expense",
    ):
        pretax.append(
            (
                "exceptional_items",
                1 if p.pretax_bridge == "add_signed_exceptional" else -1,
            )
        )
    direct_tax = get_field(fields, k("tax_expense"))
    tax_terms = [("current_tax", 1), ("deferred_tax", 1)]
    derived = direct_tax.status == "insufficient_data"
    pat_tax = (
        [("current_tax", -1), ("deferred_tax", -1)]
        if derived
        else [("tax_expense", -1)]
    )
    rules = [
        make(
            "IS-001",
            "total_income",
            [("revenue_operations", 1), ("other_income", 1)],
            ("income_components_complete",),
        ),
        make("IS-002", "profit_before_tax", pretax, ("pretax_bridge",)),
        make("IS-003", "tax_expense", tax_terms, ("tax_components_complete",)),
        make(
            "IS-004",
            "profit_after_tax",
            [("profit_before_tax", 1), *pat_tax],
            ("profit_after_tax_bridge_complete", "tax_components_complete")
            if derived
            else ("profit_after_tax_bridge_complete",),
        ),
    ]
    if basis.scope == "consolidated":
        rules.append(
            make(
                "IS-005",
                "profit_after_tax",
                [("profit_attributable_owners", 1), ("non_controlling_profit", 1)],
            )
        )
    return rules


def cash_rules(fields, basis, start, end, presentations):
    def k(code):
        return field_key(basis, end, code, start)

    def make(code, actual, terms, requires=()):
        return Rule(code, k(actual), tuple((k(t), c) for t, c in terms), requires)

    p = presentation_for(
        fields,
        [
            k("net_cash_movement"),
            k("cash_flow_operations"),
            k("cash_flow_investing"),
            k("cash_flow_financing"),
        ],
        presentations,
    )
    movement = [
        ("cash_flow_operations", 1),
        ("cash_flow_investing", 1),
        ("cash_flow_financing", 1),
    ]
    closing = [("opening_cash", 1), ("net_cash_movement", 1)]
    if p and p.cash_movement_basis and p.cash_movement_basis.startswith("after_fx"):
        movement.append(("exchange_rate_effect", 1))
    if (
        p
        and p.cash_movement_basis
        and p.cash_movement_basis.endswith("_with_adjustments")
    ):
        movement.append(("other_cash_adjustments", 1))
    p = presentation_for(
        fields,
        [k("closing_cash"), k("opening_cash"), k("net_cash_movement")],
        presentations,
    )
    if p and p.cash_movement_basis and p.cash_movement_basis.startswith("before_fx"):
        closing.append(("exchange_rate_effect", 1))
    if p and p.other_cash_adjustments_separate:
        closing.append(("other_cash_adjustments", 1))
    # Explicitly specify whether other closing adjustments are needed.
    req = ("cash_movement_basis", "closing_cash_bridge_complete")
    req += ("closing_adjustment_scope_confirmed",)
    rules = [
        make("CF-001", "net_cash_movement", movement, ("cash_movement_basis",)),
        make("CF-002", "closing_cash", closing, req),
        Rule(
            "CF-004",
            k("closing_cash"),
            ((field_key(basis, end, "cash_cash_equivalents"), 1),),
            ("cash_balance_comparable",),
        ),
    ]
    if start:
        prior = start - timedelta(days=1)
        rules.append(
            Rule(
                "CF-005",
                k("opening_cash"),
                ((field_key(basis, prior, "cash_cash_equivalents"), 1),),
                ("cash_balance_comparable",),
                allow_prior=True,
            )
        )
        earlier = [
            key
            for key in fields
            if key.basis == basis and key.code == "closing_cash" and key.end == prior
        ]
        # An ambiguous prior interval cannot be guessed.
        prior_key = (
            earlier[0] if len(earlier) == 1 else field_key(basis, prior, "closing_cash")
        )
        rules.append(
            Rule(
                "CF-003",
                k("opening_cash"),
                ((prior_key, 1),),
                ("cash_balance_comparable",),
                allow_prior=True,
                review_reason="ambiguous_prior_cash_flow_period"
                if len(earlier) > 1
                else None,
            )
        )
    return rules


def validate(fields, presentations=()):
    """Report each accounting rule separately, including absent statement types."""
    contexts = {(k.basis, k.end) for k in fields}
    results = []
    for basis, end in sorted(
        contexts, key=lambda item: (item[0].model_dump_json(), item[1])
    ):
        rules = balance_rules(fields, basis, end)
        for statement, factory in [
            (StatementType.INCOME, income_rules),
            (StatementType.CASH, cash_rules),
        ]:
            starts = {
                k.start
                for k in fields
                if k.basis == basis and k.end == end and k.statement == statement
            } or {None}
            for start in sorted(starts, key=lambda d: str(d)):
                rules.extend(factory(fields, basis, start, end, presentations))
        results.extend(evaluate(fields, r, presentations) for r in rules)
    return results
