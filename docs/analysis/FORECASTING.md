# Block A · Linked financial forecasting

`backend.app.analysis.forecast` is a deterministic Python engine. Pass prepared fields to `historical_inputs(fields, basis, end)`, then pass the result and three to five annual assumption mappings to `forecast`. The published analysis snapshot can supply the prepared fields. Use `Input` with `source="manual"`, `status="user_supplied"` and a nonblank methodology to record the rationale for a manual value. Supply `opening_overrides` for missing or explicitly replaced opening amounts. Reconciliation is a mathematical check, while input quality remains on each observation or assumption.

## Eligibility and assumptions

Historical inputs require the exact company, scope, standard, currency and period. Annual flows require a full fiscal interval and balance sheet observations must be uniquely identifiable. Selection requires usable source evidence and exact agreement with the selected normalized value. The engine preserves the full prepared field and its evidence. Unknown standards remain provisional; cross-year revenue growth requires a confirmed standard. Ambiguous or review-required values remain unavailable. Neither the field dictionary nor historical artifacts are modified.

Manual values take precedence. Historical suggestions are opt-in through `use_suggestions=True`; automatic suggestions repeat as explicit run-rate assumptions in each year unless overridden. Supported suggestions use reported annual revenue growth, reported cost of sales over revenue, tax expense over positive pretax profit, and ending receivable/inventory/payable days with the proper denominators. The cost-share suggestion is a proxy that requires checking for depreciation embedded in reported costs. These suggestions describe historical relationships. Forecast operating margin, capex share, depreciation rate, closing debt, interest rate and dividend payout require explicit inputs because the forecast definitions need modeling judgments or presentation confirmation.

Growth, pre-depreciation operating margin, cost of sales share, tax rate, capex share, opening-PPE depreciation rate, three working-capital days inputs, closing interest-bearing debt and interest rate, and payout are annual inputs. Ratios are fractions, days are counts, and balances are in normalized units of the selected currency. The model rejects nonfinite values and binary floats, invalid bounds, and incompatible cost allocation. Percentage tax, depreciation and payout are bounded from zero to one. Revenue growth may fall to minus one.

Opening debt and retained earnings require explicit supported amounts. The existing taxonomy does not separately identify retained earnings. Debt aggregation may depend on current-maturity overlap and lease presentation, so combining borrowing labels is left to the analyst. Opening assets, liabilities and equity totals and their modeled components drive residual *historical* other assets, other liabilities and other equity. These are differences from reported or explicitly sourced opening totals, carried forward unchanged. Missing components leave the corresponding residual unknown. No closing residual is solved to force balance.

## Calculation order

1. Revenue = prior revenue × (1 + growth). Pre-depreciation operating expenses = revenue × (1 − pre-depreciation margin). Cost of sales = revenue × cost share, allocated within those expenses.
2. Receivables = revenue × receivable days ÷ actual fiscal days. Inventory and payables use modeled cost of sales instead of revenue. Operating working capital = receivables + inventory − payables. Increases consume cash.
3. Capex = revenue × capex share. Depreciation = opening PPE × depreciation rate. PPE closes at opening PPE + capex − depreciation. No current-year capex depreciation or disposals are modeled.
4. Net borrowing = assumed closing debt − opening debt. Interest = the average opening and closing debt × interest rate. No other debt raises or financing plugs are calculated.
5. Operating profit = revenue − pre-depreciation expenses − depreciation. Pretax profit = operating profit − interest. Taxes = positive pretax profit × tax rate; no loss tax benefit. Net income = pretax profit − taxes. Dividends = positive net income × payout. Retained earnings closes at opening balance + net income − dividends.
6. CFO = net income + depreciation − increase in operating working capital. CFI = negative capex. CFF = net borrowing − dividends. Net movement = CFO + CFI + CFF. Closing cash = opening cash + net movement. Balance sheet cash uses that same closing amount.
7. Sum closing assets, liabilities and equity from their supported components. Check opening and closing accounting equations, cash rollforward, cash agreement, and retained earnings, PPE and debt schedules. A missing check is null. A failed check exposes the difference; it never triggers repair.

Calculations use a 60-digit Decimal context with half-even rounding on modeled monetary charges, default quantum 0.01 currency units. Opening amounts and debt targets retain their input precision. Interest uses the explicit debt target and no cash sweep, so there is no circular dependency. Negative projected cash is a signed **pre-funding** position, with the shortfall shown separately. Arithmetic completion does not establish liquidity or eliminate the need for a financing decision. Trailing years preserve upstream missing values where they are required.

## Limits and verification

This simplified aggregate model holds non-modeled balances static. It has no independent lease, NCI allocation, other comprehensive income, foreign exchange, acquisition, deferred-tax, equity issuance, asset disposal or other noncash schedules. Consolidated net income flows into the modeled aggregate retained earnings schedule under that simplification. Derive and document manual opening amounts from authorized evidence before using the model. Review comparability and input quality before interpreting results.

The hand-calculated synthetic benchmark and deficiency cases live in `tests/unit/test_forecast.py`. Run `rtk uv run --locked python -m scripts.forecast_eligibility` against the existing ignored Stage 3 corpus to inspect FY2025 opening inputs, existing computed historical metrics, suggestions and incomplete forecast states for each exact basis. The CLI does not write or import financial data.

