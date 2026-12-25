# Phase 4 Block C · Explainable credit recommendation

`backend.app.analysis.credit_recommendation` synthesizes Block A creditworthiness/borrowing capacity, Block B loan affordability, and Block C bank profitability/pricing into a structured, non-autonomous corporate-banking decision-support summary.

## Status hierarchy

| Status | Trigger condition |
|---|---|
| `outside_illustrative_constraints` | Any hard covenant breach, negative cash after service, bullet maturity stress, borrowing requirement exceeding capacity, or weak borrower profile (`elevated_risk_profile`/`stressed_profile`) |
| `insufficient_information` | Missing core solvency dimensions, incompatible reporting basis, missing debt schedule, uncovered loan horizon, unavailable borrowing capacity, or missing profitability/pricing inputs |
| `conditional_review` | Complete inputs with provisional basis/proxy/lease assumptions, or negative profit / below-target RAROC pricing shortfall |
| `eligible_for_further_review` | Complete, non-provisional, affordable, profitable at/above target, zero hard failures |

**Non-override rule:** High bank profitability or RAROC **never** overrides borrower affordability breaches, borrowing-capacity deficits, or material missing-data failures.

## Structured output

Every `CreditRecommendation` sets `is_autonomous_approval = False` and exposes: `supporting_reasons`, `binding_constraints`, `failed_affordability_conditions`, `pricing_shortfalls`, `material_missing_inputs`, `potential_mitigations`, `required_followup`, and `disclaimer`. Outputs are decision-support summaries only — never autonomous credit approvals, validated ratings, or JPMorgan lending policies.
