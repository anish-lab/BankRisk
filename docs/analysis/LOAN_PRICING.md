# Phase 4 Block C · Bank profitability, RAROC & loan pricing

`backend.app.analysis.loan_pricing` computes deterministic 60-digit `Decimal` (`ROUND_HALF_EVEN`) bank-level transaction economics and risk-based pricing directly from Block B `LoanSchedule` and `multi_period_expected_loss` outputs.

## Bank economics (`evaluate_loan_profitability`)

- **Exposure timing:** annual `opening_principal` from `schedule.annual_summary`.
- **Principal repayment** is never treated as revenue; **loan disbursement** is never treated as an operating expense.
- **Loss recognition:** contractual interest and fees minus survival-adjusted `ECL` (`income_basis="contractual_less_ecl"`). Default cash-flow reductions are never applied simultaneously with ECL (zero double counting).
- Per-year equations:
  - `net_interest_income = interest_income − (opening_exposure × cost_of_funds_rate)`
  - `fee_income = periodic_fees + (upfront_fee if year == 1 else 0)`
  - `operating_expense = annual_operating_cost + (origination_cost if year == 1 else 0)`
  - `risk_adjusted_pretax_profit = NII + fee_income − operating_expense − ECL`
  - `risk_adjusted_after_tax_profit = pretax − max(0, pretax) × tax_rate` *(only when `tax_rate` is supplied; otherwise pre-tax basis is labelled)*
  - `allocated_capital = opening_exposure × economic_capital_ratio` *(explicit illustrative input — NOT a Basel regulatory risk weight)*
  - `capital_charge = allocated_capital × cost_of_capital_rate`
  - `economic_profit = profit_basis − capital_charge` *(charge subtracted once here, NEVER in `RAROC` numerator)*

## Summary ratios

- `net_interest_spread = lending_rate − cost_of_funds_rate`
- `nim_proxy = Σ NII / Σ opening_exposure`
- `el_to_exposure = Σ ECL / Σ opening_exposure`
- `RAROC = Σ profit_basis / Σ allocated_capital` (mathematically identical to `(Σ profit_basis / N) / average_allocated_capital`, preserving consistent annual weighting across subannual payment frequencies via `annual_summary`; `null` with `zero_capital` or `capital_unavailable` if zero/missing). `total_allocated_capital` represents cumulative capital-years while `average_allocated_capital` reports the mean annual capital base.
- `npv_profit = Σ (profit_basis_t / (1 + discount_rate)^t)` (when `discount_rate` supplied)

## Risk-based pricing solver (`solve_loan_pricing`)

Uses bounded deterministic bisection (`[0, max_rate]`, default `tol=1e-6`, `max_iter=60`) rerunning `build_amortization_schedule` + `evaluate_loan_profitability` for every candidate rate:
- Solves `break_even_rate` (`total_risk_adjusted_profit >= 0`) and `target_raroc_rate` (`RAROC >= target_raroc`).
- Uses conservative upper-bracket endpoint rounding so cent-quantized repayment schedules meet or exceed the requested profitability threshold.
- Rejects unbracketed targets above `max_rate` explicitly (`status="infeasible"`, flagged `target_raroc_infeasible_within_rate_bounds`).
- Borrower affordability and bank profitability remain strictly separate: a profitable loan can still be unaffordable.

## Limitations

No deal optimization, portfolio optimization, Basel regulatory risk-weight calculation, EIR fee amortization, FTP curves, API, or frontend UI in Block C.
