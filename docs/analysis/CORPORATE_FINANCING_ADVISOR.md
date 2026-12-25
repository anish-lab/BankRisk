# Corporate financing advisor

`compare_financing(FinancingRequest(...))` compares explicitly configured bank loans, fixed-rate bonds, primary equity and mixed structures. Each plan uses the same currency, monetary scale, funding date, minimum usable proceeds, forecast scenarios and comparison horizon. It separates instrument eligibility, contractual terms, modeled financial feasibility and the availability of valuation inputs. Eligibility is an analyst declaration. The advisor does not infer market access, a quote, equity value or a credit approval.

## Instruments and usable proceeds

| Instrument | Gross raised | Net usable proceeds | Cost and ownership |
| --- | --- | --- | --- |
| Bank loan | Contractual principal | Principal less upfront fee | Scheduled interest, principal and periodic fees from the loan engine. The separate bank-leg evaluation preserves lender RAROC, economic-profit, ECL, collateral and policy limits. |
| Fixed-rate bond | Face × issue price as a fraction of par | Gross proceeds less issuance costs | Coupons accrue on face outstanding. The existing debt schedule supports bullet redemption or equal principal. Amounts paid depend on coupon and redemption, and yield also reflects net issue proceeds. |
| Primary equity | Gross subscription amount | Subscription amount less issuance costs | Dilution and the optional economic charge on gross subscriptions are separate from contractual payments. Net issue proceeds increase paid-in equity. |

The bond and loan borrowing yields solve for the annual effective rate that discounts dated contractual payments to net issue proceeds. The engine uses scheduled month offsets and bounded bisection on the positive monthly discount factor. It supports negative effective yields on premium issuance where the root is bracketed. Combined loan-and-bond yield uses their dated payments together. Unavailable roots stay null. The full contractual financing cash outflow total includes origination charges, later debt service and explicit equity issue fees. Debt financing cost is the later debt service less net debt proceeds. Undeclared equity dividends, repurchases and terminal distributions are excluded from contractual cash flow.

Under the supplied subscription terms, post-money valuation equals pre-money valuation plus **gross** subscriptions. Dilution equals gross subscriptions divided by post-money valuation. If share count and a price are supplied, the model checks the resulting valuation against any stated pre-money valuation and reports new shares as gross subscriptions divided by issue price. It supports fractional shares for illustration. Issuance costs reduce cash and contributed equity without changing ownership percentages. Missing both a pre-money valuation and the pricing/share basis blocks equity feasibility. Investor return, if supplied, yields an indicative annual economic charge on gross subscriptions. Equity is not ranked against debt by contractual interest.

## Linked financing overlay

The base forecast must explicitly exclude the financing being evaluated. All simulated instruments settle on the opening date and retain baseline project spending, operating cash, dividends, existing obligations and reporting scope. Baseline cash already includes existing debt flows. Separately supplied principal, interest and lease payments enter the debt-service ratios once. Year-end leverage uses baseline debt plus new contractual face outstanding. The balance sheet carries new debt at net proceeds plus amortization of issuance adjustments less principal repayments.

On the opening date the incremental financing cash receipt equals net debt proceeds plus net equity proceeds. It enters opening cash once, separate from later annual financing flows. Net debt proceeds initialize the carrying amount. The issue discount, premium and upfront debt cost are recognized on a simplified straight-line monthly basis over the contractual maturity, with a final-period true-up. This is a modeling convenience rather than an effective-interest accounting schedule. Annual interest and periodic fees reduce cash and profit, while the issue adjustment affects profit and debt carrying value without duplicating a cash payment. Principal reduces cash and debt and is classified in financing cash flow.

By default the overlay assumes no incremental borrower tax effect. When explicitly requested, it reapplies each forecast's tax rate to positive revised pretax income, with no loss carryforward or negative cash tax. That adjustment changes both income and cash while retaining baseline dividends. Missing tax inputs prevent a complete tax-adjusted result. The result reconciles closing balance sheets, cash rollforwards, new carrying debt and retained earnings. Annual cash buffers do not establish intrayear liquidity. A refinancing-gap indicator shows the portion of an annual cash-floor shortfall up to scheduled principal in that year. It does not assume a refinancing transaction.

## Search, constraints and comparison

- Allocation ranges and increments apply to bank principal, bond **face**, and gross equity subscription as shares of an explicitly sized funding notional. Fix a range's start to lock a proportion. Fractions must total one. Invalid tuples remain counted in the bounded Cartesian prefix. Net funding is checked after actual price and fee terms, so a 100% allocation can still leave a funding shortfall.
- Every plan uses the same leverage, coverage, liquidity and scenario policies. Complete debt and lease schedules are required. A documented zero-service period makes debt-service coverage inapplicable, with no fabricated ratio. Maximum dilution and peak annual principal concentration are optional hard constraints. A pessimistic scenario can be mandatory. Known breaches result in **infeasible** status even if evidence is also missing. Missing material evidence without a known breach results in **incomplete** status. Neither status enters the feasible frontier.
- Hold the comparison horizon and discount rate fixed. Present value includes debt service to that horizon and adds remaining contractual face as a terminal obligation. Face is a simplified residual, with no estimated make-whole or refinancing proceeds. Full contractual cost, maturity and scenario checks continue through the last payment. Uncovered loan or bond years prevent unconditional feasibility even when the residual can be measured.
- The Pareto frontier minimizes dilution and worst leverage, and maximizes the worst cash buffer using the common comparison years. Exact equal vectors keep the earliest ordinal. It excludes incomplete comparisons. The proposed debt-cost alternative compares only complete **debt-only** plans using common-horizon PV per unit of net debt raised. The balanced alternative requires explicit weights applied to normalized frontier gaps. Strongest liquidity, lowest leverage and lowest dilution can refer to the same eligible plan.
- Indicative new-money WACC for a mixed structure uses net proceeds weights, effective borrowing yield, a supplied investor return and a separately supplied tax rate. It is distinct from the issuer's valuation WACC. No DCF, market value or spread is imputed.

## Verification examples

```powershell
rtk uv run --locked python -m pytest -q tests/unit/test_corporate_financing.py
```

The independent synthetic examples include a 120-unit term loan that yields 118 after its upfront charge, a discounted bond that receives 94 and pays 105 at year one for an 11.7021% effective yield, and a premium bond that receives 105 and pays 104 for a −0.9524% yield. A 100-unit equity issue with five in fees yields 95 and creates 20% dilution at a 400 pre-money valuation. The 120-unit debt-only plan fails the 0.20× leverage cap. A 60/60 debt-equity mix meets the full net requirement and reduces modeled peak leverage to 0.15×. Pure equity is also feasible in that synthetic grid.

Run the private Wipro comparison with the existing forecast and hypothetical baseline:

```powershell
rtk uv run --locked python -m data.analysis.d1.run_financing_reference
```

The Git-ignored local runner tests 27 allocation tuples and six valid structures. The loan reuses the approved hypothetical terms. The bond uses a labelled mechanical par case and an illustrative coupon copied from the hypothetical loan rate. Equity uses an explicit fee scenario without inventing a valuation. Each single-instrument structure raises 99,500 INR million net and remains incomplete. The three two-instrument mixes raise 99,000 INR million net and miss the funding floor after separate fees. No feasible structure was identified. Actual access, debt and lease schedules, borrowing yields, ratings, PD/LGD, collateral and equity issuance terms still need evidence.
