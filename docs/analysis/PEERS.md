# Stage 3G · Peer comparison and analytical benchmarking

Stage 3G consumes immutable Stage 3C (`ratios.json`), Stage 3D (`working_capital.json`), and Stage 3E (`trends.json`) snapshots read-only to compute deterministic, explainable company-to-company benchmarks across 21 metrics spanning six domains: **liquidity**, **profitability**, **leverage**, **working capital**, **cash flow**, and **five-year performance**.

## Exact statistical methodology

All arithmetic uses 50-digit `Decimal` precision (zero floats):

- **Quantiles (R-7 / Excel `PERCENTILE.INC` linear interpolation):** For sorted ascending eligible peer values $x_0 \le \dots \le x_{n-1}$ and $p \in [0, 1]$, compute $h = p \cdot (n - 1)$, $lo = \lfloor h \rfloor$, $hi = \lceil h \rceil$, and:
  $$Q(p) = x_{lo} + (h - lo) \cdot (x_{hi} - x_{lo})$$
  `Q1 = Q(0.25)`, `median = Q(0.50)`, `Q3 = Q(0.75)`, `IQR = Q3 - Q1`.
- **Small peer-group rule:** `Q1`, `Q3`, `IQR`, `target_percentile`, and `relative_strength` / `relative_weakness` labels require **`n >= 3`** eligible peers. For `n = 2`, only `min`, `median`, `max`, `delta_vs_median`, and `target_rank` are emitted (`insufficient_peer_count_for_quartiles`). For `n = 1`, `single_peer_only` is recorded.
- **Target percentile (tie-aware mid-rank empirical formula, range `(0, 100)`):**
  $$\text{percentile} = \frac{\text{count}(v < \text{target}) + 0.5 \cdot \text{count}(v = \text{target})}{n} \times 100$$
- **Target rank (standard competition ranking, ties share rank):** `1 = most favorable` for `higher_is_better` (`1 + count(v > target)`) and `lower_is_better` (`1 + count(v < target)`). Contextual metrics (`employee_cost_ratio`, `nwc_to_revenue`) rank ascending for description only and are **never** labelled strengths or weaknesses.
- **Relative positioning (never modifies Stage 3F risk severities):**
  - `higher_is_better` (`n >= 3`): `target >= Q3` or rank `1` → `relative_strength`; `target <= Q1` → `relative_weakness`; else `near_peer_median`.
  - `lower_is_better` (`n >= 3`): `target <= Q1` or rank `1` → `relative_strength`; `target >= Q3` → `relative_weakness`; else `near_peer_median`.
  - `contextual`: always `contextual`.

## Strict comparability & exclusion rules

- **Scope isolation:** `consolidated` and `standalone` are never mixed (`scope_mismatch`).
- **Currency isolation:** Never silently FX-converts currencies (`currency_mismatch`).
- **Accounting standard isolation:** Default mode strictly rejects differing standards (`standard_mismatch`). Explicit opt-in `--allow-unconfirmed-standard` allows pooling `standard=None` companies with the reference standard **while still strictly blocking explicit `IFRS` vs `IND AS`**, and marks every resulting comparison `comparison_quality="provisional"` with `unconfirmed_standard_included=True`.
- **Period compatibility:** Default `max_period_gap_days=0` requires exact period-end match. Non-zero gap tolerance discloses `period_gap_days` on every matched observation.
- **Validated vs provisional:** `comparison_quality="validated"` **only** when every included peer observation is `validated` AND `reference_standard` is confirmed (not `None`).
- **Full exclusion transparency:** Every excluded peer is recorded in `excluded_peers` with exact reason (`missing_metric`, `review_required`, `insufficient_data`, `not_applicable`, `scope_mismatch`, `currency_mismatch`, `standard_mismatch`, `period_mismatch`).

## Running Stage 3G

