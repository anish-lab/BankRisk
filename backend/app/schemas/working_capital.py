"""Immutable Stage 3D working capital and cash flow analysis contracts."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from .analysis import Basis
from .catalog import Contract


class WorkingCapitalPresentation(Contract):
    """Reviewed report-specific presentation confirmations for WC & CF metrics."""

    document_sha256: str
    basis: Basis
    start: date | None = None
    end: date
    pages: tuple[int, ...] = Field(min_length=1)
    notes: str = Field(min_length=1)
    capital_expenditure_sign: Literal["outflow_negative", "outflow_positive"] | None = (
        None
    )
    dividends_paid_sign: Literal["outflow_negative", "outflow_positive"] | None = None
    inventories_zero_confirmed: bool = False
    da_finance_excluded_from_exceptional: bool = False
    contract_balances_excluded_from_owc: bool = True

    @model_validator(mode="after")
    def validate_context(self):
        if self.start is not None and self.start >= self.end:
            raise ValueError("Presentation start date must precede end date")
        if any(page <= 0 for page in self.pages):
            raise ValueError("Presentation source pages must be positive")
        return self


class AnalysisInput(Contract):
    code: str
    role: str
    period_start: date | None = None
    period_end: date
    value: Decimal | None = None
    observation_id: str | None = None
    document_sha256: str | None = None
    field_status: str
    source_status: Literal["reference_matched", "provisional", "unavailable"]


class WorkingCapitalResult(Contract):
    metric_id: str
    metric_code: str
    group: Literal["working_capital", "cash_flow"]
    formula_version: str = "1.0"
    formula: str
    unit: Literal["money", "ratio", "percent", "days", "pattern"]
    basis: Basis
    start: date | None = None
    end: date
    period_days: int | None = None
    is_proxy: bool = False
    value: Decimal | None = None
    pattern_label: str | None = None
    numerator: Decimal | None = None
    denominator: Decimal | None = None
    status: Literal[
        "COMPUTED", "INSUFFICIENT_DATA", "REVIEW_REQUIRED", "NOT_APPLICABLE"
    ]
    data_quality: Literal["validated", "provisional", "unavailable"]
    balance_basis: Literal["as_of", "average_balance", "ending_balance", "flow"]
    inputs: tuple[AnalysisInput, ...]
    input_observation_ids: tuple[str, ...]
    validation_ids: tuple[str, ...] = ()
    validation_statuses: dict[str, str] = Field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    presentation: WorkingCapitalPresentation | None = None
