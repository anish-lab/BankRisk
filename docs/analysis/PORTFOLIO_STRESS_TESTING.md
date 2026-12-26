# Economic and portfolio stress testing

Phase 6 Block B provides a local Python engine. Supply a `StressRequest` to `compare_stress` for baseline and adverse results, or call `stress_sensitivity` to sweep one or two assumptions. Each execution starts from the original portfolio and reruns Block A aggregation and the relevant forecasting, credit and pricing engines. Results retain the scenario, effective facility and borrower shocks, documented treatments and source references.

## Scenarios and precedence

Presets are editable illustrations. Custom scenarios can use the same parameters and mechanics. No probability weights or economic forecasts are assigned.

| Preset | Illustrative change |
|---|---|
| Baseline | Original facility inputs and unshocked borrower forecasts |
| Moderate recession | Revenue growth −5 pp, operating margin −3 pp, PD +1 pp, manual LGD +5 pp |
| Severe recession | Revenue growth −12 pp, operating margin −8 pp, receivables +20 days, PD +2.5 pp, manual LGD +15 pp |
| Interest rate shock | Borrower forecast rate, eligible facility coupons and bank funding rate each +2 pp before applicable pass-through |
| Sector downturn | Moderate recession assumptions for the selected sector |
| Collateral depreciation | Collateral market value −25% relative |
| Liquidity and utilization | Draw 50% of eligible undrawn commitments |
| Combined adverse | Severe recession, interest rate, collateral and utilization assumptions |

Each parameter resolves once per facility or borrower. Borrower overrides take precedence over sector overrides, which take precedence over portfolio defaults. A zero override explicitly replaces a broader shock. Absolute changes add monetary units or working-capital days. Absolute collateral and recovery amounts use each facility’s declared native currency and scale. Percentage-point changes add to a rate expressed as a fraction. Relative changes multiply by `1 + change`. Invalid rates, PD/LGD values and inconsistent PD curves invalidate the scenario. Implicit clamps are excluded. An unresolved draw or forecast input is recorded as incomplete.

## Borrower financial transmission

Compatible, dated borrower inputs rerun the linked three-statement forecast. The engine changes revenue growth, pre-depreciation operating margin, receivable/inventory/payable days and the forecast debt rate. Borrower-rate transmission requires an explicit pass-through; a missing assumption stays unavailable. A borrower with mixed sector assignments needs an unambiguous forecast scope or a borrower override for sector-specific operating stress. When a borrower forecast is unavailable the direct credit engine still runs.

CFADS reuses the funding engine’s operating cash plus modeled interest and investing cash. DSCR divides CFADS by forecast interest plus explicitly supplied principal and lease service. Lease inclusion is explicit to prevent duplicate service. Interest coverage and leverage use the existing borrower ratios, and liquidity uses the funding engine’s annual cash floor. Facility cash flows are kept separate from the borrower forecast to avoid overlaying debt already in the model. Model reconciliation failures suppress that year’s borrower diagnostics. Covenant checks report status, thresholds and headroom at each date. PD remains a separately sourced assumption.

## Contractual exposure and profitability

- Standard fixed-rate coupons remain unchanged unless a documented contractual reset supports repricing. Floating coupons need a supported reset at the valuation date and a standard aligned schedule. The shocked coupon is held constant within that modeled window. Seasoned and custom schedules can retain known original receipts, but supported repricing and remaining-term profitability are limited.
- A utilization shock draws the specified share of current undrawn commitments. The baseline must reconcile to `outstanding + undrawn × baseline CCF`. Stressed EAD is `outstanding + draw + remaining undrawn × stressed CCF`. The explicit rule keeps the draw within stated commitments and assigns the existing maturity. Original balances remain immutable. The stressed draw is separately labeled as modeled. Without a supported incremental repayment schedule or future EAD curve, affected cash flows, pricing and longer-horizon loss are unavailable.
- Collateral shocks reuse the existing recovery haircut, expense, discount and EAD cap. Collateral-derived LGD and direct manual LGD are exclusive within each loss methodology. An unsupported recovery link on a potentially secured position leaves affected LGD unavailable unless documented manual LGD is independent of the missing collateral. Pricing requires separate documented LGD lineage for collateral transmission.
- Bank funding expense can change independently of borrower coupons. Pricing applies the existing interest, fee, funding, operating cost, expected loss and tax calculations once. It compares common windows and tax conventions, and divides risk-adjusted profit by aggregate capital-years for annualized RAROC. An affected facility needs an explicit capital shock or permission to retain its capital ratio. Preserving an as-of capital snapshot requires explicit treatment too. Forecast-backed credit monitoring remains separate from capital modeling.

