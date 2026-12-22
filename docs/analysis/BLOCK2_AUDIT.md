# Block 2 · Cross-stage integration audit (Stages 3C–3G)

Comprehensive read-only integration audit across Stages `3A → 3B → 3C → 3D → 3E → 3F → 3G` verifying data contracts, formulas, precision, basis isolation, traceability, deduplication, immutability, and error propagation.

## Automated checks (15/15 PASS)

| # | Check | Result |
|---|---|---|
| 1 | Cross-stage Pydantic schema validation (`3A`–`3G`, 9 snapshots) | **PASS** (`3A=2,612`, `3B=669`, `3C=892`, `3D=548`, `3E=138/533/49`, `3F=330`, `3G25=21`) |
| 2 | Upstream SHA-256 hash chain (`summary.json` vs actual files) | **PASS** |
| 3 | Observation ID traceability (every downstream ID exists in `3A`) | **PASS** (`0` orphan IDs) |
| 4 | Duplicate keys (`3C`, `3D`, `3F`) | **PASS** (`0` duplicates) |
| 5 | `ebitda_proxy` formula consistency (`3C` vs `3D`) | **PASS** (`0` mismatches) |
| 6 | `3C → 3E` ratio value & status consistency | **PASS** (`0` mismatches) |
| 7 | `3C/3D/3E → 3G` peer value consistency | **PASS** (`0` mismatches) |
| 8 | Null / severity invariants (`non_null` unavailable, `CLEAR` with severity) | **PASS** (`0` violations) |
| 9 | Finite `Decimal` check (no `NaN`/`Infinity` across all stages) | **PASS** (`0` non-finite) |
| 10 | Warning evidence `source_id` traceability (`3B/3C/3D`) | **PASS** (`0` orphan IDs) |
| 11 | Proxy labelling consistency (`*_proxy` → `is_proxy=True`) | **PASS** (`0` unlabelled) |
| 12 | Contextual metric protection (`employee_cost_ratio`, `nwc_to_revenue`) | **PASS** (`0` leaks into strengths/weaknesses) |
| 13 | Strict `3G` standard isolation (`IND AS` vs `IFRS` vs `None`) | **PASS** (`0` violations; `0` `IFRS` leaks in opt-in runs) |
| 14 | `3C` vs `3D` metric code overlap | **PASS** (`[]`, zero conflicting definitions) |
| 15 | Snapshot read-only immutability (post-audit SHA-256) | **PASS** (`inputs_unchanged: true`) |

## Genuine integration defect found and fixed

- **Stage `3E → 3F` (`DQ-002`) basis attribution mismatch:** `ConsistencyIssue` previously carried `company` without an explicit `basis`, so `warnings.py` attached `restatement_conflict` (and period/gap issues) to the company's lexicographically first basis — attributing TCS `standalone` conflicts onto `consolidated` and Wipro `IND AS` conflicts onto `IFRS`.
  - **Fix (minimal, no formula/methodology changes):**
    - Added optional `basis: Basis | None = None` to `ConsistencyIssue` in `backend/app/schemas/trends.py`.
    - Populated `basis` on `restatement_conflict`, `non_consecutive_period`, `period_length_mismatch`, and `missing_intermediate_year` in `backend/app/analysis/trends.py`.
    - Updated `backend/app/analysis/warnings.py` to prefer `iss.basis` before falling back to company-level lookup.
    - Added regression test `test_consistency_issue_preserves_exact_basis_in_warnings` in `tests/unit/test_warnings.py`.
  - **Verification:** Regenerated `stage3e` and `stage3f` snapshots; all 3 `restatement_conflict` `DQ-002` signals now match their exact basis (`Tata Consultancy Services Limited` `standalone`/`None`; both `Wipro Limited` signals `consolidated`/`IND AS`).

## Non-blocking observations & unresolved limitations

1. **Duplicate helper functions (maintainability only):** `_index_validations`, `_validation_links`, `_input_state`, and `_presentation_for` are duplicated between `ratios.py` and `working_capital.py`, and `total_liabilities_effective` / `gross_debt_excl_leases` derivation logic is repeated in `trends.py`. All produce identical results today; safe candidate for future DRY cleanup.
2. **Duplicate `restatement_conflict` collapsing (`DQ-002`):** Because `dedup_key` uses `(basis, rule_id, period_end, root_metric)`, multiple distinct restatement conflicts on the same `(basis, period_end)` collapse into one `DQ-002` signal (`7` `3E` conflicts → `3` `3F` signals; `5` duplicates suppressed). Intentional deduplication by period/rule, noted explicitly here.
3. **Upstream data gaps (Stages 2–3A, unchanged):**
   - `Infosys`, `HCLTech`, and `TCS` carry `standard=None` (`accounting_standard_unconfirmed`).
   - `TCS` lacks FY2022/FY2025/FY2026 primary consolidated IS/CF inputs and has `total_assets` (`2026`) and `total_equity` (`2025`/`2026`) in `review_required`.
   - `cost_of_sales`, `current_debt_maturities`, `lease_payments`, `borrowing_*`, and attribution lines (`equity_attributable_owners`, `profit_attributable_owners`, `non_controlling_profit`) remain unavailable across the current corpus.
   - `contract_assets` / `contract_liabilities` remain deferred from the catalog pending reliable extraction mapping.

## Final verification

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`171 passed in 9.92s`** (`170` baseline + `1` new integration regression test).
- **Ruff:** `uv run --locked ruff check` across all Stage `3A–3G` source, script, and test files → **`All checks passed!`**
- **Git status:** Only the 4 modified integration-fix files plus this audit doc and `PROJECT_MEMORY.md` are uncommitted. No published history touched; no pushes or merges; Stage 3H not started.