# Block B · Readiness, scenarios, sensitivity and financing

Block B layers read-only analytical wrappers over the Block A linked forecast without modifying Block A formulas, historical observations or reconciliation checks.

## Forecast readiness (`backend.app.analysis.forecast_readiness`)

`readiness(history, model)` inspects the resolved `Forecast` alongside its `HistoricalInputs` and structurally verifies every null output cell against its upstream dependencies:

- **Historical vs manual separation:** `historical_opening` holds source-backed opening observations; `opening_overrides` holds manual opening balance corrections (`source="manual"`); `annual_assumptions` maps each projected year to its resolved assumption provenance (`historical_suggestion` vs `manual`).
- **Missing inputs and blocked dependencies:** `requirements` lists every missing `opening_balance` or `annual_assumption`, explains whether a historical suggestion is available (without suggesting non-existent suggestions), and enumerates every blocked statement, schedule and reconciliation path (`BlockedProjection`).
- **Reconciliation gate:** `failed_reconciliations` separates arithmetic imbalances from missing-input gaps; `complete` is true only when every projected year has status `complete`.

## Scenario analysis (`backend.app.analysis.forecast_scenarios`)

- Supports `base`, `optimistic`, `pessimistic` and `custom` scenarios via `Scenario`, with independent annual assumption dicts and explicit `use_suggestions` opt-in.
- `compare_scenarios` validates distinct names and a common horizon, reruns `forecast()` independently for each scenario, attaches `readiness()` and `funding_requirements()`, and projects comparable annual metrics (`revenue`, `operating_profit`, `net_income`, `operating_cash_flow`, `investing_cash_flow`, `financing_cash_flow`, `net_cash_movement`, `closing_cash`, `debt`, `funding_gap`, `incremental_funding`, `cumulative_funding`, `cfads_proxy`).
- `illustrative_scenarios(base)` provides editable, explicitly labelled templates (±5 percentage points revenue growth, ±2 points pre-depreciation operating margin, ∓1 point interest rate on supplied base inputs only). Shifted values are clamped to valid domain bounds (`growth >= -1`, `margin <= 1`, `interest >= 0`) with any clamping disclosed in each input's `methodology`.

## Sensitivity analysis (`backend.app.analysis.forecast_scenarios`)

- `sensitivity(history, base, axes, outcome, ...)` supports one-variable sweeps and two-variable matrices across `revenue_growth`, `operating_margin_before_depreciation`, `interest_rate`, `capex_share`, `receivable_days`, `inventory_days` and `payable_days` (single year or all years).
- Axes use exact integer-offset `Decimal` increments capped at 41 points per axis and 400 cells per matrix. Every cell reruns the full linked `forecast()` and `funding_requirements()` models.
- Absolute change is `value - base_value`. Percentage change is `(value - base_value) / |base_value| × 100` to preserve directional sign when `base_value < 0`; zero denominators remain `null` with `percentage_unavailable_reason="Base outcome is zero"`. Invalid assumption values produce `status="invalid"`; missing outcomes produce `status="unavailable"`.
- `rank_impacts(results)` ranks compatible single-variable tests (common outcome, period, baseline forecast and minimum cash floors) by maximum `|absolute_change|`, excluding unbalanced cells.

## Financing requirements (`backend.app.analysis.forecast_scenarios`)

- `funding_requirements(model, minimum_cash)` evaluates each projected year against a nonnegative exact `Decimal` operating cash floor (default `0`). No funding is ever injected back into the forecast statements.
- `surplus_or_shortfall = closing_cash - minimum_cash`; `annual_gap = max(0, -surplus_or_shortfall)`.
- `cumulative_funding` tracks the running high-water mark of `annual_gap`; `incremental_funding = max(0, annual_gap - prior_peak)`. Because prior external raises are not injected into subsequent unfunded projections, high-water tracking prevents double counting across multi-year shortfalls and recovery periods (assuming prior raises sit unremunerated in cash with no repayment/sweep and **excluding incremental financing costs** such as interest on raised funding or issuance fees).
- `peak_requirement` is the horizon high-water mark (`null` if any year's cash is unknown). `first_shortfall` identifies the first fiscal year-end with `annual_gap > 0` (`shortfall_timing="unknown"` if an earlier year is null). No monthly cash runway is inferred from annual data.
- `borrowing_treatment` distinguishes explicit `scheduled_net_borrowing` (any year `net_borrowing > 0`) from `no_positive_net_borrowing` and `unknown`.
- `cfads_proxy = operating_cash_flow + interest + investing_cash_flow`. Because modeled taxes are computed on `pretax_profit = operating_profit - interest`, adding back `interest` does not remove the interest tax shield when `tax_rate > 0` and `pretax_profit > 0`. Neither `cfads_proxy` nor high-water funding requirements represents a validated lending decision, repayment capacity guarantee or credit approval.

## Block B limits and verification

All Block B calculations inherit Block A's 60-digit `Decimal` context, static non-modeled balance sheet residuals, and corpus eligibility gaps. Real-company readiness against FY2025 shows all eight bases remain incomplete without manual opening debt, retained earnings and modeling assumptions. Hand-calculated benchmarks and edge cases live in `tests/unit/test_forecast_scenarios.py`.
