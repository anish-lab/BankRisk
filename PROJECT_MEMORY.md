# BankRisk project memory

## Block 2 · Cross-stage integration audit (Stages 3C–3G)

Performed full read-only integration audit across Stages `3A–3G` (all 9 snapshots, upstream SHA-256 hash chain, observation ID traceability, duplicate keys, formula consistency, null/severity/Decimal invariants, proxy labelling, contextual metric protection, strict standard isolation, zero `3C`/`3D` metric overlap, and immutability). All `15/15` automated checks passed. Caught and fixed **1 genuine integration defect** (`3E → 3F` `DQ-002`): `ConsistencyIssue` lacked an explicit `basis`, causing `warnings.py` to attach TCS `standalone` restatement conflicts to `consolidated` and Wipro `IND AS` conflicts to `IFRS`. Added optional `basis: Basis | None = None` to `ConsistencyIssue` (`schemas/trends.py`), populated it in `analysis/trends.py`, preferred `iss.basis` in `analysis/warnings.py`, and added regression test `test_consistency_issue_preserves_exact_basis_in_warnings`. Regenerated `stage3e` and `stage3f` snapshots and verified exact basis attribution. Full suite: **`171 passed in 9.92s`**; full Stage `3A–3G` Ruff check: **`All checks passed!`**. See [Block 2 audit report](docs/analysis/BLOCK2_AUDIT.md). Awaiting approval to commit the audit fix and publish Block 2 (`3C–3G`). No pushes, merges or Stage 3H work.

## Milestone 3 · Stage 3G awaiting review

Stage 3F approved and committed locally as `33c12ab` (`feat: implement explainable financial risk warning engine`; not pushed). Added `backend/app/schemas/peers.py`, `backend/app/analysis/peers.py`, `scripts/compare_peers.py`, `scripts/benchmark_peers.py`, `tests/unit/test_peers.py` and `docs/analysis/PEERS.md`. Updated status in `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` and `PHASE_1.md`. No runtime dependencies, catalogue changes or Stage 3A–3F edits.

Implements peer comparison and analytical benchmarking across 21 metrics (liquidity, profitability, leverage, working capital, cash flow, 5-year CAGRs) using exact 50-digit `Decimal` arithmetic: R-7 linear-interpolation quantiles (`Q1`/`median`/`Q3`/`IQR` requiring `n>=3`), tie-aware mid-rank percentiles, competition ranking, contextual protection for `employee_cost_ratio`/`nwc_to_revenue`, strict scope/currency/period/standard isolation (never mixes explicit `IFRS` and `IND AS`; optional `--allow-unconfirmed-standard` flags results `provisional`), full excluded-peer transparency and zero modification of Stage 3F risk severities.

Strict FY2025 `IND AS`-only run excluded all `standard=None` and `IFRS` rows cleanly (Wipro only: `16` metrics `n=1`, `5` `n=0`). Opt-in FY2025 run (`--allow-unconfirmed-standard`, `provisional`): `7` metrics `n>=3`, `9` `n=2`, `2` `n=1`, `3` `n=0`; FY2026 run: `5` `n>=3` (incl. 5-year revenue & asset CAGRs), `7` `n=2`, `8` `n=1`, `1` `n=0`; all `inputs_unchanged: true`. Independent FY2025 statistical benchmark: **`6/6 match`**. Tests: **`170 passed in 8.68s`** (`165` baseline + `5` new); Ruff passed on all five new Stage 3G Python files. Block 2 (Stages 3C–3G) complete; Stage 3H, frontend and Git publication await explicit approval.

## Milestone 3 · Stage 3F awaiting review

Stage 3E approved and committed locally as `c74ae9b` (`feat: implement multi-period financial trends and growth analysis`; not pushed). Added `config/warning_thresholds.yaml`, `backend/app/schemas/warnings.py`, `backend/app/analysis/warnings.py`, `scripts/detect_warnings.py`, `tests/unit/test_warnings.py` and `docs/analysis/WARNINGS.md`. Updated status in `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` and `PHASE_1.md`. No runtime dependencies, catalogue changes or Stage 3A–3E edits.

