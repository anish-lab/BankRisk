# Stage 3B · Actual benchmark results

## Corpus run

The engine consumed all 2,612 Stage 3A prepared field keys and evidence from the 20 source PDFs. The 669 checks span current and comparative periods and distinct scope and accounting-standard combinations. They are accounting tests, not distinct financial statements. Original document and export hashes and the prepared JSON remained unchanged.

| Rule family | PASS | FAIL | INSUFFICIENT_DATA | REVIEW_REQUIRED | Total |
|---|---:|---:|---:|---:|---:|
| Balance sheet |128|0|104|41|273|
| Income statement |3|0|135|63|201|
| Cash flow |3|0|148|44|195|
| All |134|0|387|148|669|

Only 9 completed corpus checks have source-reference agreement recorded for all inputs in the Stage 3A snapshot. The other 125 completed checks use provisional inputs. All 134 had exact differences. The absence of a completed FAIL does not imply that all reports reconcile. 535 of 669 checks could not complete. Among the 148 review checks, 120 had unconfirmed presentation, 29 mixed-document evidence and 20 unresolved or nonindependent inputs. Reasons overlap. Presentation-dependent profit and cash bridges were explicitly reviewed for the Infosys benchmark only.

## Independent report-specific benchmarks

Re-rendered the original Infosys PDF pages 274–277, 283–284 and note 2.9 on PDF 298. The printed pages are 302–305, 311–312 and 326. Independently rechecked both periods against the Stage 3A visual transcriptions. Note 2.9 and the cash-flow disclosure confirm the cash definition and restricted balance presentation. Supplemented the reference with four share-capital and other-equity cells. The 6 owner/profit attribution cells remain unresolved in the extraction output. The 2 tax subtotal cells are unreported on the income statement; the cash flow statement independently presents income tax expense as a non-cash reconciliation adjustment. No original reference or prepared record was altered.

Visually inspected HCLTech FY2025 PDF 335–336, TCS FY2025 PDF 180 and Wipro FY2025 Ind AS PDF 270–271. Recorded independent asset, liability and equity totals for both columns. Compared four balance sheet equations for each period. Wipro's amounts are in INR million; other benchmark reports use INR crore. The two TCS liability subtotal cells are unreported. Reference data, presentation evidence, expected equations and results are in the ignored data/analysis/stage3b directory.

The benchmark uses expected status, expected and actual values, residual and precision tolerance, with a separate check of each used observation's value, label, page/cell, dates, currency, unit and source hash. The 22 Infosys full arithmetic outcomes and 12 expected unavailable outcomes matched. The additional balance sheet sample includes 22 completed checks and two expected incomplete TCS liability subtotal checks.

| Company | Expected checks | Completed and matched | Correctly unavailable | Unexpected or mismatched |
|---|---:|---:|---:|---:|
| Infosys |34|22|12|0|
| HCLTech |8|8|0|0|
| TCS |8|6|2|0|
| Wipro (Ind AS) |8|8|0|0|
| Total |58|44|14|0|

Formula and source agreement for completed checks is 44/44. Coverage of the selected benchmark is 44/58 (75.86%). All 58 expected outcomes, including 14 explicit insufficient-data outcomes, matched. No incorrect completed outcome appeared in this sample. Missing checks count against coverage. This is a source-specific development reference, not independent human audit assurance or a measure of the entire corpus.

### Infosys reconciliation examples · INR crore

| Check | FY2025 expected | FY2025 actual | FY2024 expected | FY2024 actual |
|---|---:|---:|---:|---:|
| Assets (liabilities plus equity) |148903|148903|137814|137814|
| Assets (subtotals) |148903|148903|137814|137814|
| Liabilities (subtotals) |52700|Unavailable|49353|Unavailable|
| Equity (share capital, other equity and NCI) |96203|96203|88461|88461|
| Income |166590|166590|158381|158381|
| PBT |37608|37608|35988|35988|
| Tax subtotal |10858|Unavailable|9740|Unavailable|
| PAT |26750|26750|26248|26248|
| Net cash movement |9587|9587|2697|2697|
| Closing cash |24455|24455|14786|14786|

All completed examples have zero residual. FY2025 current tax 12130 plus deferred tax benefit -1272 produces the expected tax charge 10858; FY2024 current tax 8390 plus deferred tax 1350 produces 9740. These calculated expected subtotals are not made into extracted records. The prior cash check and opening balance-sheet check are available for FY2025 but not FY2024 within this single report.

