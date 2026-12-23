# Phase 1 · Financial Data Foundation

## Current status · Milestone 3, Stage 3H-5

Phase 3H-4 is approved and committed locally as `c22e155`. Phase 3H-5 verified the live API/worker and all nine financial result endpoints against the migrated development database with original reports preserved. OpenAPI now identifies cookie/CSRF authentication, typed error responses and job options. All 199 regression tests passed. See [FRONTEND_HANDOFF.md](FRONTEND_HANDOFF.md) for startup and client integration. Await approval before committing 3H-5 or beginning frontend implementation.

## Stage 3H-4 baseline

Stage 3H-3 integrated PostgreSQL persistence and authenticated financial analysis APIs; the approved local commit is `3e4e58d`. Stage 3H-4 adds persistent background processing from document upload to extraction and analysis using migration `0003`, leased job claims, bounded retries, safe cancellation and atomic analysis completion. Isolated PostgreSQL verification matched 2,612 prepared fields and 3,218 analytical results. A separate real Infosys FY2025 upload matched direct extraction and preparation. All 199 tests passed (one existing dependency deprecation warning), with Ruff, dependency lock and migration checks passing. See [worker API](docs/dashboard/API.md) and [database commands](docs/dashboard/DATABASE_SCHEMA.md). Stage 3H-4 remains uncommitted pending review.

## Stage 3G baseline

Stage 3G implemented peer comparison and analytical benchmarking across 21 metrics with exact R-7 quantiles, tie-aware mid-rank percentiles, competition ranking, strict scope/currency/period/standard isolation and transparent excluded-peer reporting. Strict `IND AS`-only FY2025 run isolated Wipro cleanly; opt-in FY2025/FY2026 runs produced provisional multi-peer benchmarks (`6/6` independent statistical checks matched). All `170` tests and Ruff checks passed. See [peer benchmarking report](docs/analysis/PEERS.md).

## Stage 3F baseline

Stage 3F implemented 12 deterministic, context-aware warning rules separating `financial_risk` from `data_quality`, with illustrative configurable thresholds in `config/warning_thresholds.yaml`, persistence classification and deduplication. Corpus run produced 330 signals (`45 TRIGGERED`: `14 financial_risk`, `31 data_quality`; `158 CLEAR`; `108 INSUFFICIENT_DATA`; `19 REVIEW_REQUIRED`; `0 critical`). All `165` tests and Ruff checks passed. See [warnings report](docs/analysis/WARNINGS.md). Stage 3G awaits separate approval.

## Stage 3E baseline

Stage 3E implemented multi-period trends across 19 series with exact `Decimal` CAGRs, negative/zero/sign-flip growth guards, profit-vs-cash divergence, deterioration flags and consistency checks. Corpus run produced 138 series, 533 YoY changes (`290 COMPUTED`), 49 `COMPUTED` CAGRs and 14 consistency issues (`7 restatement_conflict`, `3 multiple_scopes`, `1 multiple_standards`, `3 missing_intermediate_year`). Independent Infosys FY2024→FY2025 benchmark matched `8/8`. All `159` tests and Ruff checks passed. See [trends report](docs/analysis/TRENDS.md). Stage 3F awaits separate approval.

## Stage 3D baseline

Stage 3D implemented 16 read-only working capital and cash flow metrics with exact day counts, average balances, sign-convention gating and contract-balance disclosure evaluation. Corpus run produced 548 results (`106 COMPUTED`, `354 INSUFFICIENT_DATA`, `88 REVIEW_REQUIRED`; `6 validated`, `100 provisional`). Independent Infosys FY2025 benchmark matched `14/14` expected outcomes (`10` computed + `4` unavailable). All `151` tests and Ruff checks passed. See [working capital report](docs/analysis/WORKING_CAPITAL.md). Stage 3E awaits separate approval.

## Stage 3C baseline

