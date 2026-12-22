"""Idempotent importer loading local extraction JSON exports into PostgreSQL/SQLite.

Never modifies original PDFs, XLSX files or extraction JSON exports.
Uses SHA-256 document deduplication and deterministic source_row_id checks.
"""

import argparse
import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.analysis.preparation import digest
from backend.app.db.models import Observation
from backend.app.db.repository import (
    get_or_create_company,
    get_or_create_statement,
    register_document,
)
from backend.app.db.session import make_engine, make_session_factory
from backend.app.schemas.catalog import CATALOG


def _exact_decimal(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError("Boolean is not a valid financial amount")
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    if not dec.is_finite():
        raise ValueError(f"Non-finite amount rejected: {value!r}")
    return dec


def import_export_file(session: Session, export_path: Path) -> Counter:
    counts: Counter = Counter()
    data = json.loads(export_path.read_text(encoding="utf8"))
    doc_path_str = data["path"]
    doc_path = Path(doc_path_str)
    sha256 = data["sha256"]
    fmt = "xlsx" if doc_path.suffix.lower() in (".xlsx", ".xlsm") else "pdf"
    size_bytes = doc_path.stat().st_size if doc_path.exists() else None
    observations = data.get("observations", [])

    # Determine company name from observations or folder fallback
    companies_seen = {
        row["company"].strip()
        for row in observations
        if isinstance(row.get("company"), str) and row["company"].strip()
    }
    if not companies_seen:
        counts["exports_skipped_no_company"] += 1
        return counts
    company_name = min(companies_seen)
    currency = next(
        (
            row["currency"].upper()
            for row in observations
            if row.get("currency") and len(row["currency"]) == 3
        ),
        None,
    )
    company, c_created = get_or_create_company(
        session, company_name, reporting_currency=currency
    )
    counts["companies_created" if c_created else "companies_existing"] += 1

    doc, d_created = register_document(
        session,
        company_id=company.id,
        sha256=sha256,
        filename=doc_path.name,
        fmt=fmt,
        storage_path=doc_path_str,
        size_bytes=size_bytes,
    )
    counts["documents_created" if d_created else "documents_skipped"] += 1
    if not d_created:
        return counts

    for row in observations:
        code = row.get("code")
        # Keep only known catalog fields in the structured observations table
        if code not in CATALOG:
            counts["observations_skipped_unmapped"] += 1
            continue
        end_raw = row.get("end")
        if not end_raw or not row.get("scope") or not row.get("currency") or not row.get("unit"):
            counts["observations_skipped_incomplete_context"] += 1
            continue
        end_dt = date.fromisoformat(end_raw)
        start_dt = date.fromisoformat(row["start"]) if row.get("start") else None
        row_company_name = (row.get("company") or company_name).strip()
        row_company, rc_created = get_or_create_company(
            session, row_company_name, reporting_currency=row["currency"].upper()
        )
        if rc_created:
            counts["companies_created"] += 1
        stmt, s_created = get_or_create_statement(
            session,
            company_id=row_company.id,
            document_id=doc.id,
            statement_type=row["statement"],
            scope=row["scope"],
            period_start=start_dt,
            period_end=end_dt,
            fiscal_year=row.get("fiscal_year") or f"FY{end_dt.year}",
            currency=row["currency"].upper(),
            reporting_unit=row["unit"],
            accounting_standard=row.get("standard"),
        )
        if s_created:
            counts["statements_created"] += 1

        source_row_id = str(row["id"])
        existing_obs = session.scalar(
            select(Observation).where(
                Observation.statement_id == stmt.id,
                Observation.source_row_id == source_row_id,
            )
        )
        if existing_obs is not None:
            counts["observations_skipped_duplicate"] += 1
            continue

        reported = _exact_decimal(row.get("value"))
        normalized = _exact_decimal(row.get("normalized"))
        missing_reason = (
            None
            if reported is not None
            else (
                "; ".join(row.get("issues", ()))
                or row.get("missing_reason")
                or "unresolved_extraction_value"
            )
        )
        status = row.get("status", "unreviewed")
        if status not in ("unreviewed", "review_required", "verified", "rejected"):
            status = "review_required"
        session.add(
            Observation(
                statement_id=stmt.id,
                source_row_id=source_row_id,
                code=code,
                original_label=row.get("label"),
                raw_text=row.get("raw"),
                reported_value=reported,
                normalized_value=normalized,
                unit=row["unit"],
                origin=row.get("origin") or "extracted",
                source_json=row.get("source"),
                missing_reason=missing_reason,
                verification_status=status,
            )
        )
        counts["observations_created"] += 1
    return counts


def import_directory(root: Path, database_url: str | None = None) -> dict:
    exports = sorted(root.rglob("statements.json"))
    before = {p: digest(p) for p in exports}
    engine = make_engine(database_url)
    SessionLocal = make_session_factory(engine)
    totals: Counter = Counter()
    try:
        with SessionLocal() as session:
            for exp in exports:
                totals.update(import_export_file(session, exp))
            session.commit()
    finally:
        engine.dispose()
    unchanged = all(digest(p) == sha for p, sha in before.items())
    if not unchanged:
        raise RuntimeError("An extraction export changed during import")
    return {
        "exports_scanned": len(exports),
        "counts": dict(totals),
        "inputs_unchanged": unchanged,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root", type=Path, default=Path("data/processed"), help="Local exports root"
    )
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args()
    print(json.dumps(import_directory(args.root, args.database_url), indent=2))
