# Milestone 2.1 · Extraction reliability

## Scope and measurement

The 20 source PDFs retained their inventory SHA-256 hashes. Before changes, the previous JSON outputs were preserved locally in data/processed/baseline_m2.json. The new reference set adds 40 visually transcribed observations across four FY2024 reports. It covers total assets, current assets, non-current assets, goodwill and cash equivalents in the current and prior columns. Source PDF pages are Infosys 270, HCLTech 286, TCS 180 and Wipro 245. The financial reference CSVs live outside Git in data/reference. This is a development sample, not a blind test.

Both runs below use the same 110 applicable references and scorer. Matching ignores whitespace in labels only. Wrong letters still fail. Missing and ambiguous values reduce coverage. The two blank Infosys tax subtotals remain explicitly unavailable outside the denominator. Company names were supplied. Dates repeated across reports are separate source observations.

| Sample | Accuracy | Coverage | Overall correct | False acceptance |
|---|---:|---:|---:|---:|
| M2 snapshot on expanded sample |104/104|104/110|104/110|0/104|
| M2.1 Infosys |68/68|68/68|68/68|0/68|
| M2.1 TCS |14/14|14/14|14/14|0/14|
| M2.1 HCLTech |10/10|10/14|10/14|0/10|
| M2.1 Wipro |14/14|14/14|14/14|0/14|
| M2.1 pooled |106/106 (100%)|106/110 (96.36%)|106/110 (96.36%)|0/106 (0%)|

Accuracy counts correct emitted figures over all emitted reference figures. Coverage counts emitted figures over applicable references. Overall counts correct figures over applicable references. False acceptance counts wrong unflagged figures over all unflagged figures in the sample. An empty denominator is unavailable. These metrics exclude observations outside the chosen reference set. See the [original benchmark](BENCHMARK_RESULTS.md) for the narrower FY2025 sample, now 70/70 versus 68/70.

The four misses are goodwill and cash equivalents in both columns of HCLTech FY2024. Text encoding damage on page 286 leaves labels and numbers unreliable. These items have no usable output. Do not substitute figures from other reports.

## TCS and review routing

The FY2025 consolidated total equity on PDF 180 lost a zero-width character in word extraction. The complete span text resolves to the exact catalogue key after removing layout whitespace. Same-line location and left margin must match. The original word label is retained alongside the span reading, row coordinates, raw text and source hash. No numerical substitution or fuzzy matching is used. Existing flag IDs use the original label.

Of 6,424 original review rows, 15 now have unreviewed amounts, 4,401 are likely financial, 1,184 uncertain and 824 likely page content. All 8,430 IDs remain accounted for. There are now 2,021 unreviewed amounts and 6,409 unresolved candidates. The active queue contains 5,585 rows. The other 824 are retained separately for inspection. Classification uses known fields, financial terminology, signature blocks and footer terms. It is a prioritization heuristic. An analyst can flag any row, including probable page content. Only two of the 15 recoveries are part of this scored sample.

## Separate format checks

- Microsoft [FY2025 Q4 release archive](https://cdn-dynmedia-1.microsoft.com/is/content/microsoftcorp/FY25q4-zip), FinancialStatementFY25Q4.xlsx, hash prefix 8650d557ae44d8cd. Checked sheet Balance Sheets, B and D rows 9, 15, 19 and 22 against [published balances](https://www.microsoft.com/en-us/investor/earnings/fy-2025-q4/balance-sheets). All eight amounts, dates and normalized scales matched. Scope and USD were explicitly supplied with [annual report evidence](https://www.microsoft.com/investor/reports/ar25/index.html). This is an assisted balance sheet check. Eleven other worksheets were unsupported or outside this check.
- Federal Reserve Bank of New York [1940 report from FRASER](https://fraser.stlouisfed.org/docs/historical/frbny/1940_frb_newyork.pdf#page=44), PDF page 44. The scanned page already carries a text layer. Forced full-page Tesseract OCR at 220 dpi, bypassing that layer. Eight numeric tokens matched visual references across uncollected items, bank premises, other assets and total assets for 1940 and 1939. Both columns aligned by row. Raw OCR and positions are local in data/reference/external/ocr_evidence.json. This checks recognition only. The historic heading and dates do not fit the corporate annual statement detector. All OCR results need manual review.

Neither format check is pooled into the PDF accuracy sample. No accounting validation was performed.
