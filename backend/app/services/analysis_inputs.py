"""Lossless database-to-engine adapter with immutable observation revision lineage."""

from copy import deepcopy
from decimal import localcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.analysis.preparation import (
    check_reference,
    exact_amount,
    make_key,
    prepare,
    resolve,
)
from backend.app.db.models import (
    Company,
    Document,
    ExtractionSnapshot,
    ManualFlag,
    Observation,
    PresentationContext,
    Statement,
)
from backend.app.extraction import SCALE
from backend.app.schemas.analysis import CorrectionLineage
from backend.app.schemas.ratios import RatioPresentation
from backend.app.schemas.validation import Presentation
from backend.app.schemas.working_capital import WorkingCapitalPresentation


class AnalysisInputError(ValueError):
    """Missing or incompatible analysis input."""


def _context(statement, company):
    return (
        company.legal_name,
        statement.statement_type,
        statement.scope,
        statement.accounting_standard or None,
        statement.currency,
        statement.period_start,
        statement.period_end,
    )


def _key_context(key):
    return (
        key.basis.company,
        key.statement,
        key.basis.scope,
        key.basis.standard,
        key.basis.currency,
        key.start,
        key.end,
    )


def _version_snapshot(observation, statement, document):
    return {
        "id": str(observation.id),
        "statement_id": str(statement.id),
        "document_id": str(document.id),
        "origin": observation.origin,
        "source_row_id": observation.source_row_id,
        "code": observation.code,
        "original_label": observation.original_label,
        "raw_text": observation.raw_text,
        "reported_value": str(observation.reported_value)
        if observation.reported_value is not None
        else None,
        "normalized_value": str(observation.normalized_value)
        if observation.normalized_value is not None
        else None,
        "unit": observation.unit,
        "verification_status": observation.verification_status,
        "supersedes_id": str(observation.supersedes_id)
        if observation.supersedes_id
        else None,
        "correction_reason": observation.correction_reason,
        "source": observation.source_json,
    }


def _check_original(row, observation):
    # JSON export is itself persisted in PostgreSQL. Check the indexed typed
    # record against it before taking the displayed extraction metadata.
    for key, expected in (
        ("code", observation.code),
        ("label", observation.original_label),
        ("raw", observation.raw_text),
        ("unit", observation.unit),
        ("source", observation.source_json),
    ):
        if row.get(key) != expected:
            raise AnalysisInputError(
                "Stored observation metadata differs from its extraction snapshot"
            )
    if (
        exact_amount(row.get("value")) != observation.reported_value
        or exact_amount(row.get("normalized")) != observation.normalized_value
        or row.get("origin", "extracted") != observation.origin
        or row.get("status") != observation.verification_status
    ):
        raise AnalysisInputError(
            "Stored observation amount or origin differs from its extraction snapshot"
        )


def _effective_chain(original, successors):
    chain = [original]
    seen = {original.id}
    while successors.get(chain[-1].id):
        children = successors[chain[-1].id]
        if len(children) != 1 or children[0].id in seen:
            raise AnalysisInputError("Ambiguous or cyclic correction history")
        child = children[0]
        if child.statement_id != original.statement_id or child.code != original.code:
            raise AnalysisInputError("Correction changed its financial context")
        seen.add(child.id)
        chain.append(child)
    return chain


def _apply_correction(evidence, chain, raw_row, references, flagged):
    leaf = chain[-1]
    corrected_id = f"{evidence.document_sha256}:{leaf.source_row_id}"
    row = raw_row | {"value": leaf.reported_value, "normalized": leaf.normalized_value}
    check, reference_ids = check_reference(row, references)
    issues = []
    if leaf.origin != "manually_corrected" or leaf.verification_status != "verified":
        issues.append("correction_requires_verification")
    if not leaf.correction_reason or not leaf.correction_reason.strip():
        issues.append("correction_reason_missing")
    if leaf.unit != evidence.unit or leaf.source_json != raw_row.get("source"):
        issues.append("correction_source_context_mismatch")
    if leaf.reported_value is None or leaf.normalized_value is None:
        issues.append("correction_amount_missing")
    elif leaf.unit not in SCALE:
        issues.append("correction_unit_invalid")
    else:
        with localcontext() as ctx:
            ctx.prec = max(32, len(leaf.reported_value.as_tuple().digits) + 12)
            if leaf.reported_value * SCALE[leaf.unit] != leaf.normalized_value:
                issues.append("correction_normalization_mismatch")
    if check == "mismatch":
        issues.append("independent_reference_mismatch")
    if flagged.get(leaf.id):
        issues.append("manual_review")
    return evidence.model_copy(
        update={
            "observation_id": corrected_id,
            "origin": "manually_corrected",
            "reported_value": leaf.reported_value,
            "normalized_value": leaf.normalized_value,
            "extraction_status": leaf.verification_status,
            "source_check": check,
            "reference_ids": reference_ids,
            "issues": tuple(issues),
            "correction": CorrectionLineage(
                observation_uuid=str(leaf.id),
                supersedes_uuid=str(leaf.supersedes_id),
                reason=leaf.correction_reason or "",
                verification_status=leaf.verification_status,
                previous_observation_ids=tuple(
                    f"{evidence.document_sha256}:{obs.source_row_id}"
                    for obs in chain[:-1]
                ),
            ),
        }
    )


