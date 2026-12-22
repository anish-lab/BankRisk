# BankRisk project memory

## Initial GitHub synchronization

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
