"""Immutable Stage 3C financial ratio contracts and presentation context."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from .analysis import Basis
from .catalog import Contract


class RatioPresentation(Contract):
    """Reviewed report-specific presentation confirmations for ratio inputs."""

    document_sha256: str
    basis: Basis
    start: date | None = None
    end: date
    pages: tuple[int, ...] = Field(min_length=1)
    notes: str = Field(min_length=1)
    current_debt_maturities_overlap: (
        Literal["included_in_current_borrowings", "separate", "not_applicable"] | None
    ) = None
    interest_paid_sign: Literal["outflow_negative", "outflow_positive"] | None = None
    current_investments_liquid: bool = False
    inventories_zero_confirmed: bool = False
    tax_components_complete: bool = False
    da_finance_excluded_from_exceptional: bool = False

    @model_validator(mode="after")
    def validate_context(self):
        if self.start is not None and self.start >= self.end:
            raise ValueError("Presentation start date must precede end date")
        if any(page <= 0 for page in self.pages):
            raise ValueError("Presentation source pages must be positive")
        return self


class RatioInput(Contract):
    code: str
    role: str
    period_start: date | None = None
    period_end: date
    value: Decimal | None = None
    observation_id: str | None = None
    document_sha256: str | None = None
    field_status: str
    source_status: Literal["reference_matched", "provisional", "unavailable"]


class RatioResult(Contract):
    ratio_id: str
    metric_code: str
    category: Literal[
        "profitability", "liquidity", "leverage", "coverage", "efficiency"
    ]
    formula_version: str = "1.0"
    formula: str
    unit: Literal["ratio", "percent", "multiple", "money"]
    basis: Basis
    start: date | None = None
    end: date
    is_proxy: bool = False
    value: Decimal | None = None
    numerator: Decimal | None = None
    denominator: Decimal | None = None
    status: Literal[
        "COMPUTED", "INSUFFICIENT_DATA", "REVIEW_REQUIRED", "NOT_APPLICABLE"
    ]
    data_quality: Literal["validated", "provisional", "unavailable"]
    balance_basis: Literal["as_of", "average_balance", "ending_balance", "flow"]
    inputs: tuple[RatioInput, ...]
    input_observation_ids: tuple[str, ...]
    validation_ids: tuple[str, ...] = ()
    validation_statuses: dict[str, str] = Field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    presentation: RatioPresentation | None = None
