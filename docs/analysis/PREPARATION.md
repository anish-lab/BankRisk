# Stage 3A · Financial data preparation and eligibility

Stage 3A is approved. Stage 3B now consumes these records read-only and stores independent accounting results. See [validation rules](VALIDATION_RULES.md) and [measured results](VALIDATION_BENCHMARK.md). This report retains the preparation baseline.

## Scope

Stage 3A adapts the existing extraction JSON without changing the extraction code or the 70-field catalogue. Source amounts remain extracted amounts. The engine does not perform accounting reconciliations, derive missing financial totals or calculate ratios yet. Those stages await approval.

The preparation workflow checks the original document SHA-256 against the export, reads current manual flags, verifies row metadata and groups observations by company, scope, accounting standard, currency, statement and exact reporting dates. The company name is supplied by the existing export and has not been independently resolved for every company. An unspecified accounting standard is kept separate from explicit Ind AS and IFRS. It remains an uncertainty for later cross-period or peer analysis.

Every prepared field retains all candidate evidence, including original label, raw text, reported amount, normalized amount, units, original PDF page or worksheet cell, source document and export hashes, composite observation ID and any reference matches. The composite ID joins the document hash and existing extraction row ID. A separate quarantine retains the original row and explanation when a field or its context cannot be assigned. No candidate evidence is deleted.

## Eligibility and conflict rules

- A usable candidate has an explicit extraction origin, unreviewed status, coherent source location, exact finite decimal amounts, correct unit scaling and a raw amount that agrees with the parsed amount. A supplied independent reference mismatch blocks that field. Agreement is source-check evidence only.
- Matching normalized duplicates are grouped. A hash-keyed, reviewed primary period manifest supports preference for a report's current-year value. If the primary value is absent, a compatible comparative can be selected with a disclosure. Same-period candidates remain available for review and source-specific analysis.
- If independently reported amounts differ, overlapping nearest-unit rounding intervals permit a provisional selection with that assumption recorded. A difference beyond these intervals requires review. Unexplained revisions and restatements remain conflicts until explicit reconciliation evidence exists.
- Any explicit manual flag, ambiguous nonblank candidate or invalid metadata for an assignable field blocks selection of that field. A blank/dash does not provide numeric evidence. Unknown fields and unassignable contexts are quarantined.
- Each observed statement/period has entries for all its catalogue fields, including absent ones. A separate document-level summary identifies primary statements without selected usable inputs. This is structural coverage. It cannot prove that a statement is complete or accounting-consistent.
- Eligibility accepts a specific set of field keys. A problem with an unrelated field does not block the request. Cross-company, consolidated/standalone, standard and currency mixing raise an incompatibility error. Ordinary requests must share an end date and compatible flow start dates. Historical requests explicitly identify their dates. Future formula rules must check annual continuity and compatible source presentations, and add metric-specific reconciliation dependencies.

Status is provisional when usable values exist, insufficient_data when required evidence is missing, and review_required when evidence is unresolved. All accounting validation states remain pending. This stage has no analyst-verified status or calculated values. The reference matcher is independent of parsing and comparison requires label, source page, currency, unit, period, scope and amount agreement. A matched source and a correct future formula are distinct checks.

## Local command

The manifest maps source SHA-256 to the reviewed primary period end and source page. The local manifest was prepared from the Stage 2A inventory and confirmed balance sheet pages in [report inventory](../extraction/REPORT_INVENTORY.md). The visual-reference CSV was separately transcribed from the Infosys original PDF. Both live under ignored data/analysis/stage3a. When preparing other reports, supply a manifest with the same structure and independently verified dates. The extraction file name does not determine reporting period.

```powershell
rtk uv run --locked python -m scripts.prepare_financials --manifest data/analysis/stage3a/primary_periods.json --reference data/analysis/stage3a/infosys_visual_reference.csv
```

Use --exports with specific extraction JSON paths for another corpus, including XLSX exports. Use --reference repeatedly for multiple compatible reference files. Outputs under data/analysis/stage3a include prepared_fields.json, field_status.csv, quarantine.json, reference_comparison.json and summary.json. The original PDFs, extraction JSON and flags are hashed before and after processing. References and generated data stay local.

## Actual result

The final corpus run processed all 20 original PDF exports (8,430 source candidates). There are 2,612 field keys, including missing catalogue entries across current/comparative and standalone/consolidated contexts. These are not counts of independently verified financial figures.

| Status | Count |
|---|---:|
| Provisional | 1,344 |
| Insufficient data | 1,219 |
| Review required | 49 |

The 49 review fields include 42 unresolved source candidates and seven conflicting reported values. Quarantine contains 6,210 original rows, of which 6,082 have unmapped or unrecognized fields and 128 have known fields but unusable context or evidence. Quarantine includes both financial and non-financial content. It is separate from the older extraction review queue and has a different counting unit.

Four reports have no selected primary consolidated income or cash-flow inputs in the prepared output. They are HCLTech FY2024 and TCS FY2022, FY2025 and FY2026. The other 16 have at least one selected primary input from each of the three statements. This does not establish completeness of those statements. All original hashes checked by the command were unchanged.

## Independent Infosys reference inputs

Fresh renders of the original FY2025 PDF pages 274–277 and 283–284 were inspected. The period is FY2024–25 with FY2023–24 comparative data. The visual-reference CSV records 78 numeric cells and two unavailable total tax subtotals. It adds total expenses, current/deferred tax, parent equity, profit attribution, lease balances, non-controlling interests and trade payables to the earlier sample. It does not use extraction output to establish the expected values.

| Source-data comparison | Result |
|---|---:|
| Applicable reported cells | 78 |
| Matched source evidence | 72 |
| Missing or requiring review | 6 |
| Mismatch among emitted matching candidates | 0 |
| Unavailable total tax subtotal entries | 2 |

The six missing cells are the two years of equity attributable to owners (PDF 275), profit attributable to owners and non-controlling profit (PDF 277). The independently transcribed amounts remain in reference data without substitution into prepared records. Profit attribution and full ROE remain dependent on source evidence or future controlled mapping. The FY2025 current assets, current liabilities, total assets, total equity, profit after tax, current/deferred tax, operating/investing/financing cash flow and opening/closing cash all have matched reference evidence in the selected provisional fields. Source figures have been verified for future benchmark construction, while formula correctness awaits subsequent implementation.

## Testing and remaining limitations

The existing suite passed 71 tests before work. The final suite passed 94 tests including 23 new Stage 3A tests. Cases cover missing fields, zero versus null, currency and scope separation, historical requests, scale equivalence, conflict behavior, manual flags, reference mismatches, exact decimal input, spreadsheet lineage, deterministic output, and immutable source handling. Ruff passed for the new files.

The current benchmark is specific to one report and does not establish source accuracy for the corpus. Unknown accounting standards remain provisional. The adapter cannot recover unmapped rows, adjudicate actual restatements, verify every source page visually or establish debt, cash and operating-cost component completeness. No fields were added because preparation needs no new definition. New disclosed concepts may be added individually to the catalogue in a later approved stage. The subsequent accounting and analysis stages remain paused.
