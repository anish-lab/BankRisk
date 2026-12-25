# Corporate loan deal structuring

`backend.app.analysis.deal_structuring.search_deals(DealSearch(...))` evaluates analyst-defined corporate facilities with the existing amortization, affordability, collateral, loss and profitability engines. It returns typed Decimal results in the declared monetary unit. Policy settings and reference lending assumptions are illustrative. Outputs support analyst review and carry no authority to approve or price a loan.

## Search and decision rules

- `GridRange(start=...)` fixes an input. Set `stop` and `step` for an inclusive exact grid. The final increment must reach `stop`. Frequency and structure use ordered, unique choices. Tenure is in months, grace in scheduled payment periods, and rates are fractions. Principal, upfront fees and annual commitment fees must match the monetary quantum.
- The Cartesian order is principal, rate, tenure, frequency, structure, grace, upfront fee, annual commitment fee, collateral share. The last axis varies fastest. The engine visits the first `evaluation_limit` combinations, defaults to 100 and caps the limit at 1,000. Invalid contractual combinations count as evaluated. The evaluated fraction and truncation flag describe that discrete search. A prefix may miss entire parts of the grid. Numeric ranges are indexed without materializing their values.
- Net funding is principal less the upfront fee. Principal is tested separately against the maximum requested facility and any bank exposure cap. A smaller net amount is explicitly partial funding. It cannot enter the feasible frontier.
- Every supplied scenario is evaluated. The request can require named scenarios and a pessimistic scenario. Required years are the years with scheduled facility payments. DSCR, interest coverage, leverage and minimum cash are tested by scenario and year. Optional bank limits cover annualized RAROC, total economic profit, undiscounted lifetime ECL, opening exposure, effective collateral coverage, rate, tenure and principal concentration in the final contractual year. Each check records the actual, threshold, direction, signed headroom, status and applicable period.
- A known hard breach is **infeasible**, even when information is also missing. **Incomplete** means there was no known breach but at least one material input, required check or calculation is unavailable. **Invalid** identifies an unusable contractual combination or evaluation input. Only **feasible** candidates have satisfied every required check with supported inputs. A missing schedule, unsupported credit curve or missing forecast year cannot qualify.

## Financial treatment and provenance

Use an annual forecast that excludes the proposed facility and includes baseline operating, investing and existing-debt cash flows. An explicit declaration is required before any overlay. Origination must match the forecast opening date, and the candidate payment years must align to forecast and funding year ends. All supplied forecasts use the same reporting basis and currency. Supply monetary inputs in the same unit as the scenarios. The search result carries the original request, scenarios, documented policy, assumptions and exposure curves.

The facility is a single draw at origination. Adjusted closing cash equals baseline closing cash plus net draw less **cumulative** modeled principal, interest and periodic fees through that year. The cash adjustment carries forward from year one. Existing debt service is already reflected in baseline cash and is counted once in the DSCR denominator, using the explicit existing debt and lease schedule. Existing debt in the baseline balance sheet is used for leverage, with the candidate's closing principal added. Forecast CFADS is a disclosed proxy unless explicit scenario-specific CFADS is supplied. Analysts can require explicit CFADS. Missing observations stay unavailable.

The overlay leaves operating and investing assumptions unchanged. It assumes those baseline cash flows already include any relevant project spending. It does not model the tax effects of new interest, changes in dividends, revolver draw patterns, internal redeployment of cash or additional financing. Year-end cash does not establish intrayear liquidity. The inherited bank methodology uses annual opening exposures and full-year buckets. Stub-year ECL and profitability can be inspected as indicative values, but cannot satisfy hard bank checks without supported proration.

PD and LGD curves are sliced to the candidate's annual payment horizon. Short curves block ECL and profitability. The declared PD basis governs survival adjustment. A collateral allocation assigns a share of disclosed market value to the deal, retains the specified recovery costs, and uses haircut-, cost- and delay-adjusted recovery. Allocations use implied LGD for each opening exposure. Fixed collateral can support a coverage check while using separately supplied LGD. Coverage is capped recovery divided by opening principal. Explicitly labelled hypothetical PD and LGD may demonstrate the methodology. List missing actual underwriting information in `unresolved_inputs` to preserve conditional status.

Fixed-rate candidates call the direct bank profitability evaluator. For full-year buckets, annualized RAROC divides total risk-adjusted profit by the sum of annual opening-exposure-based allocated capital. This weights annual returns by their allocated capital. Lender tax on positive risk-adjusted profit is separate from borrower cash service. If lender tax is absent the bank result is pre-tax. The borrower overlay adds no incremental tax benefit.

## Pareto frontier and alternatives

| Objective | Direction | Unit |
| --- | --- | --- |
| Contractual interest plus all fees | Minimize | Declared monetary unit |
| Annualized RAROC | Maximize | Fraction |
| Worst required period DSCR less the configured minimum | Maximize | Multiple |
| Undiscounted lifetime ECL | Minimize | Declared monetary unit |
| Scheduled principal in the final contractual year divided by original principal | Minimize | Fraction |

A candidate dominates another when it is no worse on all five objectives and better on at least one. Equal vectors keep the earliest evaluated candidate as the frontier representative. The full candidate list still exposes duplicates and rejected cases. Pairwise comparison is quadratic in the feasible set, bounded by the evaluation cap. Up to 12 scenarios and 360 contractual payment periods per candidate are supported.

The cost, bank-return and risk alternatives prioritize cost, RAROC and ECL respectively. The risk alternative uses maturity concentration as its first tie-breaker. Each alternative links to its candidate's terms, checks, evidence and scenario rows, and reports the gap from the best frontier value on each objective. A balanced alternative is available only with analyst-supplied nonnegative weights. It minimizes the sum of weighted gaps normalized by each objective's observed frontier range. Constant objectives contribute zero. Remaining ties resolve in grid order. If the feasible set is empty there are no alternatives.

## Reproduce the verification

Run the independently calculated synthetic grid and reconciliation tests:

```powershell
rtk uv run --locked python -m pytest -q tests/unit/test_deal_structuring.py
```

The main fixture sweeps rates of 5%, 10% and 15% and tenures of 12 and 24 months on equal-principal debt. It produces two feasible frontier candidates out of six. The 10%, two-year deal costs 18 units and yields ECL of 1.788 and economic profit of 5.212. The one-year deal at the same rate fails the minimum DSCR despite positive bank profit. Other fixtures cover exact caps, partial funding, duplicate objective vectors, stressed scenarios, collateral recovery and invalid or truncated grids.

For the Wipro demonstration, the ignored local runner uses the existing private reference forecast and explicitly hypothetical Phase 4 lending inputs:

```powershell
rtk uv run --locked python -m data.analysis.d1.run_deal_reference
```

To reconstruct it in a workspace with authorized inputs, convert `wipro_indas_fy2025_reference.json` using the same `historical_inputs`, `illustrative_scenarios` and `compare_scenarios` path as `scripts/run_reference_case.py`. Set the Phase 4 notional and fee, rates of 8.28%, 9.00% and 9.72%, tenures of 48 and 60 months, and all three repayment structures. Apply the illustrative 15% RAROC floor and zero economic-profit floor. Omit the actual existing-debt schedule and record actual PD, LGD, ratings and collateral as unresolved while supplying the explicitly hypothetical curves. This evaluated all 18 points, with 12 incomplete and six infeasible. There were no feasible offers. The private reference, runner and reports remain local.
