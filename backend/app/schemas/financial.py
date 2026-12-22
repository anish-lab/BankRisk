"""Data contracts only. No document parsing or accounting calculations."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from iso4217 import Currency
from pydantic import Field, StrictInt, field_validator, model_validator

from .catalog import CATALOG, Contract, Measure, StatementType, Text

Unit = Literal["units", "thousands", "lakhs", "millions", "crores", "billions"]
Verification = Literal["unreviewed", "review_required", "verified", "rejected"]
Validation = Literal["pending", "passed", "warning", "failed", "not_applicable", "insufficient_data"]
PositiveIndex = Annotated[StrictInt, Field(gt=0)]
Amount = Annotated[Decimal, Field(allow_inf_nan=False)]


class Company(Contract):
    company_id: UUID = Field(default_factory=uuid4)
    legal_name: Text
    display_name: Text | None = None
    country: Text | None = None
    ticker: Text | None = None
    exchange: Text | None = None
    isin: Text | None = None
    industry: Text | None = None
    sector: Text | None = None
    reporting_currency: Currency | None = None


class PDFSource(Contract):
    format: Literal["pdf"]
    document_name: Text
    page: PositiveIndex
    printed_page: Text | None = None


class ExcelSource(Contract):
    format: Literal["xlsx"]
    document_name: Text
    sheet: Text
    cell: Annotated[str, Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")]


Source = Annotated[PDFSource | ExcelSource, Field(discriminator="format")]


class Observation(Contract):
    metric_id: UUID = Field(default_factory=uuid4)
    code: Text
    original_label: Text | None = None
    raw_text: str | None = None
    reported_value: Amount | None = None
    normalized_value: Amount | None = None
    unit: Unit
    origin: Literal["extracted", "calculated", "estimated", "manually_corrected"]
    source: Source | None = None
    missing_reason: Text | None = None
    method: Text | None = None
    input_ids: tuple[UUID, ...] = ()
    supersedes: UUID | None = None
    confidence: Annotated[Decimal, Field(ge=0, le=1)] | None = None
    verification_status: Verification = "unreviewed"

    @field_validator("reported_value", "normalized_value", mode="before")
    @classmethod
    def exact_input(cls, value):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, Decimal))):
            raise ValueError("Use Decimal, integer or decimal string for financial amounts")
        return value

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        definition = CATALOG.get(self.code)
        if definition is None:
            raise ValueError("Unknown metric code")
        if definition.measure == Measure.PER_SHARE and self.unit != "units":
            raise ValueError("EPS must use individual currency units")
        if self.reported_value is None:
            if not self.missing_reason or self.normalized_value is not None:
                raise ValueError("Missing observations require a reason and no normalized amount")
            if self.verification_status == "verified" or self.origin != "extracted":
                raise ValueError("Only unresolved extraction records may be missing")
            return self
        if self.missing_reason:
            raise ValueError("Present values cannot have a missing reason")
        if self.origin in ("extracted", "manually_corrected") and not self.source:
            raise ValueError("A source location is required")
        if self.origin == "extracted" and (not self.original_label or not (self.raw_text or "").strip()):
            raise ValueError("Preserve the reported label and text")
        if self.origin == "manually_corrected" and (
            not self.supersedes or self.supersedes == self.metric_id or not self.method
        ):
            raise ValueError("Corrections need a previous observation and reason")
        if self.origin in ("calculated", "estimated"):
            if not self.input_ids or self.metric_id in self.input_ids or not self.method:
                raise ValueError("Derived amounts need distinct inputs and a method")
            if self.origin == "estimated" and self.verification_status == "verified":
                raise ValueError("Estimates cannot be verified historical figures")
        return self


class Statement(Contract):
    statement_id: UUID = Field(default_factory=uuid4)
    company_id: UUID
    document_id: UUID
    statement_type: StatementType
    reporting_scope: Literal["consolidated", "standalone"]
    period_type: Literal["annual", "quarterly", "other"]
    period_start: date | None = None
    period_end: date
    fiscal_year: Text
    currency: Currency
    reporting_unit: Unit
    accounting_standard: Text | None = None
    version: PositiveIndex = 1
    is_restated: bool = False
    validation_status: Validation = "pending"
    verification_status: Verification = "unreviewed"
    metrics: tuple[Observation, ...] = ()

    @model_validator(mode="after")
    def check_statement(self) -> Self:
        if self.statement_type == StatementType.BALANCE:
            if self.period_start is not None:
                raise ValueError("Balance sheets have an as-of date only")
        elif self.period_start is None or self.period_start >= self.period_end:
            raise ValueError("Income and cash flows need an ordered date range")
        if len({m.code for m in self.metrics}) != len(self.metrics):
            raise ValueError("Only one active observation per metric per statement")
        for metric in self.metrics:
            if CATALOG[metric.code].statement != self.statement_type:
                raise ValueError("Metric belongs to a different statement")
        if self.verification_status == "verified" and (
            not self.metrics or any(m.verification_status != "verified" for m in self.metrics)
        ):
            raise ValueError("Verify the individual observations first")
        return self
