# Extraction limits

- Treat every result as a draft. Review page images against the original document. An unreviewed amount has passed structural checks only.
- PDF recognition targets explicit headings and two adjacent annual columns. Split rows, table notes, nonstandard fonts, different fiscal calendars, multiple dates on one line and missing headings may be missed or misread. A missing table cannot produce per-cell warnings. Compare statement coverage with the inventory.
- Company auto-detection looks for an English auditor salutation ending in Limited. The batch supplied legal names explicitly. Confirm the company separately.
- Native processing recognizes INR, USD, EUR and GBP where supported by evidence. An ambiguous dollar sign alone is insufficient. Decimal comma parsing is an explicit helper option, not an automatic locale detector. No currency conversion occurs.
- OCR is optional for sparse pages with embedded images. OCR observations require review. Mixed pages with substantial native text can escape detection. The historical scan check measured numeric recognition only.
- XLSX support assumes one statement per sheet with explicit year headers and a common unit. Formula caches are never trusted automatically. The real Microsoft balance sheet check used documented analyst context. Legacy XLS, macros and encrypted reports are outside support.
- [M2.1 results](RELIABILITY.md) describe unresolved HCLTech encoding and heuristic review classifications. Inspect page_content.csv for misclassified rows.
- The desk review uses filesystem exports, not persistent approval records. Manual flags require a rerun. No live API, accounting checks, database, AI or interface is involved.