The unresolved parent-equity, parent-profit and NCI-profit cells prevent validating the separate parent equity and profit allocation checks in both years. The full-equity equation remains independently calculable from reported share capital, other equity and non-controlling interest. The incomplete checks remain unavailable; no reference value is injected into the preparation data.

## Test and quality checks

The baseline 94 tests passed before implementation. The final full suite passed 124 tests including 30 new Stage 3B tests. They cover balanced and unbalanced statements, zero, negatives, rounding boundaries and mixed scales, tax benefit, missing tax subtotal, exceptional items, separate/included FX and other adjustments, cross-statement cash comparison, missing fields, incompatible scope and dates, duplicate and circular operands, input provenance, immutable repeated execution and a synthetic benchmark with mathematically balanced but source-incorrect evidence. Ruff passed for the new Python files.

## Stage 3B Option A audit

Independent audit verified `backend/app/schemas/validation.py`, `backend/app/analysis/validation.py`, `scripts/validate_financials.py` and `scripts/benchmark_validation.py` without modifying source code:

- **Formulas, precision and immutability:** All 17 rules (`BS-001`–`BS-007`, `IS-001`–`IS-005`, `CF-001`–`CF-005`) are additive/subtractive identities using dynamic-precision `Decimal` arithmetic, exact half-last-displayed-digit rounding bounds (`<=` inclusive), explicit zero vs null handling, and no division/ratios (no zero-denominator risk). Failed checks do not mutate source observations; `validate_financials.py` confirms SHA-256 integrity of inputs before and after execution and isolates outputs under `data/analysis/`.
- **Tests and Ruff:** `rtk uv run --locked python -m pytest -q` passed `124 passed in 1.52s`. `ruff` is not declared in `pyproject.toml` `[dependency-groups] dev` (so `uv run --locked ruff check` reports `program not found`), while `uvx --offline ruff check` passed (`All checks passed!`) across all six Stage 3B Python files.
- **Per-company benchmarks verified:** Infosys `34/34 match` (`22 PASS`, `12 INSUFFICIENT_DATA`; `20` `reference_matched`, `2` `provisional` — `BS-007` inputs `equity_share_capital` and `other_equity` are `not_checked` in the Stage 3A snapshot and verified via the Stage 3B supplementary reference), HCLTech `8/8 match` (`8 PASS`), TCS `8/8 match` (`6 PASS`, `2 INSUFFICIENT_DATA`), Wipro `8/8 match` (`8 PASS`). All four have `inputs_unchanged: true` and `0` extra results.
- **Breakdown of 148 `REVIEW_REQUIRED` checks (mutually exclusive):**
  - `99` (`66.9%`): missing presentation confirmation only (`presentation_not_confirmed`, no data/context conflict).
  - `33` (`22.3%`): both missing presentation confirmation and data/context issues (`25` `mixed_document_presentations` + `8` `unresolved_or_nonindependent_input`).
  - `16` (`10.8%`): data or document-context issues only (`12` `unresolved_or_nonindependent_input` in TCS FY2025/FY2026 balance sheets + `4` `mixed_document_presentations` in TCS FY2022 `BS-001`/`BS-005`).
  - Total checks with at least one data/context issue: `49/148` (`20` unresolved/non-independent inputs, `29` mixed-document presentations; disjoint).
- **Minor non-blocking observations:** `benchmark_validation.py` names its CSV columns `*_crores` and scales by `SCALE["crores"]`, assuming INR base-currency crore inputs in benchmark CSVs. No unverified presentation assumptions were auto-approved.

### Post-approval improvements

- Pinned `ruff==0.17.8` in `pyproject.toml` `[dependency-groups] dev` and updated `uv.lock` so `uv run --locked ruff check` runs directly from the locked environment.
- Generalized `scripts/benchmark_validation.py` to support explicit `expected`, `actual`, `tolerance`, `unit` (validated against `SCALE`) and optional `currency` columns (verified against `r.target.basis.currency`), while remaining backward-compatible with legacy `*_crores` benchmark CSVs and rejecting invalid units or mixed column styles.
- Re-verified with `126 passed in 3.25s` (`2` new regression tests in `tests/unit/test_validation_regression.py`), `uv run --locked ruff check` (`All checks passed!`), and all four existing company benchmarks (`infosys` 34/34, `HCLTech` 8/8, `TCS` 8/8, `Wipro` 8/8).

The next stage requires approval. Ratio and working capital calculations have not been implemented.
