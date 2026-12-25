# Phase 4 Block B · Credit risk, collateral recovery & ECL

`backend.app.analysis.credit_risk` implements **simplified illustrative** expected credit loss (ECL), collateral-adjusted recovery, and driver sensitivity using exact 60-digit `Decimal` arithmetic (`ROUND_HALF_EVEN`). **Not fully IFRS 9 compliant**, not a calibrated PD/LGD engine, and not a lending approval.

## Collateral & implied LGD (`compute_collateral_recovery`)

- `haircut_adjusted_value = market_value × (1 − haircut)`
- `net_recovery = max(0, haircut_adjusted_value − recovery_costs) / (1 + d)^t` (when discount rate `d` and delay `t > 0` are supplied).
- Recovery is **capped at eligible EAD** (`recovery_capped_at_ead` flag).
- `implied_lgd = (EAD − capped_recovery) / EAD` (`null` if `EAD == 0`).
- `single_period_expected_loss` enforces **exclusivity**: supply **either** `lgd_manual` **or** `collateral`, never both, eliminating collateral double counting.

## Expected credit loss

- **Single-period:** `EL = PD × LGD × EAD` (`0` when `PD=0` or `EAD=0`; `LGD × EAD` when `PD=1`).
- **Multi-period survival-adjusted (`multi_period_expected_loss`):** prevents double counting default probability across periods:
  - `conditional_hazard` ($h_t$): `S_{t-1} = ∏(1 − h_k)`, `marginal_pd_t = S_{t-1} × h_t`.
  - `marginal` ($m_t$): validates `Σ m_t <= 1`.
  - `cumulative` ($C_t$): validates non-decreasing curve in `[0, 1]`, derives `m_t = C_t − C_{t-1}`.
  - `discounted_el_t = m_t × LGD_t × EAD_t / (1 + r_t)^t`.
- **Scenario-weighted (`scenario_weighted_expected_loss`):** validates probabilities sum to exactly `1.00`.
- **Sensitivity (`credit_risk_sensitivity`):** exact single-driver sweeps across `pd`, `lgd`, and `ead`.

## Worked benchmark

- `conditional_hazard = [0.10, 0.10]`, `EAD = [1000, 1000]`, `LGD = [0.5, 0.5]`, `r = 0`:
  `m_1 = 0.10` (`EL_1 = 50`), `m_2 = 0.90 × 0.10 = 0.09` (`EL_2 = 45`), `cumulative_pd = 0.19`, `total_el = 95.00`.
- Block A illustrative credit scores are **never** converted into PD values. Real-company PD, LGD, collateral, and existing debt schedules remain unavailable unless explicitly supplied with provenance.
