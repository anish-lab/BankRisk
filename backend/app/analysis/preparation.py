"""Prepare extracted observations without changing them or performing accounting checks."""

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

from iso4217 import Currency
from pydantic import TypeAdapter, ValidationError

from backend.app.extraction import SCALE, number
from backend.app.schemas.analysis import (
    Basis,
    Eligibility,
    Evidence,
    FieldKey,
    PreparedField,
)
from backend.app.schemas.catalog import CATALOG, Measure, StatementType
from backend.app.schemas.financial import Source

SOURCE = TypeAdapter(Source)
NULL_TEXT = {"", "-", "–", "—", "n/a", "na"}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def exact_amount(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise TypeError("financial amounts must be exact")
    converted = Decimal(value)
    if not converted.is_finite():
        raise ValueError("nonfinite amount")
    return converted


def make_key(row):
    definition = CATALOG[row["code"]]
    if row["statement"] != definition.statement:
        raise ValueError("metric does not belong to statement")
    if not isinstance(row.get("company"), str) or not row["company"].strip():
        raise ValueError("missing company")
    end = date.fromisoformat(row["end"])
    start = date.fromisoformat(row["start"]) if row.get("start") else None
    if definition.statement == StatementType.BALANCE:
        if start:
            raise ValueError("balance sheet must have as-of date")
    elif start is None or start >= end:
        raise ValueError("flow statement needs ordered dates")
    currency = Currency(row["currency"]).value
    standard = row.get("standard")
    return FieldKey(
        basis=Basis(
            company=row["company"].strip(),
            scope=row["scope"],
            standard=standard.strip().upper() if standard else None,
            currency=currency,
        ),
        statement=definition.statement,
        code=row["code"],
        start=start,
        end=end,
    )


def check_reference(row, refs):
    """Compare against a separately transcribed reference for the same source and field."""
    candidates = [
        r
        for r in refs
        if all(
            str(row.get(k) or "") == str(r.get(k) or "")
            for k in ("sha256", "company", "scope", "statement", "code", "end", "start")
        )
        and (not r.get("standard") or row.get("standard") == r["standard"])
    ]
    if not candidates:
        return "not_checked", ()
    ids = tuple(f"{r['sha256']}:{r['page']}:{r['code']}:{r['end']}" for r in candidates)
    confirmed = [r for r in candidates if r["status"] == "confirmed"]
    if not confirmed:
        return (
            "reference_unavailable" if row.get("value") is None else "mismatch"
        ), ids
    if row.get("value") is None:
        return "reference_unavailable", ids
    if all(
        (
            all(
                str(row.get(k) or "") == str(ref.get(k) or "")
                for k in ("filename", "page", "currency", "unit")
            )
            and "".join(row["label"].split()) == "".join(ref["label"].split())
            and exact_amount(row["value"]) == exact_amount(ref["value"])
        )
        for ref in confirmed
    ):
        return "matched", ids
    return "mismatch", ids


def evidence_for(row, document, export_path, export_hash, primary, refs, flags):
    issues = list(row.get("issues", ()))
    source = SOURCE.validate_python(row["source"])
    if row["sha256"] != document["sha256"] or row["filename"] != document.get(
        "document_name", Path(document["path"]).name
    ):
        issues.append("document_identity_mismatch")
    if source.document_name != row["filename"] or (
        source.format == "pdf" and source.page != row.get("page")
    ):
        issues.append("source_location_mismatch")
    if row["id"] in flags:
        issues.append("manual_review")
    if row.get("origin") != "extracted" or row.get("status") not in (
        "unreviewed",
        "review_required",
    ):
        issues.append("unsupported_origin_or_status")
    if row.get("method") == "ocr" or row.get("formula"):
        issues.append("requires_source_review")
    reported = exact_amount(row.get("value"))
    normalized = exact_amount(row.get("normalized"))
    if reported is not None:
        if normalized is None or row.get("unit") not in SCALE:
            issues.append("missing_unit_or_normalized_value")
        else:
            with localcontext() as ctx:
                ctx.prec = max(32, len(reported.as_tuple().digits) + 12)
                if reported * SCALE[row["unit"]] != normalized:
                    issues.append("normalization_mismatch")
            if number(row.get("raw", "")) != reported:
                issues.append("raw_amount_mismatch")
    elif normalized is not None:
        issues.append("amount_missing")
    if CATALOG[row["code"]].measure == Measure.PER_SHARE and row.get("unit") != "units":
        issues.append("per_share_scale")
    check, ref_ids = check_reference(row, refs)
    if check == "mismatch":
        issues.append("independent_reference_mismatch")
    return Evidence(
        observation_id=f"{document['sha256']}:{row['id']}",
        document_sha256=document["sha256"],
        document_path=document["path"],
        export_path=str(export_path),
        export_sha256=export_hash,
        source=source,
        original_label=row["label"],
        word_label=row.get("word_label"),
        raw_text=row.get("raw", ""),
        reported_value=reported,
        normalized_value=normalized,
        unit=row.get("unit"),
        origin=row.get("origin", "unknown"),
        extraction_status=row["status"],
        primary_period_end=primary["end"] if primary else None,
        primary_period_page=primary["page"] if primary else None,
        source_check=check,
        reference_ids=ref_ids,
        issues=tuple(dict.fromkeys(issues)),
    )


def is_usable(evidence):
    return (
        (
            evidence.origin == "extracted"
            and evidence.extraction_status == "unreviewed"
            or evidence.origin == "manually_corrected"
            and evidence.extraction_status == "verified"
            and evidence.correction is not None
            and evidence.correction.verification_status == "verified"
            and bool(evidence.correction.reason.strip())
        )
        and not evidence.issues
        and evidence.normalized_value is not None
        and evidence.reported_value is not None
    )


def rounding_bound(evidence):
    """Half the displayed unit, assuming conventional nearest-unit rounding."""
    with localcontext() as ctx:
        ctx.prec = max(32, len(evidence.reported_value.as_tuple().digits) + 12)
        return (
            Decimal(5).scaleb(evidence.reported_value.as_tuple().exponent - 1)
            * SCALE[evidence.unit]
        )


def resolve(key, candidates):
    candidates = tuple(
        sorted(candidates, key=lambda e: (e.observation_id, e.export_path))
    )
    usable = [e for e in candidates if is_usable(e)]
    unresolved = [e for e in candidates if not is_usable(e)]
    # Blank/dash display and missing candidates cannot establish a conflicting value.
    # Explicit review flags and independent mismatches always require resolution.
    hard = [
        e
        for e in unresolved
        if e.correction is not None or e.raw_text.strip().lower() not in NULL_TEXT
        or any(
            i in e.issues
            for i in (
                "manual_review",
                "independent_reference_mismatch",
                "document_identity_mismatch",
                "source_location_mismatch",
                "multiple_candidates",
                "normalization_mismatch",
                "raw_amount_mismatch",
            )
        )
    ]
    if hard:
        return PreparedField(
            key=key,
            status="review_required",
            evidence=candidates,
            reasons=("unresolved_source_candidate",),
        )
    if not usable:
        return PreparedField(
            key=key,
            status="insufficient_data",
            evidence=candidates,
            reasons=("no_usable_observation",),
        )
    values = {e.normalized_value for e in usable}
    reasons = ["source_observations_unreviewed", "accounting_validation_pending"]
    if key.basis.standard is None:
        reasons.append("accounting_standard_unconfirmed")
    if len(values) > 1:
        lower = max(e.normalized_value - rounding_bound(e) for e in usable)
        upper = min(e.normalized_value + rounding_bound(e) for e in usable)
        if lower > upper:
            return PreparedField(
                key=key,
                status="review_required",
                evidence=candidates,
                reasons=("conflicting_reported_values",),
            )
        reasons.append("rounding_intervals_overlap_assumption")
    if len(usable) > 1:
        reasons.append("multiple_source_observations")
    selected = min(
        usable,
        key=lambda e: (
            e.primary_period_end != key.end,
            e.source_check != "matched",
            e.observation_id,
        ),
    )
    if selected.primary_period_end != key.end:
        reasons.append("comparative_or_primary_period_unknown")
    return PreparedField(
        key=key,
        status="provisional",
        value=selected.normalized_value,
        selected_id=selected.observation_id,
        evidence=candidates,
        reasons=tuple(reasons),
    )


def eligibility(fields, requests, *, historical=False):
    """Evaluate only the explicitly requested metric keys, for one reporting basis."""
    if not requests:
        raise ValueError("at least one input is required")
    if len({k.basis for k in requests}) != 1:
        raise ValueError("incompatible company, scope, standard or currency")
    if not historical and len({k.end for k in requests}) != 1:
        raise ValueError(
            "different reporting dates require an explicit historical request"
        )
    if not historical and len({k.start for k in requests if k.start}) > 1:
        raise ValueError("incompatible flow reporting periods")
    inputs = tuple(fields.get(k, resolve(k, ())) for k in requests)
    blocked = [
        f"{f.key.code}@{f.key.end}: {f.status}" for f in inputs if f.value is None
    ]
    status = (
        "review_required"
        if any(f.status == "review_required" for f in inputs)
        else ("insufficient_data" if blocked else "provisional")
    )
    return Eligibility(status=status, inputs=inputs, reasons=tuple(blocked))


def prepare(documents, primary_periods=None, references=()):
    """Each tuple holds document, export path/hash and any current manual flag IDs."""
    fields = defaultdict(list)
    invalid_keys = set()
    rejected = []
    periods = set()
    for doc, path, export_hash, flags in documents:
        primary = (primary_periods or {}).get(doc["sha256"])
        for row in doc["observations"]:
            try:
                key = make_key(row)
            except (
                ValidationError,
                ValueError,
                KeyError,
                TypeError,
                InvalidOperation,
            ) as error:
                rejected.append(
                    {
                        "document_sha256": doc["sha256"],
                        "export_path": str(path),
                        "observation_id": row.get("id"),
                        "code": row.get("code"),
                        "reason": str(error),
                        "row": row,
                    }
                )
                continue
            periods.add((key.basis, key.statement, key.start, key.end))
            try:
                item = evidence_for(
                    row, doc, path, export_hash, primary, references, flags
                )
            except (
                ValidationError,
                ValueError,
                KeyError,
                TypeError,
                InvalidOperation,
            ) as error:
                invalid_keys.add(key)
                rejected.append(
                    {
                        "document_sha256": doc["sha256"],
                        "export_path": str(path),
                        "observation_id": row.get("id"),
                        "code": row.get("code"),
                        "reason": str(error),
                        "row": row,
                    }
                )
                continue
            fields[key].append(item)
    # Explicit completeness for each observed statement/period. A whole missing
    # statement is surfaced separately by the report rather than inventing dates.
    result = {k: resolve(k, items) for k, items in fields.items()}
    for key in invalid_keys:
        result[key] = PreparedField(
            key=key,
            status="review_required",
            evidence=tuple(fields[key]),
            reasons=("invalid_candidate_metadata_or_amount",),
        )
    for basis, statement, start, end in periods:
        for code, definition in CATALOG.items():
            if definition.statement == statement:
                key = FieldKey(
                    basis=basis, statement=statement, code=code, start=start, end=end
                )
                if key not in result:
                    result[key] = resolve(key, ())
    return result, rejected
