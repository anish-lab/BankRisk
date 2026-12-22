# BankRisk financial data dictionary

The authoritative list is [financial_fields.yaml](config/financial_fields.yaml). Each code belongs to one statement. A listed field may be unavailable. Only observations with a known code enter this contract.

## Reading a value

- Company and document UUIDs identify the issuer and report. Scope distinguishes consolidated from standalone. Version and restatement flag distinguish revisions.
- Use period_end for a balance sheet and both dates for flows. fiscal_year is a display label. For the initial sample FY2025 denotes 2024–25. Confirm dates from the report.
- Currency comes from the statement. The observation's unit records the scale of the original figure. Preserve its sign and the raw text. No automatic sign changes or FX conversion.
- Scale to base currency using units ×1, thousands ×1,000, lakhs ×100,000, millions ×1,000,000, crores ×10,000,000 or billions ×1,000,000,000. EPS uses units per share. Count and percent are reserved measures.
- Exports use label, raw, value and normalized for source label, raw text, reported amount and base amount. Status is unreviewed or review_required. Review rows keep the original text and null amounts. Method identifies pdf, ocr or xlsx. Page is one-based. The PDF bbox describes the whole row in page points. Where known, standard separates IND AS and IFRS. See config/terminology.yaml for aliases.
- Blank or ambiguous amounts stay null with missing_reason. Zero is a real reported amount. Use decimal strings when exchanging financial amounts as JSON.
- Extracted amounts require label, raw text and source. PDF page is one-based and printed_page is optional. Excel uses sheet and A1 cell. Corrections reference the prior UUID and reason. Derived values need input UUIDs and method. Estimates cannot be verified history.
- Confidence ranges from 0 to 1 if supplied. No score is computed yet. Validation describes accounting checks. Verification records analyst review. Both start unresolved.

## Balance sheet

| Code | Measure | Definition |
|---|---|---|
| `cash_cash_equivalents` | money | Cash and qualifying cash equivalents |
| `other_bank_balances` | money | Bank balances outside cash equivalents |
| `current_investments` | money | Investments classified as current |
| `trade_receivables` | money | Outstanding amounts due from customers |
| `inventories` | money | Carrying value of inventory |
| `other_current_assets` | money | Other reported current assets |
| `total_current_assets` | money | Current asset subtotal |
| `property_plant_equipment` | money | Carrying amount of tangible fixed assets |
| `right_of_use_assets` | money | Recognized right-of-use assets |
| `goodwill` | money | Carrying amount of goodwill |
| `intangible_assets` | money | Intangibles excluding goodwill |
| `non_current_investments` | money | Investments classified as non-current |
| `deferred_tax_assets` | money | Recognized deferred tax assets |
| `total_non_current_assets` | money | Non-current asset subtotal |
| `total_assets` | money | Reported assets across all classes |
| `current_borrowings` | money | Short-term borrowings, possibly including current maturities |
| `non_current_borrowings` | money | Long-term borrowings classified as non-current |
| `current_debt_maturities` | money | Current portion of long-term debt, potentially overlapping current borrowings |
| `current_lease_liabilities` | money | Current portion of lease obligations |
| `non_current_lease_liabilities` | money | Non-current portion of lease obligations |
| `trade_payables` | money | Amounts owed to suppliers |
| `other_current_liabilities` | money | Other reported current liabilities |
| `total_current_liabilities` | money | Current liability subtotal |
| `provisions_current` | money | Current provisions |
| `provisions_non_current` | money | Non-current provisions |
| `deferred_tax_liabilities` | money | Recognized deferred tax liabilities |
| `total_non_current_liabilities` | money | Non-current liability subtotal |
| `total_liabilities` | money | Total liabilities excluding equity |
| `equity_share_capital` | money | Issued equity share capital |
| `other_equity` | money | Reserves and other equity |
| `equity_attributable_owners` | money | Equity attributable to parent shareholders |
| `non_controlling_interests` | money | Equity attributable to non-controlling interests |
| `total_equity` | money | Total equity including non-controlling interests where applicable |
| `total_equity_liabilities` | money | Combined equity and liabilities |

## Income statement

| Code | Measure | Definition |
|---|---|---|
| `revenue_operations` | money | Revenue from operations excluding other income |
| `other_income` | money | Income outside operating revenue |
| `total_income` | money | Reported total income |
| `cost_of_sales` | money | Direct cost of goods or services sold |
| `employee_expense` | money | Employee benefit costs |
| `other_expenses` | money | Reported other expenses |
| `depreciation_amortization` | money | Combined depreciation and amortization |
| `finance_costs` | money | Finance costs including any non-interest components |
| `total_expenses` | money | Reported expense subtotal |
| `exceptional_items` | money | Exceptional gains or losses |
| `profit_before_tax` | money | Profit before income tax |
| `current_tax` | money | Current period tax charge or benefit |
| `deferred_tax` | money | Deferred tax charge or benefit |
| `tax_expense` | money | Total income tax expense or benefit |
| `profit_after_tax` | money | Profit for the period before allocation to owners |
| `profit_attributable_owners` | money | Profit allocated to parent shareholders |
| `non_controlling_profit` | money | Profit allocated to non-controlling interests |
| `basic_eps` | per_share | Basic earnings per share |
| `diluted_eps` | per_share | Diluted earnings per share |

## Cash flow

| Code | Measure | Definition |
|---|---|---|
| `cash_flow_operations` | money | Net cash from operating activities |
| `cash_flow_investing` | money | Net cash from investing activities |
| `cash_flow_financing` | money | Net cash from financing activities |
| `capital_expenditure` | money | Cash spent on capital assets within the disclosed scope |
| `interest_paid` | money | Cash interest payments |
| `interest_received` | money | Cash interest receipts |
| `taxes_paid` | money | Cash income taxes paid |
| `dividends_paid` | money | Cash dividends paid |
| `borrowing_proceeds` | money | Cash proceeds from borrowings |
| `borrowing_repayments` | money | Cash repayments of borrowing principal |
| `lease_payments` | money | Reported lease payments with scope retained |
| `share_buybacks` | money | Cash spent repurchasing shares |
| `net_cash_movement` | money | Reported net cash change with adjustment scope retained |
| `exchange_rate_effect` | money | Effect of exchange rates on cash |
| `other_cash_adjustments` | money | Other disclosed cash reconciliation adjustments |
| `opening_cash` | money | Opening cash on the cash flow statement basis |
| `closing_cash` | money | Closing cash on the cash flow statement basis |

## Future inputs only

Liquidity uses current assets, liabilities and eligible liquid balances. Leverage needs debt components and equity. Check whether maturities are already included in borrowings and whether leases are included. Consolidated equity can include minority interests. Never sum a subtotal and its components.

Operating cash flow and capital spending support free cash flow. Returns need profit and average balances. Coverage needs separately defined earnings, cash available for debt service, interest and scheduled principal. Finance costs alone may not identify interest. No ratios or estimates are produced here.
