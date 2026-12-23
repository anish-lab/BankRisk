"""Immutable accounting validation records and presentation evidence."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from .analysis import Basis, FieldKey, PreparedField
from .catalog import Contract


class Presentation(Contract):
    """Source-reviewed accounting presentation for one report and period."""

    document_sha256: str
    basis: Basis
    start: date
    end: date
    pages: tuple[int, ...] = Field(min_length=1)
    notes: str = Field(min_length=1)
    income_components_complete: bool = False
    pretax_bridge: (
        Literal["included", "add_signed_exceptional", "subtract_exceptional_expense"]
        | None
    ) = None
    tax_components_complete: bool = False
    profit_after_tax_bridge_complete: bool = False
    equity_components_complete: bool = False
    cash_movement_basis: (
        Literal[
            "before_fx",
            "after_fx",
            "before_fx_with_adjustments",
            "after_fx_with_adjustments",
        ]
        | None
    ) = None
    closing_cash_bridge_complete: bool = False
    other_cash_adjustments_separate: bool | None = None
    cash_balance_comparable: bool = False

    @property
    def closing_adjustment_scope_confirmed(self) -> bool:
        return self.other_cash_adjustments_separate is not None

    @model_validator(mode="after")
    def validate_context(self):
        if self.start >= self.end or any(page <= 0 for page in self.pages):
            raise ValueError(
                "Presentation must have ordered dates and positive source pages"
            )
        if (
            self.cash_movement_basis
            and self.cash_movement_basis.endswith("_with_adjustments")
            and self.other_cash_adjustments_separate
        ):
            raise ValueError(
                "Other adjustments cannot be included in movement and added again at closing"
            )
        return self


class ValidationInput(Contract):
    role: Literal["actual", "expected"]
    coefficient: int
    field: PreparedField
    source_eligible: bool
    rounding_bound: Decimal | None = None


class ValidationResult(Contract):
    validation_id: str
    rule_id: str
    formula_version: str = "1.0"
    formula: str
    target: FieldKey
    status: Literal["PASS", "FAIL", "INSUFFICIENT_DATA", "REVIEW_REQUIRED"]
    actual: Decimal | None = None
    expected: Decimal | None = None
    difference: Decimal | None = None
    tolerance: Decimal | None = None
    rounding_outcome: Literal["exact", "within_rounding", "outside_rounding"] | None = (
        None
    )
    inputs: tuple[ValidationInput, ...]
    input_observation_ids: tuple[str, ...]
    reasons: tuple[str, ...] = ()
    presentation: Presentation | None = None
    source_data_status: Literal["reference_matched", "provisional", "unavailable"]
    expected_origin: Literal["calculated"] = "calculated"
    actual_origin: Literal["extracted", "manually_corrected"] = "extracted"
