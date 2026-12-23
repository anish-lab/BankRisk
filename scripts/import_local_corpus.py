"""Import immutable extraction exports and their reviewed engine context."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from decimal import InvalidOperation
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.analysis.preparation import digest, exact_amount, make_key
from backend.app.db.models import (
    Document,
    ExtractionSnapshot,
    Observation,
    PresentationContext,
)
from backend.app.db.repository import (
    get_or_create_company,
    get_or_create_statement,
    register_document,
)
from backend.app.db.session import make_engine, make_session_factory
from backend.app.extraction import SCALE
from backend.app.schemas.catalog import CATALOG
from backend.app.schemas.ratios import RatioPresentation
from backend.app.schemas.validation import Presentation
from backend.app.schemas.working_capital import WorkingCapitalPresentation


def canonical_hash(data) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def import_export_file(
    session: Session,
    export_path: Path,
    *,
    primary_periods=None,
    references=(),
    fingerprints=None,
) -> Counter:
    counts: Counter = Counter()
    raw_export = export_path.read_bytes()
    export_sha256 = hashlib.sha256(raw_export).hexdigest()
    data = json.loads(raw_export)
    doc_path = Path(data["path"])
    sha256 = data["sha256"]
    if not doc_path.is_file() or digest(doc_path) != sha256:
        raise ValueError("Extraction export refers to a missing or changed document")
    if fingerprints is not None:
        fingerprints[export_path] = export_sha256
        fingerprints[doc_path] = sha256
    fmt = {".xlsx": "xlsx", ".xlsm": "xlsx", ".pdf": "pdf"}.get(doc_path.suffix.lower())
    if fmt is None:
        raise ValueError("Unsupported extraction source format")
    observations = data.get("observations", [])
    companies_seen = {
        row["company"].strip()
        for row in observations
        if isinstance(row.get("company"), str) and row["company"].strip()
    }
    if not companies_seen:
        counts["exports_skipped_no_company"] += 1
        return counts
    if len(companies_seen) != 1:
        raise ValueError("One extraction export cannot belong to multiple companies")
    company_name = next(iter(companies_seen))
    # Currency is attached to each statement, never inferred from the first row.
    currencies = {
        r["currency"].upper()
        for r in observations
        if isinstance(r.get("currency"), str) and len(r["currency"]) == 3
    }
    company, c_created = get_or_create_company(
        session,
        company_name,
        reporting_currency=next(iter(currencies)) if len(currencies) == 1 else None,
    )
    counts["companies_created" if c_created else "companies_existing"] += 1
    doc, d_created = register_document(
        session,
        company_id=company.id,
        sha256=sha256,
        filename=data.get("document_name", doc_path.name),
        fmt=fmt,
        storage_path=str(doc_path),
        size_bytes=doc_path.stat().st_size,
    )
    counts["documents_created" if d_created else "documents_skipped"] += 1
    if doc.company_id != company.id:
        raise ValueError("Document already belongs to a different company")
    if "document_name" in data and doc.filename != data["document_name"]:
        raise ValueError("Extraction document filename mismatch")
    # Serialize snapshot registration for this document.
    session.scalar(select(Document).where(Document.id == doc.id).with_for_update())
    flag_path = export_path.with_name("flags.txt")
    if flag_path.exists():
        raw_flags = flag_path.read_bytes()
        flags = sorted(set(raw_flags.decode("utf8").split()))
        if fingerprints is not None:
            fingerprints[flag_path] = hashlib.sha256(raw_flags).hexdigest()
    else:
        flags = []
    primary = (primary_periods or {}).get(sha256)
    document_refs = [r for r in references if r["sha256"] == sha256]
    identity = canonical_hash(
        {
            "export_sha256": export_sha256,
            "export_path": str(export_path),
            "primary_period": primary,
            "references": document_refs,
            "flags": flags,
        }
    )
    existing_snapshot = session.scalar(
        select(ExtractionSnapshot).where(
            ExtractionSnapshot.document_id == doc.id,
            ExtractionSnapshot.snapshot_sha256 == identity,
        )
    )
    if existing_snapshot is not None:
        counts["snapshots_skipped"] += 1
        return counts
    session.add(
        ExtractionSnapshot(
            document_id=doc.id,
            snapshot_sha256=identity,
            export_sha256=export_sha256,
            export_path=str(export_path),
            document_json=data,
            primary_period_json=primary,
            reference_inputs_json=document_refs,
            flag_ids_json=flags,
        )
    )
    counts["snapshots_created"] += 1

    # Existing documents may have been uploaded but not extracted. Backfill the
    # snapshot and observations instead of treating document registration as import completion.
    existing_rows = {
        (o.statement_id, o.source_row_id): o
        for o in session.scalars(
            select(Observation)
            .join(Observation.statement)
            .where(Observation.statement.has(document_id=doc.id))
        )
    }
    statements = {}
    for row in observations:
        code = row.get("code")
        if code not in CATALOG:
            counts["observations_skipped_unmapped"] += 1
            continue
        try:
            key = make_key(row)
            if (
                row.get("unit") not in SCALE
                or not isinstance(row.get("id"), str)
                or not row["id"]
            ):
                raise ValueError("Missing structured observation unit/identity")
            if row.get("origin") not in (
                "extracted",
                "calculated",
                "estimated",
                "manually_corrected",
            ):
                raise ValueError("Invalid observation origin")
            if row.get("status") not in (
                "unreviewed",
                "review_required",
                "verified",
                "rejected",
            ):
                raise ValueError("Invalid verification status")
            reported = exact_amount(row.get("value"))
            normalized = exact_amount(row.get("normalized"))
        except (ValidationError, ValueError, TypeError, KeyError, InvalidOperation):
            # Full original row remains in the extraction snapshot for quarantine.
            counts["observations_skipped_incomplete_context"] += 1
            continue
        header = (key.basis, key.statement, key.start, key.end)
        stmt = statements.get(header)
        if stmt is None:
            stmt, created = get_or_create_statement(
                session,
                company_id=company.id,
                document_id=doc.id,
                statement_type=key.statement,
                scope=key.basis.scope,
                period_start=key.start,
                period_end=key.end,
                fiscal_year=row.get("fiscal_year") or f"FY{key.end.year}",
                currency=key.basis.currency,
                reporting_unit=row["unit"],
                accounting_standard=key.basis.standard,
            )
            statements[header] = stmt
            if created:
                counts["statements_created"] += 1
        source_row_id = row["id"]
        attrs = {
            "code": code,
            "original_label": row.get("label"),
            "raw_text": row.get("raw"),
            "reported_value": reported,
            "normalized_value": normalized,
            "unit": row["unit"],
            "origin": row["origin"],
            "source_json": row.get("source"),
            "verification_status": row["status"],
        }
        existing = existing_rows.get((stmt.id, source_row_id))
        if existing is not None:
            if any(getattr(existing, name) != value for name, value in attrs.items()):
                raise ValueError(
                    "Extraction row changed for an existing immutable observation"
                )
            counts["observations_skipped_duplicate"] += 1
            continue
        missing_reason = (
            None
            if reported is not None
            else (
                "; ".join(row.get("issues", ()))
                or row.get("missing_reason")
                or "unresolved_extraction_value"
            )
        )
        observation = Observation(
            statement_id=stmt.id,
            source_row_id=source_row_id,
            missing_reason=missing_reason,
            **attrs,
        )
        session.add(observation)
        existing_rows[stmt.id, source_row_id] = observation
        counts["observations_created"] += 1
    return counts


def _load_context(analysis_root, fingerprints):
    if analysis_root is None:
        return {}, [], []
    root = Path(analysis_root)

    def read(path):
        content = path.read_bytes()
        fingerprints[path] = hashlib.sha256(content).hexdigest()
        return content.decode("utf-8-sig")

    manifest = root / "stage3a" / "primary_periods.json"
    reference = root / "stage3a" / "infosys_visual_reference.csv"
    primary = json.loads(read(manifest)) if manifest.exists() else {}
    references = (
        list(csv.DictReader(read(reference).splitlines())) if reference.exists() else []
    )
    presentations = []
    for stage, cls in (
        ("3B", Presentation),
        ("3C", RatioPresentation),
        ("3D", WorkingCapitalPresentation),
    ):
        for path in sorted(
            (root / f"stage{stage.lower()}").glob("*presentation*.json")
        ):
            for raw in json.loads(read(path)):
                value = cls.model_validate(raw)
                presentations.append((stage, value))
    return primary, references, presentations


def import_presentations(session, presentations):
    counts = Counter()
    for stage, value in presentations:
        document = session.scalar(
            select(Document).where(Document.sha256 == value.document_sha256)
        )
        if document is None:
            counts["presentation_skipped_no_document"] += 1
            continue
        payload = value.model_dump(mode="json")
        previous = session.scalars(
            select(PresentationContext).where(
                PresentationContext.document_id == document.id,
                PresentationContext.stage == stage,
            )
        ).all()
        if any(p.payload_json == payload for p in previous):
            counts["presentation_skipped_duplicate"] += 1
            continue
        session.add(
            PresentationContext(
                document_id=document.id,
                stage=stage,
                basis_json=value.basis.model_dump(mode="json"),
                start_date=value.start,
                end_date=value.end,
                pages_json=list(value.pages),
                notes=value.notes,
                payload_json=payload,
            )
        )
        # Flush to detect duplicate contexts within the same transaction.
        session.flush()
        counts["presentation_created"] += 1
    return counts


def import_directory(
    root: Path, database_url: str | None = None, *, analysis_root: Path | None = None
) -> dict:
    exports = sorted(root.rglob("statements.json"))
    before = {}
    if analysis_root is None and root.resolve() == Path("data/processed").resolve():
        analysis_root = Path("data/analysis")
    primary, references, presentations = _load_context(analysis_root, before)
    engine = make_engine(database_url)
    SessionLocal = make_session_factory(engine)
    totals: Counter = Counter()
    try:
        with SessionLocal() as session:
            for exp in exports:
                totals.update(
                    import_export_file(
                        session,
                        exp,
                        primary_periods=primary,
                        references=references,
                        fingerprints=before,
                    )
                )
            totals.update(import_presentations(session, presentations))
            if not all(digest(p) == sha for p, sha in before.items()):
                raise RuntimeError("An input changed during import")
            session.commit()
    finally:
        engine.dispose()
    return {
        "exports_scanned": len(exports),
        "counts": dict(totals),
        "inputs_unchanged": all(digest(p) == sha for p, sha in before.items()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root", type=Path, default=Path("data/processed"), help="Local exports root"
    )
    parser.add_argument(
        "--analysis-root", type=Path, help="Optional reviewed Stage 3A–3D artifact root"
    )
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args()
    print(
        json.dumps(
            import_directory(
                args.root, args.database_url, analysis_root=args.analysis_root
            ),
            indent=2,
        )
    )
