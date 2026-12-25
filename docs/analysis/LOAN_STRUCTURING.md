# Phase 4 Block B · Loan structuring & borrower affordability

`backend.app.analysis.loan_structuring` constructs exact 60-digit `Decimal` (`ROUND_HALF_EVEN`) corporate loan schedules and evaluates scenario-aware borrower affordability without modifying upstream forecasts or double-counting obligations.

## Loan terms & conventions

- Supported structures: `equal_payment` (annuity), `equal_principal`, and `interest_only_bullet`.
- Frequencies: `monthly` (`12/yr`), `quarterly` (`4/yr`), `semi_annual` (`2/yr`), `annual` (`1/yr`). `tenure_months` must divide evenly into the selected payment interval.
- Periodic rate convention: nominal annual fixed rate divided by payments per year (`r = annual_interest_rate / m`).
- **Principal grace periods:** `principal_repayment = 0`, interest is **always paid in cash** (zero silent capitalization).
- **Rounding residual:** final payment sets `principal = opening_principal`, guaranteeing `closing_principal == 0` and `principal_reconciliation_diff == 0`.
- **Fees:** `upfront_fee` is deducted from Year-1 net proceeds (`principal - upfront_fee`); `annual_commitment_fee` is allocated evenly across each period.

## Borrower affordability (`assess_loan_affordability`)

- Rejects overlaying a loan schedule onto a forecast flagged `forecast_includes_proposed_debt=True` (prevents double counting).
- Requires explicit `ExistingDebtSchedule` inputs (reusing Block A's `leases_already_in_principal_or_interest` guard). Missing schedules return `status="incomplete_missing_schedule"`.
- Distinguishes contractual affordability (`combined_debt_service`, `dscr`, `interest_coverage`, `post_loan_debt_to_ebitda_proxy`, covenant breaches) from projected cash balances (`cash_after_proposed_service`).
- Loans extending beyond the forecast horizon return `status="partial_uncovered_horizon"` with explicit `uncovered_loan_years` — never unconditional affordability.
- Flags `bullet_maturity_concentration` and `bullet_maturity_refinancing_required` when final-year bullet principal exceeds available cash.

## Limitations

Illustrative decision-support model only; no binding term sheets, floating-rate resets, prepayment penalties, fee amortization (EIR), pricing/RAROC, or deal optimization.