Stage 3C implemented 24 read-only financial ratios across profitability, liquidity, leverage, coverage and efficiency with metric-specific Stage 3B gating, explicit proxy labelling and `cfo_to_cash_interest_paid` separation. Corpus run produced 892 results (`368 COMPUTED`, `291 INSUFFICIENT_DATA`, `233 REVIEW_REQUIRED`; `7 validated`, `361 provisional`). Independent Infosys FY2025 benchmark matched `24/24` expected outcomes (`14` computed + `10` unavailable/gated). All `142` tests and Ruff checks passed. See [ratios report](docs/analysis/RATIOS.md). Stage 3D awaits separate approval.

## Stage 3B baseline

Stage 3B evaluated 669 accounting checks across existing prepared records. 134 passed, 387 lacked necessary data and 148 required review. The four-company source-specific development benchmark matched 58 expected outcomes, consisting of 44 completed equations and 14 correctly unavailable checks. The original 94 tests and 30 new tests passed. See [validation benchmark](docs/analysis/VALIDATION_BENCHMARK.md) and [rules](docs/analysis/VALIDATION_RULES.md). Stage 3C awaits separate approval.

## Stage 3A baseline

Stage 3A has been implemented and tested on 20 existing PDF exports. It prepares metric-specific inputs and retains source provenance. The original 71 tests and 23 new tests passed. Independent visual reference checking matched 72 of 78 reported Infosys cells. Six remain missing or in review, and two tax subtotal cells were unavailable in the statement. See [preparation report](docs/analysis/PREPARATION.md).

Stage 3A was reviewed and approved.

## Milestone 2.1 baseline

All 20 reports reprocessed. [Reliability report](docs/extraction/RELIABILITY.md) records 106 correct of 110 applicable PDF observations, a real workbook check and a separate scanned-page OCR check. The four unresolved observations are on HCLTech FY2024 page 286. All 71 tests passed. Initial Git publication was completed.

## Milestone 1 acceptance

- Python 3.12 environment and locked dependencies installed. Local Git initialized. Private inputs excluded.
- Company, statement and observation contracts cover periods, scope, provenance, exact values, missing data and review states.
- 70 unique definitions span all three statements. Unit tests exercise imports, rejection paths and valid records. See [test results](PROJECT_MEMORY.md).
- All eight project documents are present. Original files retained.

## Remaining milestones in dependency order

| Milestone | Additional inputs | Acceptance evidence |
|---|---|---|
| 2 Extraction | Real PDFs and an Excel sample | Manually benchmark one Infosys report first. Locate three consolidated statements, periods, units and source positions. Support corrections. Then assess TCS, HCLTech and Wipro. |
| 3 Validation | Extracted records | Reconcile assets, profit and cash with disclosed adjustments and rounding tolerances. Flag missing, conflicting and duplicate data without rewriting values. |
| 4 Storage | PostgreSQL access and isolated test database | Migrate cleanly, round-trip decimals, deduplicate documents and preserve revisions. |
| 5 Peers | Mock responses, authorized credentials for live tests | Review three listed suggestions and sources, request only missing periods and support offline fallback. |
| 6 API | Tested services | Exercise documented upload, review, history and peer endpoints including invalid requests. |
| 7 Interface | API and Node.js | Demonstrate upload through review, correction, approval and history in a browser. |
| 8 Integration | Independently verified reference observations | Report correct/extracted, extracted/applicable and correct/applicable counts by company and year before and after corrections. Disclose missing inputs. |

## Milestone 2 results

The [inventory](docs/extraction/REPORT_INVENTORY.md) confirms 20 distinct reports and no missing HCLTech year. The selected Infosys report covers FY2024–25. Independent visual transcription preceded value extraction. PDF processing and benchmarking preceded XLSX implementation.

The [benchmark](docs/extraction/BENCHMARK_RESULTS.md) recorded 58/58 correct for Infosys and 68/70 across the four FY2025 samples. Pooled accuracy was 100%, coverage 97.14%, overall correct 97.14% and false acceptance 0%. TCS total equity in two periods requires review. No accounting validation has run.

All 66 tests passed, including synthetic OCR, spreadsheet, multi-page, number parsing and manual flags. The batch processed all 20 PDFs. Review exports are local. Real XLSX and scanned annual report validation remain open. See [limitations](docs/extraction/KNOWN_LIMITATIONS.md). Stop for approval before M3.
