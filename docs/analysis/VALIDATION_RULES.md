# Stage 3B · Financial statement validation and reconciliation

The accounting engine consumes immutable Stage 3A records and emits separate validation results. Each result has its own input dependencies. A failed balance sheet check has no effect on an independent income statement or cash flow check. A result records the complete candidate provenance, selected observation IDs, actual extracted amount, expected calculated amount, signed difference (actual minus expected), tolerance, formula version and applicability evidence.

## Rules

| ID | Reported actual | Independently calculated expected or comparison |
|---|---|---|
| BS-001 | Total assets | Total liabilities plus total equity. If total liabilities is absent, add independently reported current and non-current liability subtotals and equity. |
| BS-002 | Total assets | Current assets plus non-current assets. |
| BS-003 | Total liabilities | Current liabilities plus non-current liabilities. |
| BS-004 | Total equity | Consolidated parent equity plus non-controlling interests. For standalone statements, use share capital plus other equity only with confirmed complete presentation. |
| BS-005 | Total assets | Reported combined equity and liabilities. |
| BS-006 | Parent equity | Share capital plus other equity where the components are confirmed complete. |
| BS-007 | Total consolidated equity | Share capital plus other equity plus non-controlling interests where complete. |
| IS-001 | Total income | Revenue plus other income where the presentation confirms completeness. |
| IS-002 | Profit before tax | Total income less total expenses, with an explicitly separately disclosed exceptional gain or expense only if the confirmed presentation requires it. |
| IS-003 | Total tax expense | Current tax plus deferred tax where confirmed to be the full profit-and-loss tax charge. |
| IS-004 | Profit after tax | PBT less reported tax expense or the complete current and deferred tax components, where the PAT bridge is confirmed. |
| IS-005 | Profit for the period | Profit allocated to owners plus non-controlling interests, for consolidated statements. |
| CF-001 | Net cash movement | CFO plus CFI plus CFF, including FX and other disclosed adjustments only if the reviewed net-movement definition includes them. |
| CF-002 | Closing cash | Opening cash plus reported net movement plus separately disclosed adjustments, according to documented inclusion or exclusion. |
| CF-003 | Opening cash | Prior reporting period closing cash where the previous period ends immediately before the current one and the presentation is comparable. |
| CF-004 | Closing cash | Balance sheet cash and cash equivalents on the same date, when definitions agree. |
| CF-005 | Opening cash | Balance sheet cash and cash equivalents at the preceding day, when definitions agree. |

Current/non-current subtotals, owner allocation and combined totals use the original separately reported components. No calculation uses assets less equity to estimate liabilities or PBT less PAT to estimate tax and then validate the originating equation. A derived amount is retained in the expected column only, including when an independent reported subtotal is unavailable. Repeated keys, repeated source observation IDs and calculated or estimated source origins cannot establish an independent reconciliation.

Income-tax adjustments outside the two profit-and-loss tax components, nonstandard expense bridges, alternate cash definitions or ambiguous restatements require reviewed source evidence before arithmetic is applied. Consolidation scope, currency, entity, period and accounting standard must be compatible. Each equation uses one source report presentation. A document mismatch requires review even if both reports have the same period. This is deliberately conservative while source revision and presentation metadata are incomplete.

## Tolerance and result status

The tolerance is the sum of the absolute coefficient times half the last displayed decimal unit for each independent operand, converted to base currency. For three whole-crore line items it is INR 1.5 crore. For four such line items it is INR 2 crore. The boundary is inclusive. The assumption is nearest-unit rounding and is recorded in the rounding methodology. There is no blanket percentage tolerance or adjustment of the input values. Decimal arithmetic retains signs and zero values.

| Status | Meaning |
|---|---|
| PASS | All inputs eligible, accounting presentation supported, difference zero or within rounding tolerance. |
| FAIL | Complete eligible inputs and supported presentation, difference beyond tolerance. |
| INSUFFICIENT_DATA | Required observation missing, without evidence of a conflicting candidate. |
| REVIEW_REQUIRED | Unresolved evidence, incompatible report presentations, circular inputs or unsupported accounting presentation. |

A PASS describes the accounting equation only. Source-data status remains provisional unless every selected input has matched an independent reference. The benchmark independently verifies source values as well as arithmetic and unavailable outcomes. It cannot certify all financial records. Refer to [IAS 7](https://www.ifrs.org/issued-standards/list-of-standards/ias-7-statement-of-cash-flows.html/), [IAS 1](https://www.ifrs.org/content/dam/ifrs/publications/pdf-standards/english/2022/issued/part-a/ias-1-presentation-of-financial-statements.pdf) and [IAS 12](https://www.ifrs.org/issued-standards/list-of-standards/ias-12-income-taxes.html/) for the underlying presentation principles. These references guide the implementation and the actual reports determine applicability.

## Running the engine

Stage 3B reads the local prepared_fields.json and verifies checksums of original source documents and extraction exports represented in its evidence. It also detects a current manual flag that was absent from the prepared snapshot. Outputs are isolated from Stage 3A. The optional presentation JSON contains a document SHA-256, basis, start/end dates, source page references, notes and explicit confirmations for presentation-dependent equations. No company-specific rules, figures or pages are embedded in the engine. For other reports, confirm presentation properties from their statements and notes before adding local contexts.

```powershell
rtk uv run --locked python -m scripts.validate_financials --presentation data/analysis/stage3b/infosys_presentation.json
rtk uv run --locked python -m scripts.validate_financials --presentation data/analysis/stage3b/infosys_presentation.json --output data/analysis/stage3b/infosys --document a2b9acdfbe79586ffdbe1780c4f14e5b2630743a4c81ee626f812f4c2fff1b44 --scope consolidated
rtk uv run --locked python -m scripts.benchmark_validation --results data/analysis/stage3b/infosys/validation_results.json --expected data/analysis/stage3b/expected_reconciliations.csv --reference data/analysis/stage3a/infosys_visual_reference.csv --reference data/analysis/stage3b/supplementary_reference.csv --output data/analysis/stage3b/infosys/benchmark.json
```

Report-scoped runs compare the original report's own comparative columns using retained source candidates and leave corpus-level conflicts and choices in the Stage 3A snapshot unchanged. The benchmark can restrict to a named set of rules and explicit accounting standard. Outputs are data/analysis/stage3b/validation_results.json and CSV plus summary.json. All evidence and generated comparisons stay outside Git.

See [Stage 3B measured results](VALIDATION_BENCHMARK.md).