Implements 12 deterministic, context-aware rules across liquidity, leverage, profitability (including historical/peer-gated `PROF-002` employee cost ratio), cash conversion, profit-vs-CFO divergence, working capital, debt servicing, historical deterioration and separated `data_quality` signals (`DQ-001`–`DQ-003`). Severities: `informational`, `low`, `moderate`, `high`, `critical`. Illustrative thresholds live in `config/warning_thresholds.yaml` (`version: "1.0"`); every signal includes formula, evidence, observation IDs, limitations, persistence and credit disclaimer (no PD/creditworthiness claims or JPMorgan policy inventions). Deduplicates via canonical `dedup_key`; never treats missing data as `CLEAR` or `0`.

Corpus run (20 PDFs): 330 signals (`5` duplicates suppressed), `45 TRIGGERED` (`14 financial_risk`, `31 data_quality`), `158 CLEAR`, `108 INSUFFICIENT_DATA`, `19 REVIEW_REQUIRED`; severities `15 informational`, `14 low`, `9 moderate`, `7 high`, `0 critical`; `inputs_unchanged: true`. Real-data sanity check confirmed Wipro FY2022–2023 margin/employee-cost escalations, Infosys FY2022–2023 margin/divergence and FY2025 DSO stretch, zero false positives on Infosys's structurally high employee cost share, and TCS gaps isolated as `data_quality`. Tests: **`165 passed in 10.83s`** (`159` baseline + `6` new); Ruff passed on all four new Stage 3F Python files. Stage 3G awaits approval. No commits for 3F and no pushes.

## Milestone 3 · Stage 3E awaiting review

Stage 3D approved and committed locally as `f9e6e8e` (`feat: implement working capital and cash flow analysis`; not pushed). Added `backend/app/schemas/trends.py`, `backend/app/analysis/trends.py`, `scripts/analyze_trends.py`, `scripts/benchmark_trends.py`, `tests/unit/test_trends.py` and `docs/analysis/TRENDS.md`. Updated status in `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` and `PHASE_1.md`. No runtime dependencies, catalogue changes or Stage 3A–3D edits.

Implements multi-period trends across 19 reported/calculated series (5-year revenue/profit, margins in bps, assets/liabilities/debt, CFO/CFI/CFF/FCF, ratios), exact `Decimal.ln()/exp()` CAGRs (zero floats, anniversary integer years, rejecting non-positive starts/ends and `<1` yr), strict negative/zero/sign-flip growth guards (`loss_narrowed`, `loss_expanded`, `turned_profitable`, `turned_loss`, never % from negative bases), profit-vs-cash YoY divergence, objective deterioration indicators and accounting-standard/scope/period-length consistency checks. Real-data audit caught and fixed `cash_flow_investing`/`cash_flow_financing` outflows being labelled `loss_expansion`.

Corpus run (20 PDFs): 138 series, 533 YoY changes (290 `COMPUTED`, 193 `INSUFFICIENT_DATA`, 50 `REVIEW_REQUIRED`), 49 `COMPUTED` CAGRs, 24 profit-vs-cash checks (`6 profit_outpaced_cfo`, `4 aligned`, `3 cfo_outpaced_profit`, `11 unavailable`), consistency issues (`7 restatement_conflict`, `3 multiple_scopes`, `1 multiple_standards`, `3 missing_intermediate_year`); `inputs_unchanged: true`. Independent Infosys FY2024→FY2025 benchmark built from `data/analysis/stage3a/infosys_visual_reference.csv`: **`8/8 match`**. Tests: **`159 passed in 8.84s`** (`151` baseline + `8` new); Ruff passed on all five new Stage 3E Python files. Pre-commit documentation checks recorded unresolved `standard=None` classifications for Infosys, HCLTech and TCS (all tagged `accounting_standard_unconfirmed`, whereas Wipro separates explicit `IND AS` and `IFRS`) and explained why TCS only has a 5-year CAGR for `total_liabilities_effective` (`11.10%`): IS/CF lack `2021`/`2025`/`2026` inputs (2-year CAGRs only), `total_assets` lacks `2021` and has `2026` in `review_required` (3-year CAGR), and `total_equity` lacks `2021` and has `2025`/`2026` in `review_required` (2-year CAGR). Stage 3F awaits approval. No pushes.

