"""Reusable DB repository helpers preserving deduplication and append-only lineage."""

from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.extraction import SCALE

from .models import AuditEvent, Company, Document, Observation, Statement


def statement_context_key(
    statement_type: str,
    scope: str,
    period_start,
    period_end,
    currency: str,
    accounting_standard: str | None,
    version: int = 1,
) -> str:
    return "|".join(
        [
            statement_type,
            scope,
            str(period_start or ""),
            str(period_end),
            currency.upper(),
            (accounting_standard or "").upper(),
            str(version),
        ]
    )


def get_or_create_company(
    session: Session, legal_name: str, **attrs
) -> tuple[Company, bool]:
    existing = session.scalar(select(Company).where(Company.legal_name == legal_name))
    if existing is not None:
        return existing, False
    company = Company(legal_name=legal_name, **attrs)
    session.add(company)
    session.flush()
    return company, True


def register_document(
    session: Session,
    *,
    company_id: UUID,
    sha256: str,
    filename: str,
    fmt: str,
    storage_path: str,
    size_bytes: int | None = None,
    page_count: int | None = None,
    fiscal_year_label: str | None = None,
    uploaded_by: UUID | None = None,
) -> tuple[Document, bool]:
    """Register document with SHA-256 deduplication; returns (doc, created)."""
    existing = session.scalar(select(Document).where(Document.sha256 == sha256))
    if existing is not None:
        return existing, False
    doc = Document(
        company_id=company_id,
        sha256=sha256,
        filename=filename,
        format=fmt,
        storage_path=storage_path,
        size_bytes=size_bytes,
        page_count=page_count,
        fiscal_year_label=fiscal_year_label,
        uploaded_by=uploaded_by,
    )
    session.add(doc)
    session.flush()
    session.add(
        AuditEvent(
            actor_id=uploaded_by,
            action="document_registered",
            entity_type="document",
            entity_id=str(doc.id),
            after_json={"sha256": sha256, "filename": filename, "format": fmt},
        )
    )
    return doc, True


def get_or_create_statement(
    session: Session,
    *,
    company_id: UUID,
    document_id: UUID,
    statement_type: str,
    scope: str,
    period_start,
    period_end,
    fiscal_year: str,
    currency: str,
    reporting_unit: str,
    accounting_standard: str | None = None,
    period_type: str = "annual",
    version: int = 1,
    is_restated: bool = False,
) -> tuple[Statement, bool]:
    ckey = statement_context_key(
        statement_type,
        scope,
        period_start,
        period_end,
        currency,
        accounting_standard,
        version,
    )
    existing = session.scalar(
        select(Statement).where(
            Statement.document_id == document_id,
            Statement.context_key == ckey,
        )
    )
    if existing is not None:
        return existing, False
    stmt = Statement(
        company_id=company_id,
        document_id=document_id,
        context_key=ckey,
        statement_type=statement_type,
        scope=scope,
        period_type=period_type,
        period_start=period_start,
        period_end=period_end,
        fiscal_year=fiscal_year,
        currency=currency.upper(),
        reporting_unit=reporting_unit,
        accounting_standard=accounting_standard.upper()
        if accounting_standard
        else None,
        version=version,
        is_restated=is_restated,
    )
    session.add(stmt)
    session.flush()
    return stmt, True


def record_correction(
    session: Session,
    *,
    original: Observation,
    reported_value: Decimal,
    normalized_value: Decimal,
    correction_reason: str,
    source_row_id: str,
    actor_id: UUID | None = None,
    verification_status: str = "verified",
) -> Observation:
    """Append a manually_corrected observation superseding original + audit event."""
    if not correction_reason or not correction_reason.strip():
        raise ValueError("Correction requires a non-empty reason")
    if verification_status not in (
        "verified",
        "review_required",
        "unreviewed",
        "rejected",
    ):
        raise ValueError("Invalid correction verification status")
    if not isinstance(reported_value, Decimal) or not isinstance(
        normalized_value, Decimal
    ):
        raise TypeError("Corrections require exact Decimal values")
    if not reported_value.is_finite() or not normalized_value.is_finite():
        raise ValueError("Correction values must be finite")
    with localcontext() as ctx:
        ctx.prec = max(32, len(reported_value.as_tuple().digits) + 12)
        if reported_value * SCALE[original.unit] != normalized_value:
            raise ValueError("Correction normalization differs from reporting unit")
    # Lock the predecessor so concurrent writers cannot branch its history.
    session.scalar(
        select(Observation).where(Observation.id == original.id).with_for_update()
    )
    successor = session.scalar(
        select(Observation).where(Observation.supersedes_id == original.id)
    )
    if successor is not None:
        if (
            successor.source_row_id == source_row_id
            and successor.reported_value == reported_value
            and successor.normalized_value == normalized_value
            and successor.correction_reason == correction_reason.strip()
            and successor.verification_status == verification_status
            and successor.created_by == actor_id
        ):
            return successor
        raise ValueError(
            "Observation already superseded; correct its current successor"
        )
    corrected = Observation(
        statement_id=original.statement_id,
        source_row_id=source_row_id,
        code=original.code,
        original_label=original.original_label,
        raw_text=original.raw_text,
        reported_value=reported_value,
        normalized_value=normalized_value,
        unit=original.unit,
        origin="manually_corrected",
        source_json=original.source_json,
        missing_reason=None,
        supersedes_id=original.id,
        correction_reason=correction_reason.strip(),
        verification_status=verification_status,
        created_by=actor_id,
    )
    session.add(corrected)
    session.flush()
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="observation_corrected",
            entity_type="observation",
            entity_id=str(corrected.id),
            before_json={
                "observation_id": str(original.id),
                "reported_value": str(original.reported_value)
                if original.reported_value is not None
                else None,
                "normalized_value": str(original.normalized_value)
                if original.normalized_value is not None
                else None,
            },
            after_json={
                "observation_id": str(corrected.id),
                "supersedes_id": str(original.id),
                "reported_value": str(reported_value),
                "normalized_value": str(normalized_value),
                "reason": correction_reason.strip(),
            },
        )
    )
    return corrected
