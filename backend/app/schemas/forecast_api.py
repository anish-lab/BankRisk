"""Strict Pydantic API contracts for forecasting, scenarios, funding and valuation (Block D3)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, model_validator

from backend.app.analysis.forecast import ASSUMPTIONS, OPENING
from backend.app.analysis.forecast_scenarios import Metric, ScenarioKind
from backend.app.analysis.valuation import ExitMetric, TerminalMethod
from backend.app.schemas.api import APIRequest, APIResponse, ExactDecimalStr

Scope = Literal["consolidated", "standalone"]
SensitivityAssumption = Literal[
    "revenue_growth",
    "operating_margin_before_depreciation",
    "interest_rate",
    "capex_share",
    "receivable_days",
    "inventory_days",
    "payable_days",
]

FORECAST_DISCLOSURES = (
    "CFADS is explicitly labelled as a proxy (cfads_proxy) and does not strip out the interest tax shield when tax_rate > 0 and pretax_profit > 0.",
    "High-water funding requirements assume prior external raises sit unremunerated in cash with no repayment/sweep and exclude incremental financing/issuance costs.",
    "Neither cfads_proxy nor funding requirements establishes a validated lending decision or credit approval.",
    "Lease-inclusive debt avoids balance-sheet/interest double counting, but ROU asset depreciation and lease-principal payments are not separately scheduled under Block A; affected outputs remain provisional.",
)
VALUATION_DISCLOSURES = (
    "Analytical valuation estimate only; not investment advice, a fairness opinion, or a lending/credit approval.",
    "Illustrative scenario-based valuations are NOT market-calibrated unless backed by sourced market snapshots with explicit valuation dates.",
    "Equity-bridge components are never defaulted to zero; missing items leave equity value and per-share outputs unavailable.",
)


class ManualInputPayload(APIRequest):
    value: Decimal
    methodology: str = Field(min_length=1, max_length=1024)
    source_reference: str | None = Field(default=None, max_length=512)


class ScenarioConfigPayload(APIRequest):
    name: str = Field(min_length=1, max_length=128)
    kind: ScenarioKind
    annual: list[dict[str, ManualInputPayload]] = Field(min_length=3, max_length=5)
    use_suggestions: bool = False
    illustration: str | None = Field(default=None, max_length=512)

    @model_validator(mode="after")
    def validate_assumption_keys(self):
        invalid = {
            k for year in self.annual for k in year if k not in ASSUMPTIONS
        }
        if invalid:
            raise ValueError(f"Unsupported assumption keys: {sorted(invalid)}")
        return self


class ForecastConfigCreateRequest(APIRequest):
    company_id: UUID
    name: str = Field(min_length=1, max_length=255)
    scope: Scope
    standard: str | None = Field(default=None, max_length=32)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    opening_end: date
    analysis_run_id: UUID | None = None
    use_suggestions: bool = True
    monetary_quantum: Decimal = Field(default=Decimal("0.01"), gt=0)
    opening_overrides: dict[str, ManualInputPayload] = Field(default_factory=dict)
    annual_assumptions: list[dict[str, ManualInputPayload]] = Field(
        min_length=3, max_length=5
    )
    scenarios: list[ScenarioConfigPayload] = Field(default_factory=list, max_length=8)
    use_illustrative_scenarios: bool = False
    minimum_cash: list[Decimal] | None = None
    change_reason: str = Field(
        default="Initial forecast configuration", min_length=1, max_length=1024
    )

    @model_validator(mode="after")
    def validate_keys(self):
        bad_open = set(self.opening_overrides) - OPENING.keys()
        if bad_open:
            raise ValueError(f"Unsupported opening overrides: {sorted(bad_open)}")
        bad_ann = {
            k for y in self.annual_assumptions for k in y if k not in ASSUMPTIONS
        }
        if bad_ann:
            raise ValueError(f"Unsupported annual assumptions: {sorted(bad_ann)}")
        if self.minimum_cash is not None and len(self.minimum_cash) != len(
            self.annual_assumptions
        ):
            raise ValueError("minimum_cash length must match forecast horizon")
        if self.minimum_cash is not None and any(v < 0 for v in self.minimum_cash):
            raise ValueError("minimum_cash values must be non-negative")
        return self


class ForecastConfigVersionCreateRequest(APIRequest):
    analysis_run_id: UUID | None = None
    use_suggestions: bool = True
    monetary_quantum: Decimal = Field(default=Decimal("0.01"), gt=0)
    opening_overrides: dict[str, ManualInputPayload] = Field(default_factory=dict)
    annual_assumptions: list[dict[str, ManualInputPayload]] = Field(
        min_length=3, max_length=5
    )
    scenarios: list[ScenarioConfigPayload] = Field(default_factory=list, max_length=8)
    use_illustrative_scenarios: bool = False
    minimum_cash: list[Decimal] | None = None
    change_reason: str = Field(min_length=1, max_length=1024)


class SensitivityAxisPayload(APIRequest):
    assumption: SensitivityAssumption
    start: Decimal
    stop: Decimal
    step: Decimal = Field(gt=0)
    year: int | None = Field(default=None, ge=1, le=5)


class ForecastSensitivitySpec(APIRequest):
    scenario_name: str = Field(min_length=1, max_length=128)
    axes: list[SensitivityAxisPayload] = Field(min_length=1, max_length=2)
    outcome: Metric
    year: int | None = Field(default=None, ge=1, le=5)


class ForecastRunSubmitRequest(APIRequest):
    version: int | None = Field(default=None, ge=1)
    sensitivities: list[ForecastSensitivitySpec] = Field(
        default_factory=list, max_length=4
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ValuationAxisPayload(APIRequest):
    start: Decimal
    stop: Decimal
    step: Decimal = Field(gt=0)


class MarketSnapshotPayload(APIRequest):
    company: str = Field(min_length=1, max_length=255)
    scope: Scope
    standard: str | None = Field(default=None, max_length=32)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    valuation_date: date
    period_end: date
    source: str = Field(min_length=1, max_length=512)
    share_price: ManualInputPayload | None = None
    diluted_shares: ManualInputPayload | None = None
    market_cap: ManualInputPayload | None = None
    net_debt: ManualInputPayload | None = None
    minority_interest: ManualInputPayload | None = None
    preferred_equity: ManualInputPayload | None = None
    enterprise_value: ManualInputPayload | None = None


class ComparableCompanyPayload(APIRequest):
    market: MarketSnapshotPayload
    revenue: ManualInputPayload | None = None
    ebitda_proxy: ManualInputPayload | None = None
    net_income: ManualInputPayload | None = None
    book_equity: ManualInputPayload | None = None


class ValuationRunSubmitRequest(APIRequest):
    company_id: UUID
    forecast_run_id: UUID | None = None
    scenario_name: str | None = Field(default=None, max_length=128)
    valuation_nature: Literal[
        "illustrative_scenario_based", "market_calibrated"
    ] = "illustrative_scenario_based"
    valuation_date: date | None = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    wacc: dict[str, ManualInputPayload] | None = None
    terminal_method: TerminalMethod = "perpetual_growth"
    exit_metric: ExitMetric = "ebitda_proxy"
    terminal: dict[str, ManualInputPayload] | None = None
    equity_bridge: dict[str, ManualInputPayload] = Field(default_factory=dict)
    sensitivity_wacc_axis: ValuationAxisPayload | None = None
    sensitivity_growth_axis: ValuationAxisPayload | None = None
    target_comparable: ComparableCompanyPayload | None = None
    peer_comparables: list[ComparableCompanyPayload] = Field(
        default_factory=list, max_length=25
    )
    max_period_gap_days: int = Field(default=0, ge=0, le=366)
    max_valuation_date_gap_days: int = Field(default=0, ge=0, le=90)
    allow_unconfirmed_standard: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


# ---- Responses ----
class ForecastConfigResponse(APIResponse):
    id: UUID
    company_id: UUID
    name: str
    scope: Scope
    standard: str | None
    currency: str
    opening_end: date
    horizon_years: int
    methodology_version: str
    current_version: int
    created_by: UUID | None
    created_at: datetime


class ForecastConfigVersionResponse(APIResponse):
    id: UUID
    config_id: UUID
    version: int
    supersedes_id: UUID | None
    config_sha256: str
    analysis_run_id: UUID | None
    use_suggestions: bool
    monetary_quantum: ExactDecimalStr
    opening_overrides: dict[str, Any]
    annual_assumptions: list[dict[str, Any]]
    scenarios: list[dict[str, Any]]
    minimum_cash: list[str] | None
    change_reason: str
    created_by: UUID | None
    created_at: datetime


class ForecastReadinessResponse(APIResponse):
    config_id: UUID
    version: int
    complete: bool
    historical_opening_keys: list[str]
    historical_suggestion_keys: list[str]
    requirements: list[dict[str, Any]]
    failed_reconciliations: list[dict[str, Any]]
    disclosures: list[str] = Field(default_factory=lambda: list(FORECAST_DISCLOSURES))


class ForecastScenarioSummaryResponse(APIResponse):
    id: UUID
    scenario_name: str
    scenario_kind: ScenarioKind
    complete: bool
    has_unbalanced: bool
    peak_funding_requirement: ExactDecimalStr | None
    first_shortfall_date: date | None
    shortfall_timing: str
    borrowing_treatment: str
    comparison: list[dict[str, Any]]


class ForecastRunResponse(APIResponse):
    id: UUID
    config_version_id: UUID
    input_sha256: str
    engine_version: str
    status: str
    complete: bool
    has_unbalanced: bool
    created_by: UUID | None
    created_at: datetime
    scenarios: list[ForecastScenarioSummaryResponse] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=lambda: list(FORECAST_DISCLOSURES))


class ValuationRunResponse(APIResponse):
    id: UUID
    company_id: UUID
    forecast_run_id: UUID | None
    scenario_result_id: UUID | None
    input_sha256: str
    methodology_version: str
    valuation_nature: str
    valuation_date: date | None
    currency: str
    status: str
    wacc: ExactDecimalStr | None
    enterprise_value: ExactDecimalStr | None
    equity_value: ExactDecimalStr | None
    implied_value_per_share: ExactDecimalStr | None
    assumptions: dict[str, Any]
    dcf: dict[str, Any] | None
    comparables: list[dict[str, Any]] | None
    sensitivity: dict[str, Any] | None
    readiness: dict[str, Any]
    created_by: UUID | None
    created_at: datetime
    disclosures: list[str] = Field(default_factory=lambda: list(VALUATION_DISCLOSURES))


class JobAcceptedResponse(APIResponse):
    job_id: UUID
    job_type: str
    status: str
    idempotency_key: str | None = None