## Milestone 3 · Stage 3D awaiting review

Stage 3C approved and committed locally as `d426d5a` (`feat: implement financial ratio analysis engine`; not pushed). Added `backend/app/schemas/working_capital.py`, `backend/app/analysis/working_capital.py`, `scripts/analyze_working_capital.py`, `scripts/benchmark_working_capital.py`, `tests/unit/test_working_capital.py` and `docs/analysis/WORKING_CAPITAL.md`. Updated status in `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` and `PHASE_1.md`. No runtime dependencies, catalogue changes or Stage 3A/3B/3C edits.

Implements 16 read-only working capital and cash flow metrics (`net_working_capital`, `operating_working_capital`, `nwc_to_revenue`, `dso`, `dio`, `dpo`, `cash_conversion_cycle`, `free_cash_flow`, `fcf_margin`, `cfo_to_pat`, `cfo_to_ebitda_proxy`, `capex_to_da`, `accruals_to_assets`, `dividend_payout_to_cfo`, `dividend_payout_to_fcf`, `cash_flow_pattern`) using exact `(end - start).days + 1` period lengths, multiply-before-divide day calculations, average balances, sign-convention gating (`capital_expenditure_sign`, `dividends_paid_sign`), `is_proxy=true` on `cfo_to_ebitda_proxy`, strict missing-component propagation, Stage 3B `FAIL` gating and SHA-256 input verification.

Contract assets/liabilities evaluation: found 272 quarantined rows mentioning contract/unbilled/unearned balances across TCS, HCLTech, Wipro and Infosys, but labels are inconsistent, combined or font-corrupted (and Infosys lists combined `Trade receivables and unbilled revenue` on cash flow). Deferred catalog additions until extraction mapping and independent PDF note verification are approved; assumption explicitly recorded on `operating_working_capital`, `dso` and `cash_conversion_cycle`.

Caught and fixed 2 bugs during testing: explicit `status="COMPUTED"` on `cash_conversion_cycle` omitted `value=ccc_val`; day-turnover division-before-multiplication introduced `1e-38` error on leap-year `366/366`. Corpus run (20 PDFs): 548 results — 106 `COMPUTED` (6 `validated`, 100 `provisional`), 354 `INSUFFICIENT_DATA`, 88 `REVIEW_REQUIRED` (47 presentation-only, 25 unresolved input, 9 mixed-document, 7 both); `inputs_unchanged: true`. Infosys FY2025 scoped run: 32 results (21 `COMPUTED`: 14 `validated`, 7 `provisional`; 11 `INSUFFICIENT_DATA`). Independent Infosys FY2025 benchmark: **`14/14 match`** (10 computed + 4 unavailable; exact `diff=0` on NWC and FCF). Tests: **`151 passed in 8.90s`**; Ruff passed on all five new Stage 3D Python files. Stage 3E awaits approval. No commits for 3D and no pushes.

## Milestone 3 · Stage 3C awaiting review

Block 2 architecture (Stages 3C–3G) approved with 6 refinements; Stage 3C only authorized. Added `backend/app/schemas/ratios.py`, `backend/app/analysis/ratios.py`, `scripts/compute_ratios.py`, `scripts/benchmark_ratios.py`, `tests/unit/test_ratios.py` and `docs/analysis/RATIOS.md`. Updated milestone status in `AGENTS.md`, `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` and `PHASE_1.md`. No runtime dependencies, catalogue changes or Stage 3A/3B edits.

