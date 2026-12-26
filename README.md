# BankRisk

[GitHub repository](https://github.com/anish-lab/BankRisk) · [Main branch history](https://github.com/anish-lab/BankRisk/commits/main/)

[Verified initial source snapshot through Milestone 2.1](https://github.com/anish-lab/BankRisk/tree/4d45ea320c0606df448611e5ad944d090a58f67f)

Clone the project with `git clone https://github.com/anish-lab/BankRisk.git` and open the BankRisk directory. Financial reports, local exports and credentials are excluded.

BankRisk extracts draft corporate financial observations from PDFs and structured XLSX workbooks. It provides local source previews and manual review flags.

Stage 3A adds read-only preparation of financial inputs. It groups observations by financial context, preserves evidence and exposes provisional, insufficient-data and review-required states. See [preparation methodology and run instructions](docs/analysis/PREPARATION.md).

Stage 3B reconciles financial statements using source-aware equations, precise decimal rounding tolerances and separate validation results. See [validation rules and commands](docs/analysis/VALIDATION_RULES.md) and [measured results](docs/analysis/VALIDATION_BENCHMARK.md).

Stage 3C computes 24 read-only financial ratios (profitability, liquidity, leverage, coverage, efficiency) with validation gating, explicit proxy labelling and independent benchmark checks. See [ratios methodology and results](docs/analysis/RATIOS.md).

Stage 3D adds 16 read-only working capital and cash flow metrics (NWC, OWC, DSO/DIO/DPO/CCC, FCF, CFO/PAT, accruals, payout and cash-flow pattern) with exact day counts and sign-convention checks. See [working capital methodology and results](docs/analysis/WORKING_CAPITAL.md).

Stage 3E adds multi-period trends, YoY changes (with negative/zero/sign-flip guards), exact `Decimal` CAGRs, profit-vs-cash divergence, deterioration indicators and basis/period consistency checks. See [trends methodology and results](docs/analysis/TRENDS.md).

Stage 3F adds deterministic, explainable financial risk and data-quality screening signals using configurable thresholds in `config/warning_thresholds.yaml`. See [warnings methodology and results](docs/analysis/WARNINGS.md).

Stage 3G adds read-only peer comparisons and analytical benchmarking with exact R-7 quantiles, tie-aware mid-rank percentiles, strict comparability gating and exclusion transparency. See [peer benchmarking methodology and results](docs/analysis/PEERS.md).

## Local setup

From the repository root with Git, uv and Python 3.12 available, run the following in PowerShell. The commands use the local RTK wrapper. Without RTK, omit the leading rtk.

```powershell
rtk uv sync --locked
rtk uv run --locked python -m pytest -q
```

uv creates .venv from pyproject.toml and uv.lock. The local synthetic tests need no reports or API credentials; PostgreSQL tests use a separate disposable `TEST_DATABASE_URL`. Keep private reports in ignored data/raw/<company>/ folders.

For the PostgreSQL-backed API and worker, follow the [backup, migration, import and startup commands](docs/dashboard/DATABASE_SCHEMA.md) and [job API guide](docs/dashboard/API.md).

The React workspace supports company coverage and saved runs, financial statements and ratios, working capital and cash flow, trends, accounting validation, risk and data quality, peer benchmarking, and report processing. Once PostgreSQL is migrated and the API and worker are running, start the frontend from the repository root:

```powershell
rtk proxy npm --prefix frontend ci
rtk proxy npm --prefix frontend run dev
```

Open [BankRisk](http://localhost:5173). The [frontend handoff](FRONTEND_HANDOFF.md) covers local sign-in and the optional read-only demo. Analytical workflows require authorized local reports or an imported corpus. Reports, credentials, database backups and generated outputs are stored under ignored local paths.

### Verification

```powershell
rtk proxy npm --prefix frontend test
rtk proxy npm --prefix frontend run lint
rtk proxy npm --prefix frontend run build
rtk uv run --locked ruff check .
rtk uv lock --check
```

Use a separate PostgreSQL database for the full backend tests and real-corpus checks. With `TEST_DATABASE_URL` set to a fresh disposable database, `rtk uv run --locked python -m scripts.verify_analysis_corpus --worker` checks prepared inputs and analytical outputs against the direct engines. Use a **different** empty database named `bankrisk_3i_live_*` to run `rtk uv run --locked python -m scripts.verify_job_lifecycle data/raw/Infosys/FY2025.pdf` with an authorized local PDF. The lifecycle verifier starts its own API and worker, checks upload, deduplication, permission enforcement and job transitions, and records logs under ignored `data/phase3i/`.

Corpus parity measures agreement with the direct financial engines. Fresh uploads can have unavailable or provisional results without reviewed source context, and small peer cohorts restrict benchmarking. Evidence exposes source metadata and calculations. Linked forecasts, valuation, corporate credit assessment and financial advisory are implemented. Portfolio analysis and embedded source documents remain future work.

## Guide

- [Purpose](PROJECT.md) and [reliability measurements](docs/extraction/RELIABILITY.md)
- [Architecture](ARCHITECTURE.md) and [financial definitions](DATA_DICTIONARY.md)
- [Phase 1](PHASE_1.md), [roadmap](ROADMAP.md) and [development record](PROJECT_MEMORY.md)
- [Contributor instructions](AGENTS.md)

## Inspect and review

Run these from the project root. The inventory scans all PDFs in data/raw company subfolders. Original documents, generated exports and reference data are local only. Substitute your own input and resulting hash folder. The test suite uses synthetic data.

```powershell
rtk uv run --locked python -m scripts.inspect_report
rtk uv run --locked python -m scripts.review_summary
rtk uv run --locked python -m scripts.extract_report data/raw/Infosys/FY2025.pdf --company "Infosys Limited"
rtk uv run --locked python -m scripts.benchmark_extraction data/reference/Infosys/FY2025/reference_figures.csv data/processed/Infosys/FY2025/a2b9acdfbe79586f/statements.json
```

Run scripts.review_summary after exports exist. It reads PDF results and source-matched reference CSVs. The optional baseline snapshot is local only. Probable signature and footer content is separated into page_content.csv. Uncertain candidates stay in review_required.csv. All rows remain in observations.csv.

Use an XLSX path for workbooks. Where scope and currency are omitted from a balance sheet, --workbook-context accepts a local JSON file with sheet, scope, currency and evidence. Supply independently verified information only. For sparse image PDF pages add --ocr and set TESSDATA_PREFIX to the Tesseract tessdata directory with eng.traineddata. Specify the legal name if company detection is uncertain.

Open preview.md in the printed output directory. Inspect the original page and table. To flag a row, put its ID on a separate line in flags.txt and rerun extraction. Its raw text remains available in review_required.csv and its amount becomes null. statements.json includes page warnings. See [results](docs/extraction/BENCHMARK_RESULTS.md) and [limitations](docs/extraction/KNOWN_LIMITATIONS.md).

## Financial modeling & valuation (Phase 3 Blocks A–D5)

Linked three-statement forecasting, scenario/sensitivity/funding analysis, DCF & comparable valuation, immutable PostgreSQL persistence (`0004_forecast_valuation`), FastAPI/worker integration (`/api/v1/forecasts/*`, `/api/v1/valuations/*`), and the React **Modeling** workspace tab are verified end-to-end on `feature/financial-forecasting-valuation` (`232` backend tests, `10` frontend tests).

```powershell
# Migrate, start API, worker and frontend
uv run --locked alembic upgrade head
uv run --locked uvicorn backend.app.main:create_app --factory --host localhost --port 8000
uv run --locked python -m backend.app.worker
# In frontend/: npm run dev (set VITE_API_URL if using a non-default API port)

# Reproduce local reference forecast (ignored local config)
uv run --locked python -m scripts.run_reference_case --config data/analysis/d1/wipro_indas_fy2025_reference.json --output data/analysis/d1/wipro_indas_fy2025_output.json
```

See [FORECASTING.md](docs/analysis/FORECASTING.md), [VALUATION.md](docs/analysis/VALUATION.md) and [FORECAST_VALUATION_HANDOFF.md](docs/dashboard/FORECAST_VALUATION_HANDOFF.md).

## Financial advisory

The **Advisory** workspace supports deal structuring, counterfactual credit analysis, corporate financing comparison and A4 memoranda. The existing engines run through FastAPI and a PostgreSQL worker. Each result records the immutable configuration version, source references, engine version and disclosures. Use an analyst account to configure or run a case, or a viewer account to explore completed cases.

Start PostgreSQL, apply migrations, and start the API, worker and frontend using the [advisory handoff](docs/dashboard/FINANCIAL_ADVISORY_HANDOFF.md). It includes the synthetic demonstration, the authorized hypothetical Wipro workflow and printing instructions. Results depend on supplied assumptions and evidence. Annual forecasts have limited intrayear resolution, and the application leaves incomplete credit and market evidence visible for analyst review.
