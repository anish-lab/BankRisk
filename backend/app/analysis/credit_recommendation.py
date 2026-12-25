"""Explainable corporate credit recommendation combining Blocks A–C (Phase 4 Block C)."""

from typing import Literal

from backend.app.analysis.credit import BorrowingCapacityResult, CreditAssessment
from backend.app.analysis.forecast import ZERO
from backend.app.analysis.loan_pricing import LoanPricingResult
from backend.app.analysis.loan_structuring import AffordabilityResult
from backend.app.schemas.catalog import Contract

RecommendationStatus = Literal[
    "eligible_for_further_review",
    "conditional_review",
    "insufficient_information",
    "outside_illustrative_constraints",
]

RECOMMENDATION_DISCLAIMER = (
    "Explainable decision-support summary ONLY. NOT an autonomous credit approval, "
    "validated credit rating, JPMorgan lending policy, or binding commitment."
)


class CreditRecommendation(Contract):
    status: RecommendationStatus
    is_autonomous_approval: Literal[False] = False
    supporting_reasons: tuple[str, ...] = ()
    binding_constraints: tuple[str, ...] = ()
    failed_affordability_conditions: tuple[str, ...] = ()
    pricing_shortfalls: tuple[str, ...] = ()
    material_missing_inputs: tuple[str, ...] = ()
    potential_mitigations: tuple[str, ...] = ()
    required_followup: tuple[str, ...] = ()
    disclaimer: str = RECOMMENDATION_DISCLAIMER


def build_credit_recommendation(
    *,
    credit: CreditAssessment | None = None,
    capacity: BorrowingCapacityResult | None = None,
    affordability: AffordabilityResult | None = None,
    pricing: LoanPricingResult | None = None,
) -> CreditRecommendation:
    """Synthesize Blocks A–C into a structured, non-autonomous recommendation."""
    supporting: list[str] = []
    binding: list[str] = []
    failed_aff: list[str] = []
    price_gaps: list[str] = []
    missing: list[str] = []
    mitigations: list[str] = []
    followup: list[str] = []
    provisional_seen = False

    # 1. Creditworthiness (Block A)
    if credit is None:
        missing.append("credit_assessment")
    elif credit.aggregate_status == "incomplete":
        missing.extend(credit.readiness.missing_historical_inputs)
        if credit.readiness.incompatible_basis_issues:
            missing.append("incompatible_reporting_basis")
        followup.append("Resolve missing core solvency dimensions before issuing a credit opinion")
    else:
        if credit.aggregate_status == "provisional":
            provisional_seen = True
            followup.append("Confirm provisional accounting basis, lease schedules and proxy inputs")
        if credit.illustrative_tier in ("strong_profile", "satisfactory_profile"):
            supporting.append(f"Illustrative borrower profile: {credit.illustrative_tier}")
        elif credit.illustrative_tier in ("elevated_risk_profile", "stressed_profile"):
            failed_aff.append(f"Weak illustrative borrower profile: {credit.illustrative_tier}")
            mitigations.append("Consider lower facility size, collateral enhancement or tighter covenants")
        if credit.data_quality.status == "deficient":
            missing.append("data_quality_deficient")

    # 2. Borrowing capacity (Block A)
    cap_res = capacity or (credit.borrowing_capacity if credit else None)
    if cap_res is not None:
        if cap_res.binding_constraint:
            binding.append(cap_res.binding_constraint)
        if cap_res.status in ("conditional_incomplete", "unavailable"):
            missing.extend(cap_res.missing_inputs or ("borrowing_capacity",))
            followup.append("Supply complete debt maturity and lease repayment schedules")
        elif cap_res.status == "provisional":
            provisional_seen = True
        if cap_res.funding_exceeds_capacity is True:
            failed_aff.append("financing_requirement_exceeds_borrowing_capacity")
            mitigations.append("Bridge shortfall with equity, subordinated debt or phased capex")
        elif cap_res.funding_exceeds_capacity is False:
            supporting.append("Projected financing requirement sits within illustrative capacity")

    # 3. Loan affordability (Block B) — high profitability NEVER overrides affordability failures!
    if affordability is None:
        missing.append("loan_affordability")
    elif affordability.status == "incomplete_missing_schedule":
        missing.append("existing_debt_repayment_schedule")
        followup.append("Obtain contractual principal, interest and lease schedules")
    elif affordability.status == "partial_uncovered_horizon":
        missing.append(f"forecast_horizon_uncovered_years:{affordability.uncovered_loan_years}")
        followup.append("Extend financial forecast to cover full contractual loan maturity")
    elif affordability.status == "breaches_identified":
        breach_codes = sorted(
            {b for y in affordability.years for b in y.covenant_breaches}
        )
        failed_aff.extend(breach_codes or ["covenant_breach_identified"])
        mitigations.append("Restructure tenure, amortization profile or reduce facility size")
    else:
        supporting.append("No illustrative covenant breaches across evaluated scenarios")

    # 4. Bank profitability & pricing (Block C)
    if pricing is None:
        missing.append("loan_pricing")
    else:
        prof = pricing.proposed_profitability
        if prof.total_risk_adjusted_profit < ZERO:
            price_gaps.append("negative_risk_adjusted_profit")
            mitigations.append("Reprice above break-even rate or tighten collateral/fee structure")
        elif pricing.spread_vs_target_raroc is not None and pricing.spread_vs_target_raroc < ZERO:
            price_gaps.append(
                f"below_target_raroc_spread:{pricing.spread_vs_target_raroc:.6f}"
            )
            mitigations.append(
                f"Consider minimum target-RAROC rate of {pricing.target_raroc_rate}"
            )
        else:
            supporting.append("Proposed pricing meets illustrative profitability threshold")
        if pricing.target_raroc_status == "infeasible":
            price_gaps.append("target_raroc_infeasible_within_bounds")
        if prof.raroc_status != "computed":
            missing.append(f"raroc_{prof.raroc_status}")

    # Strict decision-support hierarchy:
    # 1) Hard affordability / borrowing-capacity / severe risk failures -> outside_illustrative_constraints
    # 2) Material missing inputs (debt schedule, uncovered horizon, missing core dims) -> insufficient_information
    # 3) Pricing shortfalls alone OR provisional assumptions -> conditional_review
    # 4) All clear & non-provisional -> eligible_for_further_review
    if failed_aff:
        status: RecommendationStatus = "outside_illustrative_constraints"
    elif missing:
        status = "insufficient_information"
    elif price_gaps or provisional_seen:
        status = "conditional_review"
    else:
        status = "eligible_for_further_review"

    return CreditRecommendation(
        status=status,
        supporting_reasons=tuple(dict.fromkeys(supporting)),
        binding_constraints=tuple(dict.fromkeys(binding)),
        failed_affordability_conditions=tuple(dict.fromkeys(failed_aff)),
        pricing_shortfalls=tuple(dict.fromkeys(price_gaps)),
        material_missing_inputs=tuple(dict.fromkeys(missing)),
        potential_mitigations=tuple(dict.fromkeys(mitigations)),
        required_followup=tuple(dict.fromkeys(followup)),
    )
