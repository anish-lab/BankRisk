"""Strict Pydantic API contracts for corporate banking credit assessments (Phase 4 D2)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from backend.app.analysis.credit import (
    CREDIT_DISCLAIMER,
    AggregateStatus,
    RepaymentConvention,
)
from backend.app.analysis.credit_recommendation import RECOMMENDATION_DISCLAIMER
from backend.app.analysis.credit_risk import ECL_DISCLAIMER, PdBasis
from backend.app.analysis.loan_pricing import PRICING_DISCLAIMER
from backend.app.analysis.loan_structuring import (
    LOAN_DISCLAIMER,
    Frequency,
    LoanStructure,
)
from backend.app.schemas.api import APIRequest, APIResponse, ExactDecimalStr

Scope = Literal["consolidated", "standalone"]
AmountUnit = Literal["units", "thousands", "millions", "crores", "billions"]
InputProvenance = Literal[
    "sourced_contractual",
    "hypothetical_assumption",
    "user_supplied",
]
PricingDriver = Literal[
    "lending_rate",
    "cost_of_funds_rate",
    "pd",
    "lgd",
    "operating_cost",
    "economic_capital_ratio",
    "structure",
]
RiskDriver = Literal["pd", "lgd", "ead"]
ResultSection = Literal[
    "creditworthiness",
    "debt-capacity",
    "loan-schedule",
    "affordability",
    "credit-risk",
    "pricing",
    "sensitivity",
    "recommendation",
    "evidence",
]

CREDIT_DISCLOSURES = (
    CREDIT_DISCLAIMER,
    LOAN_DISCLAIMER,
    ECL_DISCLAIMER,
    PRICING_DISCLAIMER,
    RECOMMENDATION_DISCLAIMER,
    "CFADS is explicitly labelled as a proxy (cfads_proxy) where derived from forecasts and retains interest tax shields when tax_rate > 0.",
    "Provisional Ind AS 116 lease simplifications remain active where ROU asset depreciation and lease-principal outflows are unscheduled.",
    "Credit assessment scores and tiers are illustrative only — NOT calibrated ratings, PDs, Basel risk weights, IFRS 9 ECL, or autonomous lending approvals.",
)


class CreditInputPayload(APIRequest):
    value: Decimal
    methodology: str = Field(min_length=1, max_length=1024)
    source_reference: str | None = Field(default=None, max_length=512)
    provenance: InputProvenance = "user_supplied"


class DirectMetricPayload(APIRequest):
    value: Decimal | None = None
    is_proxy: bool = False
    source_note: str = Field(min_length=1, max_length=512)
    provenance: InputProvenance = "hypothetical_assumption"


class ExistingDebtSchedulePayload(APIRequest):
    principal_repayments: dict[date, CreditInputPayload] = Field(default_factory=dict)
    interest_payments: dict[date, CreditInputPayload] = Field(default_factory=dict)
    lease_obligations: dict[date, CreditInputPayload] = Field(default_factory=dict)
    leases_already_in_principal_or_interest: bool = False
    source_note: str = Field(
        default="Explicitly supplied debt schedule", min_length=1, max_length=512
    )


class ProposedFacilityPayload(APIRequest):
    annual_interest_rate: CreditInputPayload
    tenure_years: int = Field(ge=1, le=30)
    repayment_convention: RepaymentConvention = "straight_line_annual"


class BorrowingCapacityPayload(APIRequest):
    min_dscr: CreditInputPayload
    min_interest_coverage: CreditInputPayload
    max_debt_to_ebitda: CreditInputPayload
    min_operating_cash: CreditInputPayload
    proposed_facility: ProposedFacilityPayload
    existing_debt: CreditInputPayload | None = None
    existing_principal_service: CreditInputPayload | None = None
    existing_interest_service: CreditInputPayload | None = None
    existing_lease_obligations: CreditInputPayload | None = None
    cfads_amount: CreditInputPayload | None = None
    cfads_is_proxy: bool = True
    ebitda_amount: CreditInputPayload | None = None
    ebitda_is_proxy: bool = True
    ebit_amount: CreditInputPayload | None = None
    projected_closing_cash_before_new_debt: CreditInputPayload | None = None
    financing_requirement: CreditInputPayload | None = None
    adverse_cfads: CreditInputPayload | None = None
    adverse_ebitda: CreditInputPayload | None = None
    adverse_ebit: CreditInputPayload | None = None
    adverse_closing_cash: CreditInputPayload | None = None


class LoanTermsPayload(APIRequest):
    principal: Decimal = Field(gt=0)
    annual_interest_rate: Decimal = Field(ge=0)
    tenure_months: int = Field(ge=1, le=360)
    frequency: Frequency = "annual"
    origination_date: date
    grace_periods: int = Field(default=0, ge=0)
    structure: LoanStructure = "equal_payment"
    upfront_fee: Decimal = Field(default=Decimal(0), ge=0)
    annual_commitment_fee: Decimal = Field(default=Decimal(0), ge=0)
    monetary_quantum: Decimal = Field(default=Decimal("0.01"), gt=0)
    provenance: InputProvenance = "hypothetical_assumption"


class CovenantsPayload(APIRequest):
    min_dscr: Decimal = Field(default=Decimal("1.25"), gt=0)
    min_interest_coverage: Decimal = Field(default=Decimal("2.50"), gt=0)
    max_debt_to_ebitda: Decimal = Field(default=Decimal("3.50"), gt=0)
    min_operating_cash: Decimal = Field(default=Decimal(0), ge=0)
    forecast_includes_proposed_debt: bool = False


class CollateralPayload(APIRequest):
    market_value: CreditInputPayload
    haircut: CreditInputPayload
    recovery_costs: CreditInputPayload
    recovery_discount_rate: CreditInputPayload | None = None
    recovery_delay_years: Decimal = Field(default=Decimal(0), ge=0)


class ScenarioEclWeightPayload(APIRequest):
    name: str = Field(min_length=1, max_length=128)
    probability: Decimal = Field(ge=0, le=1)
    pd_values: list[Decimal] = Field(min_length=1, max_length=30)
    lgd_values: list[Decimal] = Field(min_length=1, max_length=30)


class RiskAndCollateralPayload(APIRequest):
    pd_values: list[Decimal] | None = Field(default=None, min_length=1, max_length=30)
    pd_basis: PdBasis = "conditional_hazard"
    lgd_values: list[Decimal] | None = Field(default=None, min_length=1, max_length=30)
    collateral: CollateralPayload | None = None
    discount_rates: list[Decimal] | None = Field(
        default=None, min_length=1, max_length=30
    )
    scenario_ecl_weights: list[ScenarioEclWeightPayload] = Field(
        default_factory=list, max_length=8
    )
    risk_sensitivity_driver: RiskDriver | None = None
    risk_sensitivity_values: list[Decimal] = Field(
        default_factory=list, max_length=25
    )
    provenance: InputProvenance = "hypothetical_assumption"
    provenance_note: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def validate_no_lgd_collateral_double_count(self):
        if self.lgd_values is not None and self.collateral is not None:
            raise ValueError(
                "Supply either lgd_values or collateral, not both, to prevent double-counting recovery"
            )
        if (
            self.pd_values is not None
            and self.lgd_values is not None
            and len(self.pd_values) != len(self.lgd_values)
        ):
            raise ValueError("pd_values and lgd_values must share the same length")
        return self


class EconomicsPayload(APIRequest):
    cost_of_funds_rate: CreditInputPayload | None = None
    annual_operating_cost: CreditInputPayload | None = None
    origination_cost: CreditInputPayload | None = None
    tax_rate: CreditInputPayload | None = None
    economic_capital_ratio: CreditInputPayload | None = None
    cost_of_capital_rate: CreditInputPayload | None = None
    target_raroc: CreditInputPayload | None = None
    discount_rate: CreditInputPayload | None = None
    max_rate: Decimal = Field(default=Decimal("0.50"), gt=0, le=Decimal("2.0"))
    pricing_sensitivity_driver: PricingDriver | None = None
    pricing_sensitivity_values: list[str] = Field(default_factory=list, max_length=25)


class CreditConfigCreateRequest(APIRequest):
    company_id: UUID
    name: str = Field(min_length=1, max_length=255)
    scope: Scope
    standard: str | None = Field(default=None, max_length=32)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    period_end: date
    analysis_run_id: UUID | None = None
    forecast_run_id: UUID | None = None
    thresholds: dict[str, Any] = Field(default_factory=dict)
    direct_metrics: dict[str, DirectMetricPayload] = Field(default_factory=dict)
    existing_debt_schedule: ExistingDebtSchedulePayload | None = None
    borrowing_input: BorrowingCapacityPayload | None = None
    proposed_loan: LoanTermsPayload | None = None
    covenants: CovenantsPayload | None = None
    risk_and_collateral: RiskAndCollateralPayload | None = None
    economics: EconomicsPayload | None = None
    scenarios: list[str] = Field(default_factory=list, max_length=8)
    amount_unit: AmountUnit = "units"
    lease_accounting_provisional: bool = False
    change_reason: str = Field(
        default="Initial credit configuration", min_length=1, max_length=1024
    )


class CreditConfigVersionCreateRequest(APIRequest):
    analysis_run_id: UUID | None = None
    forecast_run_id: UUID | None = None
    thresholds: dict[str, Any] = Field(default_factory=dict)
    direct_metrics: dict[str, DirectMetricPayload] = Field(default_factory=dict)
    existing_debt_schedule: ExistingDebtSchedulePayload | None = None
    borrowing_input: BorrowingCapacityPayload | None = None
    proposed_loan: LoanTermsPayload | None = None
    covenants: CovenantsPayload | None = None
    risk_and_collateral: RiskAndCollateralPayload | None = None
    economics: EconomicsPayload | None = None
    scenarios: list[str] = Field(default_factory=list, max_length=8)
    amount_unit: AmountUnit = "units"
    lease_accounting_provisional: bool = False
    change_reason: str = Field(min_length=1, max_length=1024)


class CreditRunSubmitRequest(APIRequest):
    version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class CreditConfigVersionResponse(APIResponse):
    id: UUID
    config_id: UUID
    version: int
    supersedes_id: UUID | None = None
    config_sha256: str
    analysis_run_id: UUID | None = None
    forecast_run_id: UUID | None = None
    thresholds: dict[str, Any]
    existing_debt_schedule: dict[str, Any]
    proposed_loan: dict[str, Any] | None = None
    covenants: dict[str, Any]
    risk_and_collateral: dict[str, Any]
    economics: dict[str, Any]
    scenarios: list[dict[str, Any]]
    amount_unit: AmountUnit = "units"
    change_reason: str
    created_by: UUID | None = None
    created_at: datetime


class CreditConfigResponse(APIResponse):
    id: UUID
    company_id: UUID
    name: str
    scope: Scope
    standard: str | None = None
    currency: str
    period_end: date
    current_version: int
    created_by: UUID | None = None
    created_at: datetime
    versions: list[CreditConfigVersionResponse] = Field(default_factory=list)


class CreditReadinessResponse(APIResponse):
    config_id: UUID
    version: int
    config_sha256: str
    basis: dict[str, Any]
    period_end: date
    amount_unit: AmountUnit = "units"
    ready_for_full_assessment: bool
    has_analysis_run: bool
    has_forecast_run: bool
    has_existing_debt_schedule: bool
    has_proposed_loan: bool
    has_pd_inputs: bool
    has_lgd_or_collateral: bool
    has_bank_economics: bool
    missing_inputs: list[str]
    provenance_summary: dict[str, int]
    limitations: list[str]
    disclosures: list[str]


class CreditJobAcceptedResponse(APIResponse):
    job_id: UUID
    job_type: str
    status: str
    config_id: UUID
    version: int | None = None
    credit_assessment_run_id: UUID | None = None


class CreditAssessmentRunSummaryResponse(APIResponse):
    id: UUID
    config_version_id: UUID
    company_id: UUID
    engine_version: str
    currency: str
    period_end: date
    aggregate_status: AggregateStatus
    aggregate_score: ExactDecimalStr | None = None
    illustrative_tier: str | None = None
    borrowing_capacity_status: str | None = None
    max_affordable_borrowing: ExactDecimalStr | None = None
    total_expected_credit_loss: ExactDecimalStr | None = None
    raroc: ExactDecimalStr | None = None
    break_even_rate: ExactDecimalStr | None = None
    target_raroc_rate: ExactDecimalStr | None = None
    recommendation_status: str | None = None
    created_by: UUID | None = None
    created_at: datetime


class CreditAssessmentRunResponse(CreditAssessmentRunSummaryResponse):
    input_sha256: str
    credit_assessment: dict[str, Any]
    loan_schedule: dict[str, Any] | None = None
    affordability: dict[str, Any] | None = None
    credit_risk: dict[str, Any] | None = None
    pricing: dict[str, Any] | None = None
    sensitivity: dict[str, Any] | None = None
    recommendation: dict[str, Any] | None = None
    disclosures: list[str]
    evidence: dict[str, Any]


class CreditSectionResponse(APIResponse):
    run_id: UUID
    section: ResultSection
    engine_version: str
    currency: str
    period_end: date
    data: dict[str, Any] | None = None
    disclosures: list[str]
