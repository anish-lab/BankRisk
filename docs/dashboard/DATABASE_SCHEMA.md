# Database foundation and schema reference

SQLAlchemy 2 + Alembic persistence foundation targeting **PostgreSQL 16** (via `docker-compose.yml`), designed for zero-loss `Decimal` storage, SHA-256 document deduplication, append-only observation/audit history, and clean handoff to Phase 3H-2 (FastAPI) and Codex.

## Exact Decimal & Cross-Dialect Types (`backend/app/db/base.py`)

- **`ExactDecimal`**: PostgreSQL stores **unconstrained `NUMERIC`** (precision and scale preserved within PostgreSQL's limits). SQLite stores canonical decimal strings in **`TEXT`** (avoiding SQLite `REAL` affinity). Accepts exact Decimal, string or integer input and rejects float, bool and nonfinite amounts.
- **`JSONDoc`**: `JSONB` on PostgreSQL, `JSON` on SQLite.
- **`UUIDType`**: Native `UUID` on PostgreSQL, cross-dialect `Uuid(as_uuid=True)` elsewhere.

## Tables (`0001_initial_schema` through `0003_processing_worker`)

| Table | Purpose & Key Guarantees |
|---|---|
| `users` | Auth accounts (`email` unique, `password_hash`, `role` in `viewer \| analyst \| admin`, `is_active`) |
| `companies` | Unrestricted issuers (`legal_name` unique, optional `isin` unique, `ticker`, `sector`, `reporting_currency`) |
| `documents` | Uploaded reports keyed by unique `sha256` (`CHAR(64)` check), `format` (`pdf \| xlsx`), `storage_path` |
| `processing_jobs` | Persistent queue (`pending \| running \| completed \| failed \| cancelled`), actor/key uniqueness, lease token and expiration, heartbeat, attempt count/limit, retry scheduling, cancellation request and result IDs |
| `statements` | Statement headers scoped by `(document_id, context_key)` unique key (safe with nullable `period_start` / `accounting_standard`) |
| `observations` | **Append-only.** Unique `(statement_id, source_row_id)`, `ExactDecimal` `reported_value`/`normalized_value`, `supersedes_id` self-FK, unique non-null successor, `missing_reason` check |
| `extraction_snapshots` | **Append-only.** Exact export hash and path, full extraction JSON (including quarantined rows), reference transcriptions, primary-period context, local flag IDs and canonical snapshot hash. Unique per document and snapshot hash. |
| `manual_flags` | Append-only flag history per observation |
| `presentation_contexts` | Reviewed `3B`/`3C`/`3D` presentation confirmations with pages, notes and reviewer FK |
| `analysis_runs` | Versioned runs (`3A..3G` or `pipeline`), `parent_run_id`, `input_hashes_json`, `threshold_version` |
| `validation_results` | Stage `3B` checks with `ExactDecimal` `actual`, `expected`, `difference`, `tolerance` |
| `metric_results` | Unified Stage `3C` ratios & `3D` WC/CF metrics with `ExactDecimal` `value`, `numerator`, `denominator`, `is_proxy`, `data_quality` |
| `trend_results` | Stage `3E` rows (`yoy \| cagr \| profit_vs_cash \| series \| consistency`) |
| `warning_signals` | Stage `3F` signals with `ExactDecimal` `observed_value`/`threshold_value`, `dedup_key`, `signal_kind` |
| `peer_comparisons` | Stage `3G` peer stats with `ExactDecimal` `median`, `q1`, `q3`, `target_percentile`, `comparison_quality` |
| `audit_events` | **Append-only.** Immutable trail for uploads, corrections, flags, and runs |

### Append-Only Enforcement

- **ORM layer (all dialects)** uses SQLAlchemy `before_update` and `before_delete` listeners on observations, audit events, extraction snapshots and manual flags.
- **Database layer (PostgreSQL)** uses migrations `0001_initial_schema` and `0002_extraction_snapshots` to install `bankrisk_forbid_mutation()` triggers blocking raw SQL `UPDATE`/`DELETE` on those four tables. The SQLite application engine enables foreign keys.
- Correction insertion locks the predecessor, requires an exact normalized amount and reuses an identical retry. The unique successor index rejects divergent correction chains. If incompatible pre-existing correction branches exist, migration fails for investigation and preserves them.

### Extraction replay and integration

The original normalized structured observation table did not retain the evidence required to reproduce Stage 3A. Migration `0002` adds immutable extraction snapshots while preserving existing observations. The local corpus importer verifies each underlying report and export hash, retains the original JSON, and loads the same reviewed primary periods and independent reference inputs used by Stage 3A. It also imports reviewed Stage 3B/C/D presentation contexts. Unmapped or invalid rows remain in the snapshot for the preparation engine's quarantine. The source path is retained for internal evidence and must be redacted at external API boundaries.

An already registered document can be backfilled. An identical snapshot retry does not add another row. Conflicting financial values under the same immutable observation identity abort the transaction instead of modifying history. Changing flags or provenance produces a new snapshot and retains the older version. The importer checks input hashes before committing. The new run/actor and metric/run indexes match analysis-run history and result queries.

An independently verified SQLite import of the 21 current export files created 21 snapshots, 6 presentation contexts, 164 statements, 2,238 structured observations and 5 companies. The identical repeat created no rows. Original input hashes were unchanged. The updated database tests include backfill, immutable overwrite rejection, exact-value bind checks, foreign keys, correction retry/branch protection and snapshot append-only enforcement.

## Developer Commands

```powershell
# Fresh Windows installation only. Skip initialization for an existing volume.
.\scripts\init_local.ps1
docker compose up -d --wait postgres

# Use a separate disposable PostgreSQL database for TEST_DATABASE_URL.
#    The live tests perform destructive migration round trips. Never point
#    TEST_DATABASE_URL at your development database.

# Back up the default Docker database before migration (substitute configured user/database if different).
New-Item -ItemType Directory -Force data/backups
rtk proxy docker compose exec -T postgres pg_dump -U bankrisk -d bankrisk -Fc -f /tmp/bankrisk-before-h4.dump
rtk proxy docker compose cp postgres:/tmp/bankrisk-before-h4.dump data/backups/bankrisk-before-h4.dump

# 3. Apply Alembic migrations
rtk uv run --locked alembic upgrade head

# 4. Import local extraction corpus (idempotent, read-only on source files)
rtk uv run --locked python -m scripts.import_local_corpus --root data/processed

# Start API and independent worker in separate terminals.
rtk uv run --locked uvicorn backend.app.main:create_app --factory --port 8000
rtk uv run --locked python -m backend.app.worker

# 5. Run full test suite (with live PG16 via TEST_DATABASE_URL)
rtk uv run --locked python -m pytest -q
rtk uv run --locked ruff check backend/app/db alembic scripts/import_local_corpus.py tests/unit/test_database.py
```

Migration `0003` is additive. Back up the ignored `data/` source and export directories alongside the database. The worker claims ready rows using `SKIP LOCKED`, renews a 120-second lease every 40 seconds, and polls idle queues every two seconds. Expired leases are recovered; transient database failures retry with bounded exponential delay (three total attempts by default). A fencing token prevents old attempts from committing after reclaim. A graceful stop finishes the current job and stops taking new work. Extraction is outside database transactions; a completed import is a durable checkpoint even if later analysis is cancelled. A cancellation or lease loss before final analysis commit rolls back that run and its results. Interrupted extraction exports may remain locally for diagnosis. OCR/parser operations are cooperative only at stage boundaries.

## Historical Phase 3H-1 PostgreSQL 16 verification

- **Environment:** Docker Desktop `29.1.2`, `postgres:16-alpine` (**PostgreSQL 16.16**), mapped to host port **`5433`** (avoiding collision with host Windows service `postgresql-x64-18` on `5432`).
- **Alembic migrations:** `alembic upgrade head` → `0001_initial_schema (head)`, plus full `upgrade → downgrade → upgrade` round-trip verified live on PostgreSQL 16.16.
- **Full test suite (with live `TEST_DATABASE_URL`):** **`178 passed in 20.56s`** (`0` skipped, `0` failed, `0` warnings) — including `test_live_postgresql_migrations_and_triggers` verifying:
  - Ultra-high-precision `Decimal` round-trip (`123456789012345678901234567890.000000000001`, `0.1641204981899999999999999999`) with zero float drift.
  - SHA-256 document deduplication (application helper + DB unique constraint).
  - `record_correction()` appending `manually_corrected` rows with `supersedes_id` + `AuditEvent` while preserving originals.
  - Transaction rollback leaving zero partial records.
- **Append-only trigger checks directly via `psql` against imported data:**
  - `UPDATE observations` → `ERROR: Table observations is append-only; insert a new row instead of UPDATE`.
  - `DELETE FROM audit_events` → `ERROR: Table audit_events is append-only; insert a new row instead of DELETE`.
- **Two-pass idempotent corpus import directly into PostgreSQL 16.16 (`data/processed/`, 21 exports):**
  - Run 1: `5` companies, `21` documents, `164` statements, `2,238` observations, `21` audit events (`6,144` unmapped & `128` incomplete context skipped), **`inputs_unchanged: true`**.
  - Run 2: `21` documents skipped, **`0` new rows created**, **`inputs_unchanged: true`**.
- **Ruff:** `uv run --locked ruff check` passed on all Phase 3H-1 Python files (`All checks passed!`).
- **Git hygiene:** Zero `.env`, database volumes, `.sqlite`, `.db`, or `data/` files tracked in Git.

## Next Phase (Handoff to Phase 3H-2)

Phase 3H-2 (FastAPI core, Pydantic API schemas, Argon2 + JWT auth/RBAC, centralized error handling, `pydantic-settings`, API versioning) awaits review and explicit approval.

## Migration `0004_forecast_valuation` (Block D2)

Adds five normalized tables preserving immutable, reproducible forecast and valuation lineage without modifying existing Stage 3 tables:

| Table | Purpose | Immutability |
|---|---|---|
| `forecast_configurations` | Logical company/basis/horizon header with `current_version` pointer | Version incremented atomically only when appending a new config version |
| `forecast_config_versions` | Snapshot of `HistoricalInputs`, opening overrides, annual assumptions, scenario definitions, `monetary_quantum`, `minimum_cash`, `config_sha256`, `supersedes_id` | Append-only (ORM listener + PG trigger `trg_forecast_config_versions_append_only`) |
| `forecast_runs` | Execution record linked to `config_version_id`, `engine_version`, `input_sha256`, `idempotency_key` | Append-only (ORM listener + PG trigger `trg_forecast_runs_append_only`) |
| `forecast_scenario_results` | Per-scenario indexed funding metrics (`peak_funding_requirement`, `first_shortfall_date`, `shortfall_timing`, `borrowing_treatment`) + canonical JSON payloads for statements, schedules, checks, readiness, funding, comparison and optional sensitivity | Append-only (ORM listener + PG trigger `trg_forecast_scenario_results_append_only`) |
| `valuation_runs` | Immutable DCF/comparable/sensitivity/readiness run linked to `forecast_run_id`/`scenario_result_id` with indexed `ExactDecimal` headline outputs (`wacc`, `enterprise_value`, `equity_value`, `implied_value_per_share`), `valuation_nature`, `methodology_version`, `input_sha256`, `idempotency_key` | Append-only (ORM listener + PG trigger `trg_valuation_runs_append_only`) |

Repository operations live in `backend/app/db/forecast_repository.py` (`create_forecast_config`, `append_forecast_config_version`, `get_forecast_config`, `persist_forecast_run`, `get_forecast_run`, `list_forecast_runs`, `persist_valuation_run`, `list_valuation_runs`). All mutations append `AuditEvent` entries and deduplicate retries via `input_sha256` and actor-scoped `idempotency_key`. Exact `Decimal` values persist via `ExactDecimal()` (`NUMERIC` on PostgreSQL) and canonical Pydantic decimal strings in JSON payloads; `NULL`/`unavailable` outputs are never converted to zero.

## Migration `0005_credit_assessment` (Phase 4 Block D1)

Adds three tables persisting versioned corporate-banking credit configurations and immutable assessment, loan, ECL, pricing and recommendation runs without altering Phase 1–3 tables:

| Table | Purpose | Immutability |
|---|---|---|
| `credit_configurations` | Logical company/basis/period header with `current_version` pointer | Version incremented atomically only when appending a new config version (`SELECT ... FOR UPDATE`) |
| `credit_config_versions` | Snapshot of `thresholds`, `existing_debt_schedule`, `proposed_loan`, `covenants`, `risk_and_collateral`, `economics`, `scenarios`, optional `analysis_run_id`/`forecast_run_id`, `config_sha256`, `supersedes_id` | Append-only (ORM listener + PG trigger `trg_credit_config_versions_append_only`) |
| `credit_assessment_runs` | Immutable execution record linking `config_version_id`, `engine_version`, `input_sha256`, actor-scoped `idempotency_key`, indexed `ExactDecimal` summary metrics (`aggregate_score`, `max_affordable_borrowing`, `total_expected_credit_loss`, `raroc`, `break_even_rate`, `target_raroc_rate`), full JSON payloads (`credit_assessment`, `loan_schedule`, `affordability`, `credit_risk`, `pricing`, `sensitivity`, `recommendation`), and `disclosures_json` | Append-only (ORM listener + PG trigger `trg_credit_assessment_runs_append_only`) |

Repository operations live in `backend/app/db/credit_repository.py` (`create_credit_config`, `append_credit_config_version`, `get_credit_config`, `persist_credit_assessment_run`, `get_credit_assessment_run`, `list_credit_assessment_runs`). Every mutation appends an `AuditEvent`; duplicate submissions deduplicate safely inside savepoints via `input_sha256` and actor-scoped `idempotency_key` (raising `ValueError` on conflicting key reuse). Exact `Decimal` precision and `NULL`/unavailable outputs are preserved identically across PostgreSQL `NUMERIC`, SQLite `TEXT`, and JSON payloads.

## Migration `0006_financial_advisory` (Phase 5 D1)

Four additive tables serve deal structuring, counterfactual credit and corporate financing through one repository. Existing financial tables are untouched.

| Table | Relationship and storage |
|---|---|
| `advisory_configurations` | Company FK, type discriminator, name, fixed reporting basis, currency, unit and opening date. `current_version` advances under a row lock. |
| `advisory_config_versions` | Header FK, version number, unique predecessor/successor lineage, validated engine input, editor and change reason. Optional FKs reference analysis, forecast and credit runs. The configuration hash binds the type, basis, exact input and source references. |
| `advisory_runs` | Version FK, engine version, original actor and execution timestamp. Stores input and result hashes, exact search size and maximum feasible net proceeds, candidate counts, truncation and complete result content. |
| `advisory_run_keys` | Actor/key primary key and immutable run FK. A successful new key also binds when its inputs reuse an existing execution, so later reuse of that key with other inputs is rejected. |

Versions, runs and keys use ORM append-only listeners plus PostgreSQL UPDATE, DELETE and TRUNCATE guards. The repository keeps writes and audit events in the caller's transaction. Savepoints resolve unique-key races or roll back a partial write. Distinct executions are unique by version and input hash. An unchanged input with a differing submitted result is rejected. Run-history lookups join through the version and header for company, type and config filters. The version/timestamp index serves scoped history. Feasibility filtering checks whether the run contains candidates of the requested status. History loads summary metadata without fetching result JSON. Individual candidates and alternatives are retrieved by their stored positions. Counterfactual original, contractual and operational groups are addressed separately.

Source validation checks company, reporting scope, accounting standard, currency and period. Credit links require an explicit matching unit. Linked Stage 3 analysis and forecast runs use normalized currency units. For a linked forecast, the configuration pins the forecast version and execution hashes plus ordered scenario row IDs and a scenario hash. It verifies any supplied scenario copies against those rows and stores only the references. Inline forecasts with declared scale are supported for cases without persisted forecasts. Analysis and credit links provide provenance and do not replace explicit advisory assumptions.

All financial results round-trip as canonical Decimal strings in JSONB, retaining array order, negative amounts, zero and JSON null. Maximum feasible net proceeds and search size use unconstrained PostgreSQL `NUMERIC`. The repository reconstructs the top-level input from its immutable version and verifies the full canonical result hash. Rejected candidates and derived operational projections are preserved. No separate candidate tables or copies of source documents are needed. Writes reject inputs over 8 MiB or complete results over 64 MiB and respect the existing 1,000-evaluation limit. Oversized outputs are rejected in full.

Repository operations live in `backend/app/db/advisory_repository.py`. Use `create_advisory_config`, `append_advisory_version`, configuration and version lookups, `persist_advisory_run`, `list_advisory_runs`, `load_advisory_result`, `get_advisory_candidate` and `get_advisory_alternative`. This migration supplies storage only.

## Migration `0007_portfolio_risk` (Phase 6 D1)

Four additive tables share one schema across portfolio assessment, stress, sensitivity and allocation optimization. Facility, scenario and candidate rows stay in typed, ordered result envelopes. This keeps the pinned snapshot and every outcome in one atomic write.

| Table | Relationship and storage |
|---|---|
| `portfolio_configurations` | Owned logical portfolio, owner-scoped name and latest version pointer. Writers lock the header before appending a version. |
| `portfolio_config_versions` | Version number, reporting date/currency/scale, predecessor, exact facility and policy inputs, checked borrower/source registry, editor, change reason and configuration hash. |
| `portfolio_runs` | Pinned version, execution kind, engine version, input and result hashes, original actor, input envelope, typed result and indexed portfolio chronology. Exact Decimal summary EAD and EL are optional. Optimization history can filter feasible and truncated runs. |
| `portfolio_run_keys` | Actor and idempotency key paired to an immutable execution. A new key keeps its binding when an earlier financial result is reused. |

Composite foreign keys constrain a predecessor and a run to the same portfolio. ORM listeners plus PostgreSQL UPDATE, DELETE and TRUNCATE triggers protect immutable versions, executions and idempotency keys. The repository checks ownership for writes, atomically records audit events, and keeps commit and rollback with the caller. Run deduplication binds the version, engine, exact execution arguments and source pins. Savepoints handle races and roll back results, key bindings and audit events together.

Facility source references are repository-validated assessment or advisory run UUIDs. They must match the borrower’s registered company and reporting basis, and the source currency, unit and period must be compatible. Upstream version IDs and hashes are pinned in JSON because a portfolio has many facility references and upstream records are immutable. Linked borrower forecasts are checked against an immutable forecast configuration or against exact completed affordability scenario rows. Links preserve provenance without replacing portfolio assumptions. Proposed facilities retain their hypothetical classification in stored optimization envelopes.

Financial payloads store exact Decimal strings, including negative amounts and explicit zero, with JSON null for unavailable results. Headline EAD and complete EL use unconstrained `NUMERIC` on PostgreSQL. A headline is left null when a comparable reporting view is unavailable. The execution envelope omits a repeated base portfolio and reconstructs it from the pinned version. Reads check canonical hashes. The input and result caps are 8 MiB and 64 MiB respectively. Oversized payloads are rejected in full. No partial or truncated storage is used to satisfy a payload cap.

The [portfolio repository](../../backend/app/db/portfolio_repository.py) provides portfolio and version history, completed execution, typed reload, scenario and facility lookup, candidate pagination and feasibility filtering, selected allocations and redacted evidence. Candidate filters preserve original ordinals. Redacted evidence removes known path and credential fields while preserving IDs and hashes. Raw typed outputs and snapshots are internal. This revision supplies persistence only; downstream clients must apply their authorization and public projection before exposing portfolio data.

## Local credential rotation

The Windows initializer creates an owner-only `.env` with a random 256-bit password, matching SQLAlchemy URL and independent signing secret. It refuses to replace existing configuration. Shell settings override the file. Keep them consistent. The previous development fallback is visible in historical commits and must never be reused. Docker administrators can inspect container environment variables. Restrict Docker access and avoid sharing rendered Compose configuration.

1. Identify the database, role and named volume. Stop dependent API and worker processes after jobs finish. Back up to a private, user-restricted directory under ignored `data/backups/`. Verify the archive by restoring into a separate empty database and comparing table counts and contents. Preserve the original volume.
2. Prepare a new unique password with a cryptographically secure password manager. Update `POSTGRES_PASSWORD` and the password component of `DATABASE_URL` in the protected file. Use URL-safe values or percent-encode the URL component. Keep existing unrelated settings. Never paste secrets into command arguments or logs.
3. Run `docker compose up -d --wait postgres` and verify `docker port bankrisk-postgres 5432` reports only `127.0.0.1:5433`. Confirm the original volume is mounted. Changing Compose settings alone does not rotate a role in an initialized cluster.
4. Open `docker exec -it bankrisk-postgres psql -U bankrisk -d bankrisk` via the local maintenance socket and use `\password bankrisk` at the psql prompt. Enter the new password twice. Exit with `\q`. Use a fresh TCP connection with `psql -h 127.0.0.1 -p 5433 -U bankrisk -d bankrisk -W` to verify the new password works and the old one fails.
5. Compare preserved records and report hashes. Restart using `scripts/start_local.ps1`, check health and verify worker connectivity. If authentication fails, keep clients stopped, check shell overrides and reset the role through the maintenance socket to match the protected new value. If data differs, suspend writes and investigate the separate verified restore before any recovery action. Never remove the original volume.
