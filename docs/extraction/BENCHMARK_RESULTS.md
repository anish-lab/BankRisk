# Financial extraction benchmark

Historical M2 baseline. See [Milestone 2.1](RELIABILITY.md) for the rerun and expanded sample.

The sample contains FY2025 reports with FY2025 and FY2024 columns. Values were visually transcribed from rendered PDFs into data/reference/<company>/FY2025/reference_figures.csv. Infosys was transcribed before parser development. The other three samples are small development spot checks. This is not a blind evaluation or an audit.

| Sample | Accuracy | Coverage | Overall correct | False acceptance |
|---|---:|---:|---:|---:|
| Infosys |58/58 (100%)|58/58 (100%)|58/58 (100%)|0/58 (0%)|
| HCLTech |4/4 (100%)|4/4 (100%)|4/4 (100%)|0/4 (0%)|
| TCS |2/2 (100%)|2/4 (50%)|2/4 (50%)|0/2 (0%)|
| Wipro Ind AS |4/4 (100%)|4/4 (100%)|4/4 (100%)|0/4 (0%)|
| Pooled |68/68 (100%)|68/70 (97.14%)|68/70 (97.14%)|0/68 (0%)|

Accuracy divides correct by emitted amounts. Coverage divides emitted amounts by applicable references. Overall divides correct by applicable references. False acceptance divides erroneous unflagged amounts by unflagged amounts in the reference set. Review-only candidates have no amount and count as missed. Check the counts before interpreting percentages. Zero denominator means unavailable.

A match requires company, file and checksum, PDF page, label, statement, scope, dates, metric, currency, scale, signed value and normalized value. Wipro checks require Ind AS. Company names were supplied for the batch, so these results do not measure company recognition.

## Reference scope

Infosys PDF pages 274–277 and 283–284 provided 24 balance sheet, 18 income and 16 cash flow observations. The two additional planned tax expense cells are blank on the income statement. It reports current and deferred tax separately. Both unavailable cells are retained in the reference CSV and excluded from the denominator. No subtotal was calculated. Cash flow signs and EPS units were checked.

HCLTech PDF 335, TCS 180 and Wipro 270 provided total assets and total equity for two dates each. TCS total equity was returned as “To tal eq ity” in both columns. The raw candidates remain flagged. Both misses count against coverage and overall performance.

## Batch scope

All 20 reports ran. Of 8,430 candidates, 2,006 carried unreviewed amounts and 6,424 needed review. Candidates include unmatched rows, notes, split labels and some page furniture. These counts cannot measure financial coverage. The remaining 16 reports have no manual value benchmark. Extra output outside the reference set was not scored. Do not extrapolate the pooled accuracy to those reports.

See [inventory](REPORT_INVENTORY.md) and [limitations](KNOWN_LIMITATIONS.md).
