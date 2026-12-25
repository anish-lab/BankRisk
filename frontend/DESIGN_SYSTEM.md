# BankRisk interface direction

The approved Phase 3H-6 overview establishes the hierarchy and visual language for the full company research workspace. It helps analysts understand reported performance, review data quality and trace a financial result to its source.

## Reference principles

- [Linear](https://linear.app/now/how-we-redesigned-the-linear-ui): compact controls, reliable alignment, consistent navigation and hierarchy.
- [Mercury](https://mercury.com/blog/august-2025-product-updates): calm banking workflows, purposeful financial tables and context-driven data views.
- [Ramp](https://ramp.com/spend-management): action-oriented financial controls, review priorities and operational clarity.
- [Koyfin](https://www.koyfin.com/features/financial-analysis/): dense financial research, comparable historical values and movement between graphical and tabular views.

BankRisk uses its own warm editorial visual identity and company-level context bar. It makes reported basis, financial status and source evidence consistently visible.

## Foundations

The CSS custom properties in `src/styles.css` are the source of truth for colors and core spacing. Use warm off-white surfaces, deep forest text, restrained green selection, neutral rules, amber for review and red for serious findings. Use color alongside a text status. Use Inter Variable for interface text and tabular numerals, with Georgia for the company heading and evidence titles. Compact labels and controls establish a restrained hierarchy. Borders and alignment define sections; shadows are limited to overlays. Use meaningful text and whitespace around the financial content.

## Research and evidence

- The company, report period, reporting basis (scope, currency, accounting standard), and saved run selectors remain visible above the research tabs. Their values are encoded in the URL. Only complete analysis runs populate the overview.
- Overview pairs revenue and profit charts on aligned fiscal periods with independent scales. YoY figures use eligible changes supplied by the API. The review panel identifies triggered risk and data-quality findings; zero data-quality alerts leaves completeness unconfirmed.
- Monetary figures display in INR crore or other currency millions; financial percentages display as percentages of the stored fractional ratios. Keep the exact Decimal strings for evidence and calculations. The source panel preserves original reported text, value, unit, document name, page/cell, source status and hash. The chart uses visual-only numeric coordinates.
- The evidence drawer displays exact currency-grouped values, server formulas, and source observations. Expand Technical metadata to inspect or copy identifiers and hashes. The drawer supports keyboard focus, Escape, close and source selection. Distinct text and indicators identify unavailable, provisional and review-required data.
- Statements and ratios use comparative matrices. Working capital pairs a metric history with period results. Trends emphasize charts and API-supplied growth. Validation uses a reconciliation ledger, risk a filterable review list, and peers a cohort and exclusions split. Documents pair a report ledger and job history. Workspace pairs company coverage and saved runs.

## Local review

With the existing API and worker running, install the frontend's locked dependencies and start the development server:

```powershell
rtk proxy npm --prefix frontend ci
rtk proxy npm --prefix frontend run dev
```

Open [http://localhost:5173](http://localhost:5173). Sign in using the local account documented in [FRONTEND_HANDOFF.md](../FRONTEND_HANDOFF.md). Run `rtk proxy npm --prefix frontend test` and `rtk proxy npm --prefix frontend run build` for the focused frontend tests, TypeScript and production bundle validation.
