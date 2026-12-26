# Financial concepts for the walkthrough

All arithmetic examples below are teaching examples in consistent units, except where a verified case is named. Rates are fractions internally. A missing input stays unavailable.

## Read the statements

| Concept | Worked example | Use in BankRisk |
|---|---|---|
| Balance sheet | Assets 150 = liabilities 90 + equity 60. Assets of 152 leave a difference of 2. | Compare the residual with the rounding tolerance and inspect evidence. |
| Earnings | Profit before tax 30 less tax 6 gives profit after tax 24. On revenue 200 the net margin is 12%. | Check income and tax reconciliation before interpreting margin. |
| Liquidity | Current assets 90 / current liabilities 60 = 1.5×. Net working capital is 30. | Assess near-term resources and inspect collection quality. |
| Leverage | Debt 40 / equity 80 = 0.5×. Including lease liabilities of 8 raises it to 0.6×. | Match debt definitions across peers. |
| Return on equity | Profit 12 / average equity of 100, from opening 90 and closing 110, gives 12%. | Match total profit to total equity or owners’ profit to owners’ equity. |
| Operating working capital | Receivables 40 + inventory 15 − payables 20 = 35. A rise from 30 absorbs 5 of cash. | Explain differences between earnings and operating cash. |
| Cash conversion cycle | Collection 50 days + inventory 15 days − supplier credit 30 days = 35 days. | Inspect activity ratios. Missing cost of sales can block the cycle. |
| Cash generation | Operating cash 30 less positive capex outflow 12 gives free cash flow 18. Opening cash 10 + net movement 4 gives closing cash 14. | Reconcile cash and distinguish spending from financing. |
| Growth and peers | Revenue 100 → 110 is 10% YoY. Going from 100 to 121 in two years gives (121/100)^(1/2) − 1 = 10% CAGR. A peer set of 8%, 10%, 15% has median 10%. | Check period continuity, eligible peer count and comparable scope. |

## Project and value

- **Linked forecast.** With revenue 100 and growth 10%, next revenue is 110. A 20% pre-depreciation margin yields 22. Depreciation of 4 leaves operating profit of 18. Opening fixed assets 50 + capex 8 − depreciation 4 gives 54. Opening retained earnings 30 + profit 12 − dividends 3 gives 39. BankRisk checks the resulting statements together.
- **Funding gap.** Minimum cash 10 less projected cash 4 gives a gap of 6. If the next gap is 8, only 2 more is needed assuming the first 6 remains available. The model exposes the gap without inserting a loan.
- **DCF.** Free cash flow to the firm (FCFF) = operating profit × (1 − tax rate) + depreciation − capex − increase in working capital. With 20, 25%, 4, 6 and 2 respectively, FCFF is 11. At a 10% weighted average cost of capital (WACC), one year’s 11 is worth 10 today.
- **Terminal value.** Next-period sustainable FCFF 12 divided by (10% WACC − 4% growth) gives 200 at the forecast end. Discount that value and add discounted explicit cash flows to obtain enterprise value. Growth must be below WACC. A simplified bridge from enterprise value 200 plus cash 10 less debt 40 gives equity 170 if all other adjustments are confirmed zero. Wipro’s bridge is incomplete.

## Underwrite and allocate

- **DSCR.** Cash flow available for debt service (CFADS) of 120 divided by total debt service (80 principal + 20 interest) gives 1.20×. Coverage below 1× means modeled cash falls short. Check the cash proxy and all existing obligations.
- **Expected loss.** In a single period, exposure at default (EAD) 1,000 × probability of default (PD) 1% × loss given default (LGD) 40% gives 4. At 3% PD and 60% LGD, loss becomes 18. Loss/EAD rises 1.4 percentage points, a 350% relative increase.
- **Pricing and RAROC.** In a one-year pre-tax illustration, interest and fees 12 less funding 4, operations 1 and expected loss 2 leaves risk-adjusted profit 5. Dividing by allocated capital 25 gives 20% risk-adjusted return on capital. Multiple periods use allocated capital-years. Check affordability independently.
- **Financing mix.** Gross debt 60 plus equity 60 funds 120 before fees. Fees of 2 leave 118 net, a gap of 2. Compare debt service with shareholder dilution and test the net requirement.
- **Concentration.** The Herfindahl–Hirschman Index (HHI) sums squared shares. Shares 40%, 30%, 20%, 10% give 0.30 or 3,000 on the 10,000 scale. A diversified borrower split can still have 100% sector concentration.
- **Optimization.** In the synthetic grid, the profit-focused allocation moves from 500/500 to 400/600 under the adverse limit. Profit falls from 20 to 19 and stressed loss is 6.8. A Pareto alternative cannot improve one stated objective without sacrificing another among comparable evaluated choices.

[Ratio definitions](../analysis/RATIOS.md) · [Cash flow](../analysis/WORKING_CAPITAL.md) · [Valuation](../analysis/VALUATION.md) · [Portfolio](../analysis/PORTFOLIO_RISK.md)
