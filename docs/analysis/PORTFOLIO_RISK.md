# Corporate loan portfolio and concentration risk

Phase 6 Block A adds a local Python portfolio engine. Pass a validated `PortfolioRequest` to `analyze_portfolio` in `backend.app.analysis.portfolio_risk`. The request records the valuation date, facilities, selected exposure measure, risk horizon, maturity boundaries, optional currencies and illustrative limits. Results retain each facility’s original monetary basis, provenance, inputs and source references.

## Exposure and currency treatment

| Measure | Definition |
|---|---|
| Committed | Supplied facility commitment. |
| Outstanding | Drawn principal at the valuation date. |
| Undrawn | Supplied drawable balance. Outstanding plus undrawn may be below commitment, such as for an amortizing non-revolving facility. |
| EAD | Separately supplied exposure at default. An unknown EAD stays null. Known EAD and commitments associated with absent EAD are reported separately. No implicit credit conversion factor is applied. |

Facility IDs must be unique. Multiple facilities can share a borrower and group, and each facility contributes once to each classification. A borrower’s group assignment must be consistent. Borrower, group, sector, geography, original currency, security and maturity results are separate views over the same inventory. Category rows retain the facility IDs. Unknown classifications use a null category and their exposures stay in the concentration denominator. Secured status is explicit and separately reported from estimated collateral recovery.

Contractual and hypothetical facilities have separate results. Contractual entries require a contract reference. An assessment or advisory reference preserves lineage and does not establish that a facility was executed.

Native results are partitioned by exact currency and scale. A converted view is available only for an exposure kind with complete coverage of recognized scales and direct, dated, analyst-supplied FX quotes in target currency per source currency unit. Conversion multiplies the native amount by its scale and the FX rate, then divides by the target scale. Supported scales are units, thousands, lakhs, millions, crores and billions. Same-currency rescaling requires an explicit target basis. Missing FX or an unknown scale leaves native results available and disables the combined view. Native currency shares are unavailable across different currencies without conversion. Native and converted views overlap and should never be added together.

## Concentration and illustrative limits

- The selected measure defaults to EAD. Each exposure share is category exposure divided by the total on the same basis. A missing EAD makes EAD-based shares unavailable. Borrower shares drive top-N concentration and ties sort by borrower identifier.
- Borrower HHI on the 0–1 convention is `Σ share²`. The 0–10,000 convention is `HHI × 10,000`. Effective borrower count is `1 / HHI`. Ratios are unavailable with a zero denominator. No currency is assigned to an empty portfolio.
- Limits can cover borrower, group, sector, geography, currency, unsecured exposure, expected loss, maturity and minimum RAROC. An unqualified category limit screens the largest known category. Maturity share uses outstanding principal. Expected loss share uses EAD.
- Headroom is threshold minus actual for maximum limits and actual minus threshold for minimum RAROC. Relative headroom divides by the absolute threshold and is unavailable when it is zero. Results carry threshold, actual, affected exposure, configured severity, input facility IDs and a reason when available.
- A confirmed category breach remains visible when unknown classifications can only worsen it. Missing classifications, EAD, comparable currency totals or complete risk inputs prevent a false satisfied result. Policy statuses are satisfied, breached, incomplete and not applicable. Thresholds and severity are illustrative analyst inputs.

## Expected loss and bank profitability

For a single period the Phase 4 engine calculates `PD × LGD × EAD`. For multi-year windows it converts conditional hazard, marginal or cumulative PD curves into marginal period probabilities and sums undiscounted `marginal PD × period LGD × period EAD`. Multi-year calculations require the explicit future EAD curve. Aggregation uses facility-level losses with the same as-of horizon and PD convention. A facility with a different convention or horizon still retains its own result.

Loss coverage shows known EAD with compatible complete risk inputs, uncovered known EAD and commitments with missing EAD. Borrower and portfolio loss remain unavailable until coverage is complete. A separate partial sum is labeled known loss. Exposure-weighted PD uses cumulative probability over the selected horizon and current EAD. Exposure-weighted LGD is reported for one-year windows with known LGD. Each has its own known-input denominator. Multiplying the two weighted rates does not reconstruct aggregate expected loss. Provisional inputs do not contribute to loss estimates.