Implements 24 read-only ratios (profitability, liquidity, leverage, coverage, efficiency) using dynamic-precision `Decimal` arithmetic, exact SHA-256 input verification, metric-specific Stage 3B validation gating, explicit `is_proxy=true` labelling for EBIT/EBITDA/interest-coverage proxies, renamed `cfo_to_cash_interest_paid` (sign-convention gated and distinct from accrual `interest_coverage_proxy`), `current_debt_maturities` double-counting guards, average-balance default (optional `ending_balance`), zero/negative denominator `NOT_APPLICABLE` handling and separate `RatioPresentation` confirmations.

Corpus run (20 PDFs): 892 results — 368 `COMPUTED` (7 `validated`, 361 `provisional`), 291 `INSUFFICIENT_DATA`, 233 `REVIEW_REQUIRED` (162 presentation-only, 28 unresolved input, 23 mixed-document, 20 both); `inputs_unchanged: true`. Infosys FY2025 report-scoped run: 48 results (FY2024–FY2025: 25 `COMPUTED`, 17 `validated`, 8 `provisional`, 19 `INSUFFICIENT_DATA`, 4 `REVIEW_REQUIRED`). Independent Infosys FY2025 benchmark built from `data/analysis/stage3a/infosys_visual_reference.csv`: **`24/24 match`** (14 computed within `1e-26` + 8 `INSUFFICIENT_DATA` + 2 `REVIEW_REQUIRED`). Initial benchmark CSV listed `roe_parent` as `REVIEW_REQUIRED`; verified Stage 3A records the unmapped attribution fields as `insufficient_data`, aligning expectation to `INSUFFICIENT_DATA`.

Tests: `rtk uv run --locked python -m pytest -q` passed `142 passed` (126 baseline + 16 new). `uv run --locked ruff check` passed on all five new Stage 3C Python files. Queued Block 2 refinements for 3D–3G recorded in `docs/analysis/RATIOS.md` (3D contract assets/liabilities evaluation; 3E no % growth from negative bases — report absolute change & loss narrowing/expansion; 3F employee cost warnings require historical/peer context; 3G explicit quartile/percentile/ranking methodology). Stage 3D awaits explicit approval. No commits or pushes.

## Milestone 3 · Stage 3B awaiting review

Stage 3A approved and Stage 3B authorized. Added backend/app/schemas/validation.py, backend/app/analysis/validation.py, scripts/validate_financials.py, scripts/benchmark_validation.py, tests/unit/test_validation.py and tests/unit/test_validation_regression.py. Added docs/analysis/VALIDATION_RULES.md and VALIDATION_BENCHMARK.md. Updated current milestone status in AGENTS, README, ARCHITECTURE, ROADMAP, PHASE_1 and PREPARATION. No runtime dependencies or catalogue changes.

Rules use independent extracted observations with exact Decimal arithmetic and half-last-displayed-digit rounding bounds. They retain both sides, differences, statuses and source lineage. Missing subtotal expected amounts are separately calculated, and cannot repair the original records. Income, tax, equity components and cash bridges require explicit report-specific presentation confirmation where definitions could differ. Repeated/circular operands and incompatible source contexts require review or rejection. No statement-wide blocking is applied.

Re-rendered Infosys FY2025 and comparative statements and note 2.9, and recorded four extra share-capital and other-equity reference cells. Rechecked HCLTech, TCS and Wipro Ind AS FY2025 balance sheets and their comparative columns. Cash note confirms the cash definition for Infosys; FX appears outside net movement. The two income statement tax subtotals are unreported and the six attribution cells remain unresolved. Separate reference and expected calculation data live under ignored data/analysis/stage3b. No original extraction, preparation or prior reference files were altered.

Corpus run: 669 checks, 134 PASS (9 source-reference matched, 125 provisional), 0 FAIL, 387 INSUFFICIENT_DATA, 148 REVIEW_REQUIRED. 44/44 completed report-specific benchmark comparisons matched independently checked figures and arithmetic; 14/14 unavailable outcomes matched. All 58 expected outcomes matched. Source data correctness remains separate from arithmetic correctness. See [benchmark](docs/analysis/VALIDATION_BENCHMARK.md).