```powershell
# Strict default (IND AS only — excludes standard=None and IFRS):
rtk uv run --locked python -m scripts.compare_peers --companies "Infosys Limited" "Tata Consultancy Services Limited" "HCL Technologies Limited" "Wipro Limited" --scope consolidated --currency INR --standard "IND AS" --period-end 2025-03-31 --target "Infosys Limited" --output data/analysis/stage3g/strict

# Explicit opt-in including unconfirmed-standard companies (tagged provisional):
rtk uv run --locked python -m scripts.compare_peers --companies "Infosys Limited" "Tata Consultancy Services Limited" "HCL Technologies Limited" "Wipro Limited" --scope consolidated --currency INR --standard "IND AS" --period-end 2025-03-31 --target "Infosys Limited" --allow-unconfirmed-standard --output data/analysis/stage3g/fy2025_peers
rtk uv run --locked python -m scripts.compare_peers --companies "Infosys Limited" "Tata Consultancy Services Limited" "HCL Technologies Limited" "Wipro Limited" --scope consolidated --currency INR --standard "IND AS" --period-end 2026-03-31 --target "Infosys Limited" --allow-unconfirmed-standard --output data/analysis/stage3g/fy2026_peers
rtk uv run --locked python -m scripts.benchmark_peers --peers data/analysis/stage3g/fy2025_peers/peers.json --expected data/analysis/stage3g/fy2025_expected_peers.csv --output data/analysis/stage3g/fy2025_peers/benchmark.json
```

Outputs (`peers.json`, `peers.csv`, `summary.json`, `benchmark.json`) remain local under ignored `data/analysis/stage3g/`.

## Measured results (4-company consolidated INR sample)

- **Strict default (`IND AS` only, FY2025):** `16` metrics with `1` peer (Wipro `IND AS` only), `5` with `0` peers. Infosys, TCS, HCLTech (`standard=None`) and Wipro (`IFRS`) transparently excluded (`standard_mismatch`). `inputs_unchanged: true`.
- **Explicit opt-in FY2025 (`--allow-unconfirmed-standard`, all `provisional`):** `7` metrics with `3+` peers, `9` with `2`, `2` with `1`, `3` with `0`. `inputs_unchanged: true`.
  - `current_ratio` (`n=4`, med `2.29x`): Wipro `2.72x`, TCS `2.32x`, Infosys `2.27x` (rank `3/4`, `near_peer_median`), HCLTech `2.22x`.
  - `strict_cash_ratio` (`n=3`, med `0.43x`, TCS `review_required`): Infosys `0.57x` (rank `1/3`, `relative_strength`), Wipro `0.43x`, HCLTech `0.29x`.
  - `employee_cost_ratio` (`n=3`, med `57.03%`, TCS `period_mismatch`): Infosys `52.73%`, HCLTech `57.03%`, Wipro `59.88%` (`contextual`).
  - `total_liabilities_to_equity` (`n=3`, med `0.55x`, TCS `review_required`): HCLTech `0.51x`, Infosys `0.55x` (rank `2/3`, `near_peer_median`), Wipro `0.55x`.
  - `equity_ratio` (`n=3`, med `64.61%`, TCS `review_required`): HCLTech `66.01%`, Infosys `64.61%` (rank `2/3`, `near_peer_median`), Wipro `64.42%`.
  - `nwc_to_revenue` (`n=3`, med `32.18%`, TCS `period_mismatch`): HCLTech `30.19%`, Infosys `32.18%`, Wipro `49.94%` (`contextual`).
- **Explicit opt-in FY2026 5-year CAGRs (`2021-03-31 → 2026-03-31`, `provisional`):**
  - `revenue_operations_cagr_5y` (`n=3`, med `11.54%`, TCS `missing_metric`): Infosys `12.20%` (rank `1/3`, `relative_strength`), HCLTech `11.54%`, Wipro `8.38%`.
  - `profit_after_tax_cagr_5y` (`n=2`, med `6.38%`, TCS & HCLTech `missing_metric`): Infosys `8.70%`, Wipro `4.07%` (`insufficient_peers`).
  - `total_assets_cagr_5y` (`n=3`, med `7.55%`, TCS `missing_metric`): Wipro `11.32%`, Infosys `7.55%` (rank `2/3`, `near_peer_median`), HCLTech `6.17%`.
- **Independent statistical benchmark (FY2025 `n>=3` target metrics):** **`6/6 match`** across `eligible_count`, `median`, `q1`, `q3`, `target_rank`, and `target_percentile`.

## Quality checks

- **Tests:** `rtk uv run --locked python -m pytest -q` → **`170 passed in 8.68s`** (`165` baseline + `5` new Stage 3G tests in `tests/unit/test_peers.py`).
- **Ruff:** `uv run --locked ruff check` passed on all five new Stage 3G Python files (`All checks passed!`).

Block 2 (Stages 3C–3G) implementation is complete. Stage 3H and any Git publication await explicit approval.
