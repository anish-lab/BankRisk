# Counterfactual credit advisor

`advise_credit(AdvisorRequest(...))` evaluates an original facility and identifies what must change to clear its hard constraints. It uses the same contractual schedule, borrower affordability, expected-loss and bank profitability engines as [deal structuring](DEAL_STRUCTURING.md). The output is a deterministic comparison of modeled interventions for analyst review.

## Diagnostics and isolated requirements

Each failed or unavailable check records its threshold, modeled actual, direction, scenario, fiscal year and supporting figures. Absolute shortfall is the negative signed headroom. Relative shortfall divides that gap by the absolute threshold when the threshold is nonzero. Unavailable checks have no numeric shortfall. An invalid loan or intervention retains its validation reason. A missing forecast year exposes the required checks and their thresholds with unavailable actuals.

| Constraint | Isolated requirement |
| --- | --- |
| Minimum DSCR (d), positive service (S), CFADS (C) | Additional CFADS is (dS-C). If (d) and (C) are positive, service reduction is (S-C/d). The resulting service must be positive. |
| Minimum interest coverage (i), positive interest (I) | Additional EBIT is (iI-EBIT). Negative EBIT increases the requirement. |
| Maximum leverage (l), debt (D), positive EBITDA proxy (E) | Debt reduction is (D-lE). If (l>0), required incremental EBITDA is (D/l-E). |
| Minimum cash | Floor less modeled closing cash after service. |
| Minimum effective collateral coverage | Coverage gap multiplied by opening exposure. The amount is effective net recovery, with any nominal collateral subject to valuation, haircut, liens, costs and timing. |
| Maximum lifetime ECL | Modeled undiscounted loss less the limit. The gap does not prescribe PD or LGD edits. |
| Minimum annualized RAROC | Multiply the RAROC gap by the sum of annual allocated capital to obtain required profit uplift. The advisor also reports the lowest evaluated rate-only replacement that passes the RAROC check, when available. |
| Minimum economic profit | Economic-profit shortfall with capital charges fixed. |

For bank profit gaps, required funding or operating cost savings are stated as the profit contribution after applicable lender tax. The corresponding gross reduction depends on its timing and tax treatment. A zero or negative denominator provides no usable ratio-based intervention. The tested RAROC rate is a discrete result, with the other loan terms fixed. It may breach another constraint, and a blank result means the evaluated rate-only alternatives did not establish a qualifying rate. The advisor does not solve for a continuous optimum.

## Contractual changes and ranking

Provide an original `LoanTerms`, a Block A assessment and optionally a permitted `DealGrid`. Grid axes contain replacement choices. Unchanged terms retain the original values. Locked inputs are excluded from enumeration. The advisor checks single-variable changes first, then combinations up to `max_changes`, in a fixed lever order. The evaluation limit applies to the total across contractual and operating cases. Explicit operational cases consume that budget first. The original proposal is evaluated separately. Invalid combinations count toward the bound, and coverage describes the tested fraction only.

Each record links the original and revised terms, full metric outputs, signed checks and underlying financing coverage. It distinguishes checks that passed after revision, checks that still fail, new failures and unavailable comparisons. A check retired by a shorter loan is not counted as an evidenced pass. The revised classification comes from Block A, including any newly introduced failures and the original funding requirement. A partial loan cannot qualify as a full financing solution.

Numeric change distance divides the absolute change by the furthest permitted endpoint from the original on that axis. Categorical switches and the addition of a previously unspecified collateral allocation count as one unit on their own axes. With an explicit cost for every enabled lever, the advisor ranks feasible deals by the sum of normalized change distances multiplied by their costs. Ties follow the original enumeration order. Without costs it returns feasible nondominated change vectors, retaining distinct tied alternatives. The returned indices reference the contractual list. Operating cases remain separate and unranked.

## Operating cases and equity

An `OperationalCase` supplies explicitly hypothetical, manually sourced **absolute** forecast assumptions by scenario and fiscal end. Supported changes cover revenue growth, operating margin before depreciation, receivable, inventory or payable days and capex share. The advisor reruns the existing linked financial forecast with the original basis, precision, funding floors and unaffected assumptions. It recalculates CFADS rather than reusing a stale manual override for changed operations. If the policy disallows a CFADS proxy, the revised case remains incomplete until supported CFADS is available.

An explicitly funded equity contribution at origination increases pro forma opening cash, assets and paid-in equity by the same amount. The result reports the origination financing cash flow separately from subsequent annual financing flows, which exclude that receipt. Historical observations and opening retained earnings stay intact. The counterfactual reports combined funding and passes the remaining loan funding requirement to Block A. This assumes the equity proceeds are available and incremental to the supplied opening forecast. Operating and equity cases use the original loan terms and do not automatically combine with contractual changes.

Original and revised year-end cash and debt use Block A's cumulative facility overlay, which excludes an incremental borrower tax shield. Cash service, interest and fees are counted once on a facility-excluding forecast. The lender uses its own tax and allocated-capital assumptions. Annual forecasts do not establish intrayear liquidity. Stub-year bank results remain indicative and cannot clear hard bank checks under the full-year pricing methodology.

## Missing evidence

Information requests group contractual principal, interest and lease schedules, aligned forecast periods, cash-flow support, risk curves, rating and collateral evidence. Requests list their affected checks and explain why the underlying evidence matters. The ordering prioritizes the number of currently unavailable hard checks affected. Hypothetical inputs can produce indicative values while an outstanding request for actual evidence still prevents unconditional feasibility. Supplying evidence permits re-evaluation and does not predict the eventual outcome.

## Reproduce the examples

```powershell
rtk uv run --locked python -m pytest -q tests/unit/test_counterfactual_credit.py tests/unit/test_deal_structuring.py
```

The synthetic 120-unit, 10% facility has 132 of annual service at 12 months. To meet 1.6× DSCR with 200 CFADS, it needs 11.20 more CFADS or 7 less service. The 24-month alternative passes the full screen and retains the funding amount. At 5%, the one-year bank example needs 2.20 of net profit improvement for the RAROC floor. A tested 7% rate clears that floor but violates the independently configured 6% pricing cap in the example.

The local, Git-ignored Wipro runner uses the same private inputs as the Block A demonstration:

```powershell
rtk uv run --locked python -m data.analysis.d1.run_counterfactual_reference
```

Use the 8.28%, 60-month equal-principal baseline, allow the Block A ranges for rate, tenor and repayment structure, lock principal and the upfront fee, and allow up to two contractual changes. The run evaluated all 13 alternatives, with eight incomplete, five infeasible and zero feasible. Indicative annualized RAROC was 18.49% at 9.00% and 25.24% at 9.72% for the rate-only alternatives. Both remained incomplete. The required follow-up includes confirmed existing principal, interest and lease schedules, complete scenario forecasts, approved ratings and PD/LGD curves, and eligible collateral records.
