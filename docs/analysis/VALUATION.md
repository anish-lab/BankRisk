# Block C · Valuation methodology

`backend.app.analysis.valuation` is a deterministic, read-only Python/Decimal valuation engine layered over Block A linked forecasts and Stage 3G peer utilities. It performs no live market-data fetches, no database writes, and no lending or investment recommendations. All monetary outputs carry 60-digit intermediate `Decimal` precision rounded half-even to the forecast's `monetary_quantum` (default `0.01`).

## Discounted cash flow (DCF)

### Calculation order

1. **WACC (`compute_wacc`)**
   - `WACC = equity_weight × cost_of_equity + debt_weight × cost_of_debt × (1 − tax_rate)`.
   - Validates `0 <= weights <= 1`, exact `equity_weight + debt_weight == 1`, `cost_of_equity >= 0`, `cost_of_debt >= 0`, and `0 <= tax_rate <= 1`.
   - Zero WACC is permitted only as an explicit input and emits `zero_wacc`.
2. **Projected FCFF (years `t = 1..N`)**
   - `FCFF_t = EBIT_t × (1 − tax_rate_t) + depreciation_t − capex_t − ΔNWC_t`.
   - `depreciation_t` comes from Block A's PPE schedule (no separate amortization schedule is modeled). `capex_t` is positive expenditure magnitude; `ΔNWC_t` is closing minus opening operating working capital.
   - Missing components propagate `null`; never treated as zero.
   - When `EBIT_t < 0` and `tax_rate_t > 0`, the unlevered formula implies a hypothetical tax shield and emits `negative_ebit_tax_shield_assumed`. Negative FCFF emits `negative_fcff`.
3. **Discounting convention**
   - Year-end integer discounting: `discount_factor_t = 1 / (1 + WACC)^t`, `PV_t = FCFF_t × discount_factor_t`.
   - `PV_projected = sum(PV_t)` (`null` if any year is `null`).
4. **Terminal value (two explicit options)**
   - **Perpetual growth (Gordon):** requires `terminal_growth > -1` and strictly `WACC > terminal_growth` (rejects `WACC <= g`). `TV = FCFF_N × (1 + g) / (WACC − g)`. Flags `elevated_terminal_growth` (`g > 5%`), `negative_terminal_growth` (`g < 0`), `narrow_wacc_minus_growth_spread` (`WACC − g < 2%`).
   - **Exit multiple:** requires `exit_multiple >= 0` and `exit_metric` in `{ebitda_proxy, ebit, revenue}` (`ebitda_proxy = operating_profit + depreciation` is flagged `exit_multiple_proxy_metric`). `TV = terminal_metric_N × exit_multiple`. Also computes `implied_perpetual_growth = (TV × WACC − FCFF_N) / (TV + FCFF_N)` when denominator is nonzero and flags out-of-bounds implied growth (`>= WACC` or `<= -1`) or `> 5%`.
   - `PV_TV = TV / (1 + WACC)^N`. Negative TV emits `negative_terminal_value`.
5. **Enterprise value**
   - `EV = PV_projected + PV_TV`. Negative EV is retained and flagged `negative_enterprise_value`.
   - When `EV > 0` and `PV_TV / EV > 80%`, emits `terminal_value_dominates_ev`.
6. **Enterprise-to-equity bridge (`EquityBridgeInputs`)**
   - All six bridge inputs (`total_debt`, `excess_cash`, `non_operating_assets`, `minority_interest`, `preferred_equity`, `other_adjustments`) are **explicitly required**; missing items are never defaulted to zero.
   - `operating_cash` is explicitly excluded from equity value; if both `operating_cash` and `excess_cash` are supplied and opening cash exists, `cash_reconciliation_difference = opening_cash − (operating_cash + excess_cash)` flags `cash_split_differs_from_opening_cash` if nonzero.
   - `Equity Value = EV − total_debt + excess_cash + non_operating_assets − minority_interest − preferred_equity + other_adjustments`.
   - `implied_value_per_share = Equity Value / diluted_shares` only when `diluted_shares > 0` is supplied (with `share_count_unit` documented). Negative equity value is retained and flagged `negative_equity_value`.

## Comparable company valuation (`comparable_valuation`)

- Supports `ev_to_ebitda_proxy` (explicitly `is_proxy=True`), `ev_to_revenue`, `price_to_earnings`, and `price_to_book`.
- Market inputs (`MarketSnapshot`) require explicit `basis`, `valuation_date`, `period_end`, and nonblank `source` provenance. Market cap can be supplied or derived from `share_price × diluted_shares`; enterprise value can be supplied or derived from `market_cap + net_debt + minority_interest + preferred_equity` (only when all four are supplied).
- Reuses Stage 3G `_standard_compatible` (never mixes explicit `IND AS` and `IFRS`) and `_quantile` (exact R-7 linear interpolation). Enforces matching `scope`, `currency`, `standard`, `period_end`, and `valuation_date` within configurable day tolerances (default `0`). Excludes the target company from its own peer set and excludes non-positive/missing denominators or missing market numerators, recording every `ExcludedComparable`.
- `min`, `median`, and `max` require `n >= 1` eligible peers; `q1`, `q3`, and `iqr` require `n >= 3` (`small_peer_group_quartiles_unavailable` otherwise).
- Translates EV multiples into implied equity value only when target `net_debt`, `minority_interest`, and `preferred_equity` are all provided. Computes per-share ranges only when target `diluted_shares > 0`.

## WACC × terminal-growth sensitivity (`dcf_sensitivity`)

- Uses exact integer-offset `Decimal` axes (`ValuationAxis`, capped at `41` points per axis and `400` cells per matrix).
- Reruns `_evaluate_dcf` for every `(wacc, g)` coordinate.
- Invalid points (`WACC <= g`, `g <= -1`) produce `status="invalid"` with an explicit `reason`. Missing forecast outputs produce `status="unavailable"`. Reports `ev_delta_vs_base` when `base_enterprise_value` is supplied.

## Valuation readiness (`valuation_readiness`)

- Wraps Block B `readiness(history, model)` and adds missing WACC, terminal, equity-bridge, and market input lists.
- Classifies all eight methodologies (`dcf_perpetual_growth`, `dcf_exit_multiple`, `dcf_equity_value`, `dcf_per_share`, `comp_ev_to_ebitda_proxy`, `comp_ev_to_revenue`, `comp_price_to_earnings`, `comp_price_to_book`) as `supported`, `provisional`, or `blocked`.
- Tracks provenance counts across validated observed, provisional observed, historical suggestions, manual assumptions, projected complete/incomplete years, and missing forecast inputs.

## Limitations and disclaimer

- Inherits Block A's simplified aggregate forecast (no independent amortization, lease, OCI, FX, deferred-tax, or NCI schedules).
- Comparable valuation depends on external market snapshots with explicit provenance; no live price feed is integrated.
- All outputs are analytical estimates only — never investment advice, fairness opinions, or validated lending/credit approvals.
- Hand-calculated benchmarks live in `tests/unit/test_valuation.py`.
