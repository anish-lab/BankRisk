# Extraction workflow

M2.1 adds recovery of zero-width label characters only from aligned PDF spans, preserves both labels and routes review candidates without deleting any rows. Spreadsheet context applies only to the named worksheet. See [evidence and limitations](RELIABILITY.md).

The inventory scans headers and dates with PyMuPDF. The extractor never reads manual reference files or uses fixed company names, page numbers or amounts. It groups words by position, requires an explicit statement heading, and anchors two adjacent financial years to separate numeric columns. Rotated side headings are handled separately. Font names can provide evidence of a rupee glyph where the text layer returns an ordinary letter. pdfplumber was used to investigate text-layer problems and showed similar corruption.

A matching continuation can inherit missing units and currency only from the preceding statement with matching scope, years and standard. Visible Ind AS and IFRS headings distinguish observations. A year-ended header implies a normal twelve-month period. Missing or conflicting information triggers review.

The Excel reader takes labels from column A, periods from a year row and metadata from preceding headers. A merged heading is read at its top-left cell. Formulas are preserved and require review even if a cached value exists.

Both paths use config/terminology.yaml, the 70-field catalogue, decimal parsing, base currency scaling and the M1 Observation contract for populated values. Review candidates retain raw evidence and null amounts. No accounting equation is evaluated.

Export creates a page image and linked Markdown table for each detected PDF table page, JSON, two CSV files and flags.txt. Rerunning uses the same output folder for identical input paths and hashes. A changed layout or parser may change row IDs. Keep earlier review notes before regenerating exports.
