# BankRisk

BankRisk is a local corporate banking research application. It helps an analyst answer three questions about a borrower. How reliable are the reported figures? Can the business service a proposed loan under stress? How would that loan change the bank’s portfolio?

The project follows an annual report from source evidence to an analyst’s decision. A reviewer can inspect the reported amount, examine reconciliation failures, change an assumption in a new version and compare the resulting cash flows or lending alternatives.

[Five-minute walkthrough](docs/interview/DEMO_SCRIPT.md) · [Financial concepts](docs/interview/FINANCIAL_CONCEPTS.md) · [Architecture guide](docs/interview/ARCHITECTURE_GUIDE.md) · [Published Phase 6 source](https://github.com/anish-lab/BankRisk/tree/feature/portfolio-management-risk-simulation)

## What an analyst can do

| Question | Workspace |
|---|---|
| Can I trust the input? | Import PDF or Excel statements, inspect source labels and pages, review uncertain observations and reconcile statements. |
| How is the company performing? | Compare margins, liquidity, leverage, working capital and cash generation over time and against eligible peers. |
| Which assumptions drive value? | Link three statements over three to five years, compare scenarios, test sensitivities and inspect DCF and comparable valuation readiness. |
| Can the borrower repay? | Examine cash available for debt service, amortization, covenant headroom, credit loss and borrowing capacity. |
| Which structure fits? | Compare pricing, risk-adjusted returns, alternative tenors and debt/equity funding mixes against explicit constraints. |
| What changes across the book? | Assess exposure, concentration and stress. Compare feasible allocations and review why alternatives failed. |

## Architecture

```mermaid
flowchart LR
    UI[React and TypeScript] -->|Authenticated requests| API[FastAPI]
    API -->|Uploads| Files[Private local files]
    API -->|Queue and query| DB[(PostgreSQL 16)]
    Worker[Python worker] -->|Claim jobs| DB
    Files --> Extract[Extraction and review]
    Worker --> Extract
    Extract --> Analysis[Validation and financial analysis]
    Analysis --> Model[Forecast and valuation]
    Model --> Credit[Credit and advisory]
    Credit -. Linked exposures .-> Portfolio[Portfolio risk]
    Worker -->|Persist results and evidence| DB
    DB -->|Run details| API
```

Python 3.12, Pydantic and Decimal support typed financial inputs and deterministic calculations. SQLAlchemy and Alembic manage persistence and migrations. Vite builds the React client. PostgreSQL stores the job queue and versioned results. Each workflow can run independently when its inputs are available.

## Local setup on Windows

### Fresh installation

Use Git, PowerShell, Docker Compose, Python 3.12, uv, RTK and a current Node LTS with npm. Use the default `main` branch for the application and interview guides. Run from the repository root.

```powershell
rtk uv sync --locked
rtk proxy npm --prefix frontend ci
.\scripts\init_local.ps1
rtk proxy docker compose up -d --wait postgres
```

For a **new installation only**, the initializer creates a user-restricted, Git-ignored `.env` with independent random database and JWT secrets. Compose binds PostgreSQL to `127.0.0.1:5433`. The API, worker, importer and Alembic read the same connection. Clear stale shell overrides first. For an initialized volume, follow the [rotation procedure](docs/dashboard/DATABASE_SCHEMA.md#local-credential-rotation). Previously published fallback credentials remain visible in Git history and must never be reused.

Keep test databases separate. [Back up existing data before migrating](docs/dashboard/DATABASE_SCHEMA.md).

```powershell
rtk uv run --locked alembic upgrade head
rtk uv run --locked alembic current  # Expected revision 0007_portfolio_risk
```

### Start the local application

After setup and on subsequent starts, run these two commands. The first checks PostgreSQL and API health and launches the background worker. The second keeps the UI running in the terminal.

```powershell
.\scripts\start_local.ps1
rtk proxy npm --prefix frontend run dev
```

Open [BankRisk](http://localhost:5173) and sign in with the authorized account. On a fresh private development instance with registration enabled, use `POST /api/v1/auth/register` in [local API docs](http://localhost:8000/docs) to provision the first administrator. Later accounts start as viewers. Use an analyst or administrator for processing. Private portfolios require ownership or administrator access. See [API and role controls](docs/dashboard/API.md).

### Prepare reference cases

The repository excludes private financial files, accounts and saved demonstration runs. If you already have the authorized reviewed corpus, run `rtk uv run --locked python -m scripts.import_local_corpus --root data/processed` against the migrated local database. Start with **Documents** to upload an authorized report. Importing reviewed exports loads source material. Analysis and private model runs require separate execution. See the [rehearsal guide](docs/interview/DEMO_SCRIPT.md) for the local reference cases.

### Offline demonstration

On the prepared interview machine, open `data/frontend-review/interview.html` with its accompanying images in place. This walkthrough uses 13 saved captures and requires no running services. Git excludes the walkthrough and images. A fresh clone includes the [five-minute script](docs/interview/DEMO_SCRIPT.md).

## Financial methodology and limitations

The application retains scope, period, currency, unit and source evidence. Validation checks gate dependent calculations. Forecast schedules link earnings, working capital and cash. DCF discounts free cash flow to the firm. Loan evaluation separates borrower affordability from lender return. Portfolio checks retain partial loss coverage when credit evidence is missing.

Results depend on review quality, forecast assumptions and supplied market terms. The reference set covers four Indian IT companies. The lending and portfolio cases are hypothetical. Screening limits are configurable examples. BankRisk makes no claim of regulatory compliance or bank policy approval. [Detailed limitations](docs/interview/LIMITATIONS.md)

## Verification

The verified baseline is **404 passing tests** (372 backend and 32 frontend) with zero failures or skips. PostgreSQL integration tests require a fresh disposable `TEST_DATABASE_URL`. Full reference checks also need the authorized local corpus. The live migration tests can change the test schema.

```powershell
rtk uv run --locked python -m pytest -q
rtk proxy npm --prefix frontend test
rtk proxy npm --prefix frontend run lint
rtk proxy npm --prefix frontend run build
rtk uv run --locked ruff check .
```

## Guide

- [Purpose](PROJECT.md) and [reliability measurements](docs/extraction/RELIABILITY.md)
- [Architecture](ARCHITECTURE.md) and [financial definitions](DATA_DICTIONARY.md)
- [Phase 1](PHASE_1.md), [roadmap](ROADMAP.md) and [development record](PROJECT_MEMORY.md)
- [Contributor instructions](AGENTS.md)

## Inspect and review

Run these from the project root. The inventory scans PDFs in company subfolders under `data/raw`. Original documents, generated exports and reference data are local only. Substitute your own input and resulting hash folder.

```powershell
rtk uv run --locked python -m scripts.inspect_report
rtk uv run --locked python -m scripts.review_summary
rtk uv run --locked python -m scripts.extract_report data/raw/Infosys/FY2025.pdf --company "Infosys Limited"
rtk uv run --locked python -m scripts.benchmark_extraction data/reference/Infosys/FY2025/reference_figures.csv data/processed/Infosys/FY2025/a2b9acdfbe79586f/statements.json
```

Run scripts.review_summary after exports exist. It reads PDF results and source-matched reference CSVs. The optional baseline snapshot is local only. Probable signature and footer content is separated into page_content.csv. Uncertain candidates stay in review_required.csv. All rows remain in observations.csv.

Use an XLSX path for workbooks. Where scope and currency are omitted from a balance sheet, --workbook-context accepts a local JSON file with sheet, scope, currency and evidence. Supply independently verified information only. For sparse image PDF pages add --ocr and set TESSDATA_PREFIX to the Tesseract tessdata directory with eng.traineddata. Specify the legal name if company detection is uncertain.

Open preview.md in the printed output directory. Inspect the original page and table. To flag a row, put its ID on a separate line in flags.txt and rerun extraction. Its raw text remains available in review_required.csv and its amount becomes null. statements.json includes page warnings. See [results](docs/extraction/BENCHMARK_RESULTS.md) and [limitations](docs/extraction/KNOWN_LIMITATIONS.md).