Collateral uses the existing haircut, costs, discount and EAD cap. Collateral-derived LGD and manual LGD are mutually exclusive. Every attributed collateral value requires a unique allocation reference. Shared collateral pools need separately documented allocations before entry. Full portfolio collateral coverage requires recoveries or known unsecured classification for all positive EAD.

The Phase 4 pricing engine supplies contractual interest, fees, funding and operating costs, underwriting expected loss, risk-adjusted profit and economic profit. The aggregate uses reconciled standard schedules based at the valuation date with a common whole-year window. Risk-adjusted profit requires compatible PD and tax conventions. Seasoned facilities can contribute remaining scheduled receipts, but a full-origination pricing result is unavailable for their remaining term. Pricing ECL is separate from as-of portfolio ECL and is deducted once within loan-level risk-adjusted profit.

`Portfolio RAROC = Σ compatible risk-adjusted profit / Σ allocated capital-years`. Capital-years sum each annual capital allocation across the common pricing window. The engine also exposes average modeled capital and, where supplied on all active facilities, as-of economic capital. Those quantities have separate meanings. Missing or zero allocated capital suppresses RAROC.

## Maturity and refinancing exposure

Final contractual maturities are grouped separately from scheduled principal and interest receipts. The due-or-past bucket ends on the valuation date. Future buckets are exclusive at the start and inclusive at the end, with a residual later bucket. Missing maturity remains visible. On-date payments are treated as already reflected in the snapshot. The remaining principal rows must reconcile to outstanding balances for the facility to contribute scheduled cash flows.

Reported scheduled cash flows include only known reconciled rows. The result reports outstanding principal without a usable schedule separately. A large repayment threshold applies to individual future principal payments in its declared currency and scale. Bullet outstanding and its distribution by maturity bucket are separate from scheduled principal, and the bullet share is unavailable when the repayment structure is unknown on positive outstanding. These figures indicate exposure to refinancing needs.

## Verification and local reference

- Four independent test exposures of 400, 300, 200 and 100 sum to 1,000. The largest borrower represents 40%, top two 70%, HHI 0.30 or 3,000, and the effective borrower count is 3⅓. The facility losses of 2, 2.4, 1.8 and 0.8 sum to 7. The weighted PD of 2% and LGD of 40% would give 8 if multiplied by EAD, illustrating why the underlying facility losses are summed.
- The independent pricing fixture produces 18 units of risk-adjusted profit on 70 capital-years, RAROC of 25.7142857%, and economic profit of 11 units. A two-year test verifies that profit divides by capital-years even when average allocated capital differs.
- The ignored local demonstration references FY2025 consolidated prepared source observations for TCS, Infosys, HCLTech and Wipro. Those observations supply historical context only. All amounts, schedules, rates, sector labels, limits and credit assumptions in the demonstration are explicitly hypothetical. No observed credit ratings, PD or LGD were inferred.
- The demonstration totals ₹1,100 crore committed, ₹1,000 crore outstanding and EAD, and ₹100 crore undrawn. IT services is 100% of EAD, and the 35% single-borrower and 60% sector limits are breached. Known loss is ₹5.6 crore on ₹900 crore of covered EAD. Wipro’s ₹100 crore has missing credit inputs, so portfolio expected loss and its policy check remain incomplete. FY2026 through FY2029 maturities are ₹400/300/200/100 crore. Bullet share is 10%.

Local replay with the existing authorized prepared corpus:

```powershell
rtk uv run --locked python -m data.analysis.portfolio.run_hypothetical
```

The ignored runner reads `data/analysis/stage3a/prepared_fields.json` and writes the configuration, reference observation identifiers and output under `data/analysis/portfolio/`. Independent tests run with `rtk uv run --locked python -m pytest -q tests/unit/test_portfolio_risk.py`.

The engine models no borrower default dependence, stress, regulatory capital or refinancing availability. It does not infer missing collateral, loan terms or currency conversion. Amounts use Decimal arithmetic with a 60-digit calculation context and no presentation rounding in the engine. Date, unit, pricing and reporting limitations remain visible in the local result.