Baseline 94 tests passed; final full suite 124 tests passed including 30 new tests. Ruff passed on all six new Python files after cleanup of style and loop-binding warnings. All 20 source documents and represented extraction export hashes and Stage 3A prepared JSON unchanged. Stage 3C awaits explicit approval. Local branch and existing documentation modifications preserved. No commits, pushes, new services or deployment.

### Option A audit close-out

Audited `schemas/validation.py`, `analysis/validation.py`, `scripts/validate_financials.py` and `scripts/benchmark_validation.py` with no code changes. Confirmed additive/subtractive formulas, dynamic `Decimal` precision, inclusive half-last-digit rounding bounds, zero vs null handling, no zero-denominator operations and strict input immutability. Live checks: `rtk uv run --locked python -m pytest -q` passed `124 passed in 1.52s`; `uvx --offline ruff check` passed on all six Stage 3B Python files (`ruff` is not declared in `pyproject.toml` dev group). All four company benchmarks matched (`infosys` 34/34, `HCLTech` 8/8, `TCS` 8/8, `Wipro` 8/8; `inputs_unchanged: true`). Of 148 `REVIEW_REQUIRED` checks: 99 are missing presentation confirmation only, 33 combine missing presentation with data/context issues (25 mixed-document, 8 unresolved input), and 16 are data/context issues only (12 TCS unresolved input, 4 TCS FY2022 mixed-document). Two Infosys `BS-007` PASS checks are marked `provisional` in Stage 3B JSON because `equity_share_capital`/`other_equity` are `not_checked` in the Stage 3A snapshot (verified separately in the Stage 3B supplementary reference CSV). No unverified presentations approved; no Stage 3C work, commits or pushes.

### Post-approval cleanup

Stage 3B approved. Completed two requested minor improvements without modifying extraction, preparation or validation rules: pinned `ruff==0.17.8` in `pyproject.toml` `[dependency-groups] dev` and updated `uv.lock` (`uv sync --locked` installed it); generalized `scripts/benchmark_validation.py` via `parse_expected()` to accept explicit `expected`/`actual`/`tolerance` columns with `unit` (validated against `SCALE`) and optional `currency` (checked against `r.target.basis.currency`), while preserving backward compatibility with legacy `*_crores` CSVs and rejecting mixed columns or unsupported units. Added two regression tests in `tests/unit/test_validation_regression.py`. Final checks: `rtk uv run --locked python -m pytest -q` passed `126 passed in 3.25s`; `uv run --locked ruff check` passed on all six Stage 3B Python files; all four legacy company benchmarks re-verified (`infosys` 34/34, `HCLTech` 8/8, `TCS` 8/8, `Wipro` 8/8). Stage 3C not started; no commits or pushes.

## Milestone 3 · Stage 3A awaiting review

The user approved the local branch feature/financial-validation-analysis and Stage 3A only. Created the branch from published 4d45ea3, preserving the three commits and the pending README and memory changes. Added backend/app/schemas/analysis.py, backend/app/analysis/__init__.py and preparation.py, scripts/prepare_financials.py and tests/unit/test_preparation.py. No new dependency or catalogue changes. Updated README, AGENTS, PHASE_1, ARCHITECTURE, ROADMAP and docs/analysis/PREPARATION.md.

Preparation uses the existing 70 definitions and groups by company, scope, standard, currency and reporting dates. It retains composite source IDs and checks raw/normalized amounts and source hashes. Identical values are grouped, rounding overlap is provisional and unresolved conflicting values remain withheld. Individual eligibility requests depend only on their specified fields. Unknown standards remain explicit. No accounting equations or ratios have been run.

Re-rendered original Infosys PDF 274–277 and 283–284 with Poppler. Transcribed 78 numeric cells and two unreported tax subtotal entries to a new local visual reference independently of the parser. The comparison matched 72 cells and left six attribution cells unresolved. The original reference file and all extraction exports were preserved. Formula correctness will be assessed independently in subsequent stages.

