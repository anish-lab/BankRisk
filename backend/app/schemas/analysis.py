"""Stage 3A contracts. Source checks and accounting checks are independent."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .catalog import Contract, StatementType
from .financial import Source, Unit


class Basis(Contract):
    company: str
    scope: Literal["consolidated", "standalone"]
    standard: str | None = None
    currency: str


class FieldKey(Contract):
    basis: Basis
    statement: StatementType
    code: str
    start: date | None = None
    end: date


class CorrectionLineage(Contract):
    observation_uuid: str
    supersedes_uuid: str
    reason: str
    verification_status: str
    previous_observation_ids: tuple[str, ...]


class Evidence(Contract):
    observation_id: str
    document_sha256: str
    document_path: str
    export_sha256: str
    export_path: str
    source: Source
    original_label: str
    word_label: str | None = None
    raw_text: str
    reported_value: Decimal | None = None
    normalized_value: Decimal | None = None
    unit: Unit | None = None
    extraction_status: str
    origin: str
    primary_period_end: date | None = None
    primary_period_page: int | None = None
    source_check: Literal["matched", "mismatch", "not_checked", "reference_unavailable"]
    reference_ids: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()
    correction: CorrectionLineage | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class PreparedField(Contract):
    key: FieldKey
    status: Literal["provisional", "insufficient_data", "review_required"]
    value: Decimal | None = None
    selected_id: str | None = None
    evidence: tuple[Evidence, ...] = ()
    reasons: tuple[str, ...] = ()
    accounting_validation: Literal["pending"] = "pending"


class Eligibility(Contract):
    status: Literal["provisional", "insufficient_data", "review_required"]
    inputs: tuple[PreparedField, ...]
    reasons: tuple[str, ...] = ()