def load_inputs(db: Session, company_ids=None, scope=None):
    """Load one latest immutable extraction snapshot per document and effective DB rows."""
    companies = {
        c.id: c
        for c in db.scalars(
            select(Company).where(Company.id.in_(company_ids))
            if company_ids is not None
            else select(Company)
        )
    }
    if company_ids is not None and len(companies) != len(set(company_ids)):
        raise AnalysisInputError("One or more requested companies do not exist")
    snapshots = {}
    for snapshot, document in db.execute(
        select(ExtractionSnapshot, Document)
        .join(Document, ExtractionSnapshot.document_id == Document.id)
        .where(Document.company_id.in_(companies))
        .order_by(ExtractionSnapshot.created_at, ExtractionSnapshot.id)
    ):
        snapshots[document.id] = (snapshot, document)
    if not snapshots:
        raise AnalysisInputError(
            "No imported extraction snapshots for the selected companies"
        )

    observations = list(
        db.execute(
            select(Observation, Statement, Document, Company)
            .join(Statement, Observation.statement_id == Statement.id)
            .join(Document, Statement.document_id == Document.id)
            .join(Company, Statement.company_id == Company.id)
            .where(Statement.document_id.in_(snapshots))
            .order_by(Observation.created_at, Observation.id)
        )
    )
    originals = {}
    successors = {}
    versions = []
    for observation, statement, document, company in observations:
        if company.id != document.company_id:
            raise AnalysisInputError("Stored statement and document company differ")
        versions.append(_version_snapshot(observation, statement, document))
        if observation.supersedes_id is not None:
            successors.setdefault(observation.supersedes_id, []).append(observation)
        else:
            identity = (
                document.id,
                observation.source_row_id,
                _context(statement, company),
            )
            if identity in originals:
                raise AnalysisInputError(
                    "Multiple root observations for the same source row"
                )
            originals[identity] = observation

    flags = {}
    for flag in db.scalars(
        select(ManualFlag)
        .join(Observation, ManualFlag.observation_id == Observation.id)
        .join(Statement, Observation.statement_id == Statement.id)
        .where(Statement.document_id.in_(snapshots))
        .order_by(ManualFlag.created_at, ManualFlag.id)
    ):
        flags[flag.observation_id] = flag.flagged

    documents = []
    primary_periods = {}
    references = []
    corrections = {}
    snapshot_ids = []
    for snapshot, document in sorted(
        snapshots.values(), key=lambda pair: pair[0].export_path
    ):
        payload = deepcopy(snapshot.document_json)
        if payload.get("sha256") != document.sha256:
            raise AnalysisInputError("Document and snapshot hashes differ")
        snapshot_ids.append(str(snapshot.id))
        refs = snapshot.reference_inputs_json or []
        references.extend(refs)
        if snapshot.primary_period_json:
            primary_periods[document.sha256] = snapshot.primary_period_json
        flagged_rows = set(snapshot.flag_ids_json or ())
        for row in payload.get("observations", []):
            try:
                key = make_key(row)
            except (KeyError, ValueError, TypeError):
                # Retain every quarantined source row, including rows which could
                # not become normalized Observation records.
                continue
            original = originals.get((document.id, str(row["id"]), _key_context(key)))
            if original is None:
                if row.get("value") is not None:
                    raise AnalysisInputError(
                        "A populated snapshot input has no indexed observation"
                    )
                continue
            _check_original(row, original)
            if flags.get(original.id, False):
                flagged_rows.add(str(row["id"]))
            chain = _effective_chain(original, successors)
            if len(chain) > 1:
                corrections[(key, f"{document.sha256}:{row['id']}")] = (chain, row)
        documents.append(
            (payload, snapshot.export_path, snapshot.export_sha256, flagged_rows)
        )

    fields, rejected = prepare(documents, primary_periods, references)
    for key, field in list(fields.items()):
        replacements = []
        for evidence in field.evidence:
            correction = corrections.pop((key, evidence.observation_id), None)
            replacements.append(
                _apply_correction(evidence, *correction, references, flags)
                if correction
                else evidence
            )
        if tuple(replacements) != field.evidence:
            fields[key] = resolve(key, tuple(replacements))
    if corrections:
        raise AnalysisInputError(
            "A correction refers to a source row with unusable preparation context"
        )
    fields = {
        key: field
        for key, field in fields.items()
        if not scope or key.basis.scope == scope
    }
    if not fields:
        raise AnalysisInputError(
            "No prepared financial observations in requested scope"
        )

    presentation_types = {
        "3B": Presentation,
        "3C": RatioPresentation,
        "3D": WorkingCapitalPresentation,
    }
    presentations = {stage: [] for stage in presentation_types}
    for context in db.scalars(
        select(PresentationContext)
        .where(PresentationContext.document_id.in_(snapshots))
        .order_by(PresentationContext.reviewed_at, PresentationContext.id)
    ):
        typed = presentation_types[context.stage].model_validate(context.payload_json)
        if (
            typed.document_sha256 != snapshots[context.document_id][1].sha256
            or typed.end != context.end_date
            or typed.start != context.start_date
        ):
            raise AnalysisInputError(
                "Stored presentation context differs from its source evidence"
            )
        if not scope or typed.basis.scope == scope:
            presentations[context.stage].append(typed)
    return (
        fields,
        presentations,
        {
            "snapshot_ids": sorted(snapshot_ids),
            "observation_versions": versions,
            "manual_flags": {
                str(k): v
                for k, v in sorted(flags.items(), key=lambda item: str(item[0]))
            },
            "rejected_count": len(rejected),
            "company_ids": {c.legal_name: str(c.id) for c in companies.values()},
        },
    )
