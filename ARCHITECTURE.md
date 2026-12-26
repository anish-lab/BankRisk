# Architecture

## Current foundation

The Python package runs from the repository root. backend/app/schemas/catalog.py reads config/financial_fields.yaml relative to its own location. PyYAML loads the list and Pydantic checks its structure before creating a read-only index. Duplicate codes would make lookups ambiguous and are rejected.

backend/app/schemas/financial.py defines immutable Company, Statement and Observation records. A statement holds company and document IDs and one active observation per metric code. The nested source identifies a PDF page or Excel cell. Corrections create a separate observation with a reference to the original.

Amounts use Decimal to preserve precision. The iso4217 package validates currency codes. Statement type controls dates and allowed metrics. Review status and accounting validation are independent. Structural checks do not establish financial accuracy, resolve UUIDs, prove fiscal labels or persist history.

## Local extraction

backend/app/extraction.py handles PDF layout, field mapping, period detection and normalization. workbook.py reuses the same record construction. scripts/ contains inventory, single report, batch and independent scoring commands. See [design](docs/extraction/EXTRACTION_DESIGN.md). The local exports are disposable except for analyst-created flags and reference data.

## Planned boundaries

Stage 3A uses backend/app/analysis/preparation.py to adapt the existing extraction JSON to immutable contracts in schemas/analysis.py. It preserves the original source IDs and hashes, tests reference agreements independently and resolves inputs by reporting basis and exact dates. Missing fields and conflicting evidence remain explicit. Each later calculation can request the particular fields it needs using the eligibility function. See [preparation design](docs/analysis/PREPARATION.md).

Stage 3B uses backend/app/analysis/validation.py and schemas/validation.py for independent accounting checks. Rules consume only directly reported eligible observations from compatible reporting contexts and record exact amounts, calculation lineage and presentation evidence. Results are separate from preparation. See [validation methodology](docs/analysis/VALIDATION_RULES.md).

Stage 3C uses backend/app/analysis/ratios.py and schemas/ratios.py for read-only financial ratios across five categories. It consumes Stage 3A prepared fields and Stage 3B validation results with metric-specific gating, explicit proxy labels, sign-convention checks and dynamic `Decimal` precision. See [ratios methodology](docs/analysis/RATIOS.md).

Stage 3D uses backend/app/analysis/working_capital.py and schemas/working_capital.py for read-only working capital and cash flow analysis using exact period lengths, average balances, sign-convention confirmations and contract-balance disclosure notes. See [working capital methodology](docs/analysis/WORKING_CAPITAL.md).

Stage 3E uses backend/app/analysis/trends.py and schemas/trends.py for read-only multi-period trends, YoY changes, exact `Decimal` CAGRs, profit-vs-cash divergence, deterioration indicators and basis/period consistency checks. See [trends methodology](docs/analysis/TRENDS.md).

Stage 3F uses backend/app/analysis/warnings.py, schemas/warnings.py and config/warning_thresholds.yaml for deterministic, explainable risk and data-quality screening signals with persistence tracking, deduplication and strict source lineage. See [warnings methodology](docs/analysis/WARNINGS.md).

Stage 3G uses backend/app/analysis/peers.py and schemas/peers.py for read-only peer comparisons and analytical benchmarking with exact R-7 quantiles, tie-aware mid-rank percentiles, competition ranking, strict basis/standard isolation and full exclusion transparency. See [peer benchmarking methodology](docs/analysis/PEERS.md).

Phase 3H-1 adds the SQLAlchemy 2 + Alembic database foundation under `backend/app/db/` and `alembic/` targeting PostgreSQL 16 (`docker-compose.yml`), using `ExactDecimal` (`NUMERIC` on PG / canonical `TEXT` on SQLite), SHA-256 document deduplication, persistent `processing_jobs`, and append-only `observations`/`audit_events` (ORM listeners + PG triggers). See [database schema reference](docs/dashboard/DATABASE_SCHEMA.md).

Phase 3H-2 adds the FastAPI `/api/v1` foundation under `backend/app/core/`, `backend/app/api/`, `backend/app/schemas/api.py`, and `backend/app/main.py` with Argon2id + HTTP-only JWT cookie auth, RBAC (`admin`/`analyst`/`viewer`), validated PDF/XLSX uploads, persistent job APIs, centralized error envelopes, and redacted JSON logging. See [API reference](docs/dashboard/API.md).

Phase 3H-3 adds `backend/app/services/analysis_inputs.py` and `analysis.py`. Immutable extraction snapshots retain complete source and presentation context. The adapter resolves correction chains and manual flags, then invokes all seven existing engines. An analysis run captures its prepared inputs, observation revisions, presentation definitions, thresholds, and artifact hashes. Result rows persist the original typed engine outputs in one transaction. Authenticated read endpoints provide paginated results and source lineage. Analysis initiation executes synchronously; job registration remains separate.

Phase 3H-4 adds `backend/app/services/jobs.py` and the independent `backend.app.worker` process. PostgreSQL leases and `FOR UPDATE SKIP LOCKED` claims coordinate workers. The extraction stage runs outside database transactions; immutable snapshot persistence and analysis completion use fenced transactions. The job result and successful analysis run commit together. The existing synchronous API remains available.

Phase 6 D1 adds the [portfolio repository](backend/app/db/portfolio_repository.py) and migration `0007_portfolio_risk`. One owned portfolio header points to immutable versions. Assessment, stress, sensitivity and optimization runs pin the exact version and source hashes. A shared result envelope preserves financial values, scenario ordering and candidate identity, with atomic auditing and actor-scoped idempotency. This storage layer has no portfolio endpoints, worker dispatch or frontend. See the [database schema reference](docs/dashboard/DATABASE_SCHEMA.md#migration-0007_portfolio_risk-phase-6-d1).

The Python backend separates extraction, normalization, financial engines and storage. Original reports stay on disk. PostgreSQL stores metadata, observations, versions and review history. The React workspace uses the versioned, authenticated FastAPI foundation for implemented financial workflows.

See [financial definitions](DATA_DICTIONARY.md) and [milestones](PHASE_1.md).
