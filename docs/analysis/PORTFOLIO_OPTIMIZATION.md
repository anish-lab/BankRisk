# Corporate lending portfolio optimization

Phase 6 Block C adds a local Python engine. Supply an `OptimizationRequest` to `optimize_portfolio` in `backend.app.analysis.portfolio_optimization`. It reuses the loan schedule, credit loss, pricing, affordability, portfolio aggregation and stress engines. The result preserves the original portfolio and evaluates proposed allocations for analyst review.

## Portfolio and funding definitions

- Existing contractual and hypothetical facilities keep their original identifiers, exposure measures and classifications. Proposals retain hypothetical status and their input provenance. An explicit pro forma view combines them for total-portfolio policies without relabeling the underlying facilities. New-lending policies use a separate view containing only selected proposals.
- An explicitly permitted renewal or refinancing can replace a matching borrower’s contractual facility due at valuation with no undrawn balance. It must cover exactly the existing outstanding principal. The original snapshot is unchanged. The replacement uses gross new lending budget, and any minimum fresh-funding check deducts the refinanced principal from net origination proceeds.
- The lending budget covers proposed **commitments**. Outstanding principal, EAD, available unallocated budget and as-of economic capital are separate measures. An economic capital budget needs a named shared convention. The engine exposes compatible capital usage for total and new scopes separately. It uses the existing capital-year pricing methodology for annualized RAROC.
- Each opportunity specifies fixed or ranged exact allocations, optional locks, an optional minimum commitment and whether partial funding is allowed. An optional minimum net-funding floor uses dated origination principal less upfront fee and authorized refinancing payoff. An amount of zero leaves an optional opportunity unselected.
- Optimization requires one recognized, exact currency and monetary scale. For an exact snapshot, alternative sizes stay incomplete. A documented resizable term loan must be fully drawn with commitment equal to principal and EAD, a standard schedule, and no collateral or multi-year EAD curve. The engine rebuilds the schedule from terms. Fees and fixed costs retain their entered amounts, and economic capital is recalculated only from an explicit rate and named convention. Imported schedules are never proportionally scaled.

## Hard constraints and missing information

Budget and required deployment apply to all new commitments. The analyst can scope economic capital, borrower, group, sector, geography, unsecured, maturity, expected loss, RAROC and risk-adjusted profit limits to total or new lending. A scoped limit can be tied to a named adverse scenario. Known threshold, actual, headroom, relative headroom, affected facilities and source assumptions remain visible.

Phase 6 Block B evaluates the configured stress scenarios. Required scenarios must have complete loss evidence, and their specified hard constraints must hold. Unsupported resets, cash-flow schedules and risk inputs retain their existing incomplete treatment. No scenario probabilities are assigned. Profitability cannot override a hard limit.

Required affordability reuses the dated borrower forecast and independently supplied existing debt schedule. It covers a supported aligned single proposed facility per borrower with a forecast that excludes the proposal. Unreconciled and provisional inputs do not qualify. Multiple loans in one borrower’s affordability overlay and refinancing-specific payoff adjustments require further modeling and remain incomplete when required.

A candidate is **feasible** only when all relevant hard constraints and ranked objectives are supported and clean. A confirmed failed constraint makes it **infeasible**. Missing material evidence makes it **incomplete**, and incompatible or invalid terms make it **invalid**. Incomplete portfolio loss is unavailable even if the known subset can be quantified. Diagnostics summarize failed checks, missing evidence and, where supported, isolated additional capital or non-category exposure requirements. These indications do not relax constraints or establish a feasible transaction.

## Search, objectives and Pareto selection

- Opportunities sort by identifier and amounts ascend on each exact Decimal grid. Unique facility and opportunity identifiers and one-to-one grid steps avoid duplicate allocation vectors. Budget and deployment bounds prune impossible subtrees with exact counts. Up to the configured number of candidates are evaluated. Search output distinguishes evaluated, safely pruned and unevaluated combinations. An accounted-for grid can include safely pruned combinations; a truncated grid has unvisited combinations.
- The engine maximizes risk-adjusted profit, economic profit, annualized RAROC and deployment, and minimizes expected loss, borrower HHI and worst supported stressed expected loss. Deployable capital remains visible as a trade-off when partial deployment is permitted. RAROC uses aggregate compatible profit and capital-years. Pricing objectives are grouped by compatible valuation window and tax basis for Pareto comparison.
- Each frontier uses the advisory engine’s nondominance calculation. Equal vectors retain the first evaluated representative. Individual recommendations optimize distinct objectives inside that frontier. A balanced recommendation is available with explicit nonnegative analyst weights. It minimizes weighted min–max normalized distance to the ideal within the comparable frontier. No continuous optimality or optimality outside an evaluated discrete grid is claimed.

## Verified examples

| Independent benchmark | Result |
|---|---|
| 1,000 lending budget, 100-unit steps, 60% sector cap, EL cap of 7 | 500 IT / 500 manufacturing maximizes feasible profit at 20, with EL 7. Allocating 600/400 yields EL 7.6 and fails. Eleven of 121 tuples were evaluated; the remaining 110 cannot satisfy budget and full deployment together. |
| Economic capital budget of 150 | The 500/500 result uses 150 capital units and 150 capital-years in the one-year pricing window. Annualized RAROC is 20/150, about 13.33%. |
| Required adverse IT PD shock of +0.2 percentage points | 500/500 fails the stressed EL cap at 7.5. The optimum shifts to 400/600, with profit 19 and stressed EL 6.8. |
| Four-company hypothetical reference | Existing IT services is 100%. Two synthetic IT loans leave it at 100%. Two synthetic non-IT loans lower it to 50%, with known EL ₹9.6 crore on 95% EAD coverage. Missing Wipro evidence keeps complete loss and unconditional feasibility unavailable. |

The TCS, Infosys, HCLTech and Wipro reference uses the existing Block A historical context and retains its hypothetical status. All additional opportunities are explicitly synthetic and independent of real company credit evidence. The fully specified benchmark runs separately from that reference.

The local ignored runner under `data/analysis/portfolio/` can be replayed with `rtk uv run --locked python -m data.analysis.portfolio.run_optimization_reference` after generating the Block A input. It writes separate reference, synthetic and stress result files. Independent tests run with `rtk uv run --locked python -m pytest -q tests/unit/test_portfolio_optimization.py`.