The corpus run checked all 20 source documents and extraction exports. All hashed inputs remained unchanged. Across 2,612 prepared field keys, 1,344 are provisional, 1,219 insufficient data and 49 review required. Quarantine retains 6,210 unmapped or unassignable candidates. Four primary reports lack selected consolidated income and cash flow inputs. See [Stage 3A report](docs/analysis/PREPARATION.md) for detailed counts, assumptions and commands.

Tests: baseline 71 passed. Final locked suite 94 passed including 23 new tests. Ruff passed for new files after formatting. M3B awaits explicit approval. Changes remain local and uncommitted; no push.

## Initial GitHub synchronization

Published and verified on main via normal push. A fresh remote clone matched all 35 file paths, modes and object hashes and all three commit IDs. Foundation 554290e51ebb77c1695541a289062d5e7ad83769, extraction f0164b9d97f98ebc950bc00079c03f92381c9ed8, documentation 4d45ea320c0606df448611e5ad944d090a58f67f. GitHub HEAD points to main. This post-publication verification note and README snapshot link are local pending a future authorized commit. Milestone 3 remains paused.

Approved for [anish-lab/BankRisk](https://github.com/anish-lab/BankRisk) on main, with no Milestone 3 authorization. The remote advertised no refs at preflight. The three-commit publication includes foundation 554290e51ebb77c1695541a289062d5e7ad83769, extraction f0164b9d97f98ebc950bc00079c03f92381c9ed8 and the documentation commit containing this entry. See [main history](https://github.com/anish-lab/BankRisk/commits/main/) for the documentation hash. The locked preflight suite passed all 71 tests.

## Milestone 2.1 · Awaiting review

- Rechecked AGENTS.md, PHASE_1.md and current implementation. No M3 approval. Updated backend/app/extraction.py, workbook.py, scripts/extract_report.py and benchmark_extraction.py. Added scripts/review_summary.py and tests/unit/test_reliability.py. No new runtime dependency.
- Found the missing TCS letter in a zero-width PDF span. Kept original word evidence. Separated probable page content from candidates while retaining source IDs. Added sheet-specific evidence for missing scope and currency. Updated .gitignore, contributor notes, roadmap, README, Phase 1 and extraction docs.
- Preserved the local M2 JSON snapshot and transcribed 40 additional FY2024 observations from four original balance sheets. Reprocessed 20 PDFs and rechecked hashes. Same-sample coverage and overall correct rate went from 104/110 to 106/110. Accuracy 106/106, false acceptance 0/106. Of 6,424 previous review candidates, 15 recovered, 824 separated and 5,585 remain in active review. See [full results](docs/extraction/RELIABILITY.md).
- Eight Microsoft workbook values matched published balances with explicit currency and scope. Eight OCR figures matched the scanned FRASER page, with manual interpretation required. Four HCLTech references remain unresolved. No records analyst-approved.
- First expanded test run had 70 passes and one test fixture failure from a missing rectangle. Fixed the mock page dimensions. Final locked run passed 71 tests in 1.25 seconds. Ruff passed on changed modules, scripts and reliability tests.
- Git origin configured locally for anish-lab/BankRisk. Remote advertised no refs at inspection. No staging, commits, pushes or deployment. Recheck remote history before publication. Await separate approval for Git operations and M3.

## 2026-12-21 · Milestone 1 complete

The user authorized foundation work only. Local Git was initialized without a commit. Existing data/raw and docs/BankRisk_Project_Overview.pdf were preserved. No paid calls, database changes or deployment.

### Files and decisions

- .python-version, pyproject.toml, uv.lock and local .venv isolate Python 3.12.6 from the default interpreter. Pydantic checks contracts, PyYAML loads definitions, iso4217 checks currencies and pytest runs synthetic tests.
- .gitignore excludes reports under data/, secrets and generated files. .env.example has blank future settings.
- backend/__init__.py, backend/app/__init__.py and backend/app/schemas/__init__.py establish packages. catalog.py in schemas indexes config/financial_fields.yaml. financial.py defines companies, statements, sources and financial observations.
- tests/unit/test_foundation.py exercises synthetic inputs only.
- README.md, AGENTS.md, PROJECT.md, ARCHITECTURE.md, ROADMAP.md, PHASE_1.md, DATA_DICTIONARY.md and PROJECT_MEMORY.md describe actual scope, operations, decisions and future gates.

The catalogue contains 34 balance sheet, 19 income and 17 cash flow fields. EPS stays in individual units. Decimal strings preserve precision. Missing amounts require reasons. Balance sheets use a date and flows use a range. Source-backed corrections reference earlier records instead of editing them.

### Verification and limitations

- Final locked sync succeeded and the full suite passed again (39 passed in 0.81 seconds). Separate checks confirmed eight Markdown documents, local link targets, all 70 definitions against the dictionary, and Git exclusions for all 20 reports, .env and .venv.

- uv sync --locked succeeded. The first python -m pytest -q run passed 39 tests in 0.63 seconds. No failing foundation test was observed. Renamed the shared positive integer type for page and version clarity.
- Header checks found 20 PDF headers. SHA-256 comparison found 19 distinct files. data/raw/HCLTech/FY2023.pdf and FY2024.pdf are byte-identical. Neither was changed. Confirm the actual period and obtain the missing report if needed. Filenames do not establish coverage.
- No Excel sample was seen in the project inventory. No financial document content was extracted or benchmarked. Schema checks do not reconcile accounts, validate evidence against a document or persist records.

## Milestone 2 · Extraction delivered for review

M1 approved. M2 only authorized. Stage 2A found 20 unique current hashes. HCLTech 2023 and 2024 are different reports now. PDF 282 and 286 respectively establish their March year ends. Infosys FY2025 PDF 274 and 276 establish March 2025, FY2026 PDF 285 and 287 establish March 2026. All original checksums matched after processing.

Before value extraction, visually transcribed six Infosys pages rendered with Poppler. Stored 58 applicable references and two unavailable income statement tax subtotals. Later added total assets and equity spot checks for both columns of HCLTech, TCS and Wipro. Local references are in data/reference and results in data/processed, both Git-ignored.

### Implementation and fixes

- Updated pyproject.toml and uv.lock for PyMuPDF, pdfplumber, Pillow and OpenPyXL. Used installed Tesseract English data for a synthetic scan. Standard CSV and Decimal were sufficient without a new dataframe dependency.
- Added backend/app/extraction.py, workbook.py and config/terminology.yaml. Reused the M1 contracts. Added scripts/inspect_report.py, extract_report.py, run_inventory.py and benchmark_extraction.py plus tests/unit/test_extraction.py.
- First pass matched narrative references. Restricted headings and kept unsupported rows in review. Investigated broken currency text with pdfplumber. Added rupee font evidence, rotated titles, split number groups and distinct Ind AS and IFRS keys. TCS text corruption still prevented two total equity matches.
- Updated all eight root documents and added inventory, design, benchmark and limitation notes under docs/extraction. No database, AI, frontend or subsequent milestone work.

### Evidence and next gate

Locked sync succeeded. Final pytest run passed 66 tests in 1.21 seconds including all 39 foundation tests. Ruff passed on the seven new Python files after cleanup. A second full batch reproduced 8,430 candidates, 2,006 unreviewed values and 6,424 review rows. Checked page image presence for all candidates.

Accuracy 68/68, coverage 68/70, overall 68/70, false acceptance 0/68 on the selected references only. See [results](docs/extraction/BENCHMARK_RESULTS.md). Manual company names supplied. The remaining 16 PDFs were processed without value benchmarks. No real Excel or scanned report benchmark. Further work includes more independent references, broken text layouts and reviewer triage. Await approval before M3.
