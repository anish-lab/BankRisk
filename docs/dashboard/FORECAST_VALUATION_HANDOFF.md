# Frontend Handoff · Forecasting & Valuation API (Block D3)

All endpoints live under `/api/v1`, use existing HTTP-only JWT cookie auth + `X-CSRF-Token` double-submit CSRF on mutating calls, and return exact decimal strings (`ExactDecimalStr`) alongside canonical JSON payloads with no local filesystem paths.

## Endpoints

| Method | Path | Role | Purpose |
|---|---|---|---|
| `POST` | `/forecasts/configs` | analyst, admin | Create configuration + immutable v1 |
| `GET` | `/forecasts/configs` | viewer+ | Paginated list (filter `company_id`) |
| `GET` | `/forecasts/configs/{config_id}` | viewer+ | Configuration metadata |
| `GET` | `/forecasts/configs/{config_id}/versions` | viewer+ | Full immutable version history |
| `POST` | `/forecasts/configs/{config_id}/versions` | analyst, admin | Append revised version (`change_reason` required) |
| `GET` | `/forecasts/configs/{config_id}/readiness` | viewer+ | Missing opening/assumption blockers & disclosures |
| `POST` | `/forecasts/configs/{config_id}/runs` | analyst, admin | Submit persistent `forecast_run` worker job (`202`) |
| `GET` | `/forecasts/runs` | viewer+ | Paginated run history (filter `config_id`) |
| `GET` | `/forecasts/runs/{run_id}` | viewer+ | Run summary, scenarios & disclosures |
| `GET` | `/forecasts/runs/{run_id}/scenarios` | viewer+ | Side-by-side scenario comparisons & funding summary |
| `GET` | `/forecasts/runs/{run_id}/statements` | viewer+ | Projected IS/BS/CF & 4 schedules (`?scenario=`) |
| `GET` | `/forecasts/runs/{run_id}/funding` | viewer+ | Annual gaps, high-water funding, `cfads_proxy` (`?scenario=`) |
| `GET` | `/forecasts/runs/{run_id}/sensitivity` | viewer+ | Attached Block B sensitivity matrices (`?scenario=`) |
| `GET` | `/forecasts/runs/{run_id}/reconciliation` | viewer+ | Checks, readiness & sanitized source evidence (`?scenario=`) |
| `GET` | `/forecasts/runs/{run_id}/valuation-readiness` | viewer+ | Blocked/provisional/supported methodology matrix |
| `POST` | `/valuations/runs` | analyst, admin | Submit persistent `valuation_run` worker job (`202`) |
| `GET` | `/valuations/runs` | viewer+ | Paginated history (`company_id`, `forecast_run_id`) |
| `GET` | `/valuations/runs/{run_id}` | viewer+ | Full DCF, comparables, bridge, readiness & disclosures |
| `GET` | `/valuations/runs/{run_id}/sensitivity` | viewer+ | WACC × terminal-growth matrix |

## Typical workflow

1. Create or select a forecast configuration (`POST /forecasts/configs`), optionally referencing a completed `analysis_run_id`.
2. Inspect `GET /forecasts/configs/{id}/readiness` to surface missing inputs before execution.
3. Submit `POST /forecasts/configs/{id}/runs` with an `idempotency_key`; poll `GET /jobs/{job_id}` until `status === "completed"`, then read `result_json.forecast_run_id`.
4. Read scenarios, statements, funding, sensitivity, reconciliation and `valuation-readiness`.
5. Submit `POST /valuations/runs` with `forecast_run_id` and `valuation_nature` (`"illustrative_scenario_based"` or `"market_calibrated"` requiring sourced `target_comparable`); poll `GET /jobs/{job_id}` for `result_json.valuation_run_id`.
6. Cancel pending/running jobs via existing `POST /jobs/{job_id}/cancel`; retry failed jobs via `POST /jobs/{job_id}/retry`.

## Errors & display conventions

- Standard error envelope (`400` invalid/incompatible basis or inputs, `401` unauthenticated, `403` RBAC/CSRF, `404` missing entity, `409` duplicate name or conflicting `idempotency_key`).
- Never coerce `null` financial values to `0` — display `"Unavailable"` or `"—"`.
- Render `source` badges (`observed`, `historical_suggestion`, `manual`) and `status` badges (`validated`, `provisional`, `user_supplied`) on every assumption and figure.
- Always surface returned `disclosures` (proxy `cfads_proxy`, unremunerated high-water funding without financing costs, provisional Ind AS 116 lease simplification, non-market-calibrated illustrative DCF, and `terminal_value_dominates_ev` flags).

## Known limitations

- No live market-data feed, lending decision engine, or external AI integrations.
- Comparable valuation requires explicitly supplied sourced market snapshots with matching valuation dates.
- Worker execution requires PostgreSQL in production (`python -m backend.app.worker`).
- Verified end-to-end (Block D5): **`232` backend tests passed, `10` frontend tests passed, `0` skipped**, `alembic check`, Ruff, `uv lock --check`, live Wipro reference-case interactive workflow & viewer read-only checks.
- Top-bar `"No completed runs"` appears whenever no historical `AnalysisRun` exists (expected in standalone forecast-only seeds); modeling runs live under the Modeling tab selector.
- Provisional Ind AS 116 lease accounting, `cfads_proxy` tax-shield/non-lending caveats, and illustrative (non-market-calibrated) valuation disclosures apply. Equity, per-share and real-company comparable valuations remain unavailable without sourced bridge/market snapshots. Custom-scenario creation beyond base/optimistic/pessimistic was verified in API/unit tests, not browser UI.
- **Deferred UI polish:** duplicate top-bar dropdown caret, compact modeling headers, percentage-friendly assumption inputs, structured comparable market-data form entry, and improved valuation result visibility.