## Coverage, comparisons and sensitivity

The portfolio result recalculates EAD, utilization, concentration, maturity and policy checks using the applicable scenario inputs. Borrower, group, sector and facility contributions retain exact compatible loss amounts and coverage. One-year and multi-year losses and incompatible PD conventions remain separate. Differences in known partial losses are shown only if the covered facility set is unchanged. Material contributors rank positive, comparable facility loss increases. Policy and covenant transitions distinguish new breaches, worsening, resolution and incomplete evidence. Missing data cannot resolve a breach.

Each sensitivity cell runs the same scenario engine against the original baseline. Inclusive Decimal steps must land on the endpoint. One or two distinct axes can target portfolio, sector or borrower assumptions and retain the same override precedence. The grid is capped at 100 cells. Coverage, invalid cells and incomplete cells are explicit. Ranking uses only the requested, comparable metric within the same currency, scale, exposure kind and conversion view. Partial expected-loss sums cannot enter complete-loss rankings. Zero baseline values have unavailable relative changes.

## Independent benchmarks

- EAD 1,000 with PD 1% and LGD 40% yields expected loss of 4. At 3% PD and 60% LGD it yields 18, up 14 or 350%.
- Fixed and floating coupons of 10% and 12% under the interest shock yielded 22 units of interest, 8 of funding expense, 11.2 of risk-adjusted profit and 56% RAROC with explicit capital treatment.
- The collateral case cut recovered value from 100 to 50, lifting derived LGD from 0% to 50% and expected loss from 0 to 5. The utilization case moved 20 units from undrawn to outstanding and EAD from 100 to 110 with a 50% CCF.
- The reconciled borrower forecast moved first-year revenue from 1,000 to 900 and operating profit from 260 to 50. CFADS fell to 92.5, DSCR from 2.00× to about 0.77×, and a cash shortfall of 38.75 triggered the configured cash covenant alongside DSCR.

## Hypothetical four-company replay

The local replay reuses the Block A TCS, Infosys, HCLTech and Wipro portfolio. All values are hypothetical. It retains Wipro’s missing PD and LGD. The rate case preserves the supplied fixed coupons and leaves unsupported borrower and bank transmission incomplete.

| Scenario | EAD, ₹ crore | Covered EAD, ₹ crore | Known loss, ₹ crore |
|---|---:|---:|---:|
| Baseline | 1,000 | 900 | 5.6000 |
| Moderate recession | 1,000 | 900 | 10.6750 |
| Severe recession | 1,000 | 900 | 20.8500 |
| Interest rate shock | 1,000 | 900 | 5.6000 |
| IT services downturn | 1,000 | 900 | 10.6750 |
| Combined adverse | 1,050 | 945 | 21.8925 |

Coverage is 90% in all six runs. Complete portfolio loss and its ranking remain unavailable. The combined scenario uses explicit hypothetical CCFs of zero, matching the original EAD basis, and models a ₹50 crore draw. The ignored runner and outputs are under `data/analysis/portfolio/`. Run `rtk uv run --locked python -m data.analysis.portfolio.run_hypothetical_stress` locally after generating the Block A input.

The model excludes stochastic losses, default dependence, regulatory capital and automatic refinancing. It supports a single documented coupon reset within a pricing window. Shortfalls and maturity concentrations are indicators of potential refinancing needs. Nothing in the model establishes actual lending terms or availability.
