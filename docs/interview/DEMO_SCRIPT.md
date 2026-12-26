# Five minutes from report to portfolio

## Before the interview

Use the [local startup commands](../../README.md#local-setup-on-windows). Sign in with the owner analyst account. Check API health and worker status. Open the reviewed FY2025 run and verify company, fiscal year, consolidation and accounting standard. Keep the source report private. Use approved screenshots for any evidence you cannot share live.

This is a sequence of separate reference cases. Importing the four-company corpus does not populate private lending or portfolio runs. Open saved runs in advance where available. The local offline walkthrough in `data/frontend-review/interview.html` sequences prior browser captures if a run is absent. It is excluded from Git. Review visible information before screen sharing.

## Timed walkthrough

| Time | Show | Say |
|---|---|---|
| 0:00–0:40 | Documents → Infosys FY2025 → Statements → evidence | “Can we rely on the starting number? I preserve the original label, page, year, currency and scale. A fresh upload still needs review.” Show one observation and its source. |
| 0:40–1:15 | Reviewed Trends → Peers | “I compare earnings with operating cash. Before using a median, I check the eligible count and the reporting basis.” Show a missing period or exclusion. If peers are unavailable, explain the exclusion and open the saved peer example. |
| 1:15–2:05 | Modeling → Wipro consolidated Ind AS FY2025 → projected statements and DCF | “The history comes from filings. Growth, margins and discount rates are assumptions.” Show closing cash and reconciliation. The illustrative EV is about ₹1,66,606 crore. Terminal value contributes 81.9%, so challenge the long-run assumptions. Equity and per-share figures remain unavailable. |
| 2:05–2:50 | Corporate banking → hypothetical Wipro credit case | “Here I test repayment and pricing separately. A calculated break-even rate still leaves an evidence gap.” Show insufficient information and unavailable maximum borrowing. |
| 2:50–3:45 | Advisory → synthetic deal → financing | “This separate 120-unit example shows the effect of extending 12 months to 24. Compare the feasible 10% and 15% structures. A higher coupon raises borrower cost. The 60 debt and 60 equity alternative trades lower debt service for dilution.” |
| 3:45–4:40 | Portfolio → synthetic stress → optimization | “The stress raises expected loss from 4 to 18. Debt service coverage falls from 2.00× to 0.77×.” Switch to the separate allocation case. The adverse limit shifts 500/500 to 400/600, reducing profit from 20 to 19. Point to a breached constraint. |
| 4:40–5:00 | Four-company hypothetical assessment | “₹1,000 crore of EAD is concentrated in one sector. Known loss is ₹5.60 crore at 90% coverage. I would request the missing credit evidence before making a recommendation.” |

## Reproduce the checks before presenting

Use authorized local files. Create four empty, disposable PostgreSQL databases. Set `TEST_DATABASE_URL` to each indicated connection in turn. Keep the application connection separate. Never show credentials on screen.

1. **Real upload.** Use a database named `bankrisk_3i_live_<unique>`. Run `rtk uv run --locked python -m scripts.verify_job_lifecycle data/raw/Infosys/FY2025.pdf`. The rehearsal matched 274 observations. All 140 prepared fields were unavailable without reviewed context. Open the reviewed run for the financial discussion.
2. **History and peers.** Use a fresh database with `test` in its name. Run `rtk uv run --locked python -m scripts.verify_analysis_corpus --worker` with the reviewed exports and analysis artifacts. This checks the four-company corpus with a peer period ending 31 March 2025. The verifier creates a temporary account. Use the normal application account for the presentation.
3. **Forecast.** Run `rtk uv run --locked python -m scripts.run_reference_case --config data/analysis/d1/wipro_indas_fy2025_reference.json --output data/frontend-review/interview-wipro.json`. Inspect the illustrative DCF status and terminal share.
4. **Credit, advisory and portfolio.** Use the third disposable database for `TEST_DATABASE_URL`. Set `BANKRISK_PORTFOLIO_TEST_DATABASE_URL` to the fourth empty database so unrelated jobs cannot affect portfolio privacy assertions. These verify financial results independently of the saved screenshots. They do not install a demonstration account.

```powershell
rtk uv run --locked python -m pytest -q tests/unit/test_credit_api.py::test_wipro_reference_credit_api_parity tests/unit/test_advisory_api.py::test_all_three_engines_live_postgresql_worker_api_parity tests/unit/test_portfolio_api.py
```

[Advisory cases](../dashboard/FINANCIAL_ADVISORY_HANDOFF.md) · [Portfolio cases](../dashboard/PORTFOLIO_RISK_HANDOFF.md)
