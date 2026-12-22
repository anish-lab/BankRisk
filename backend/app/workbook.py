"""Read explicit annual Excel headers without calculating formulas."""

import re
from datetime import date

from openpyxl import load_workbook

from .extraction import NAMES, context, identify, key, observe, period


def text(cell):
    if isinstance(cell.value, date):
        return cell.value.strftime("%d %B %Y")
    return "" if cell.value is None else str(cell.value)


def excel_rows(path, company, digest, workbook_context=None):
    if workbook_context:
        from iso4217 import Currency

        Currency(workbook_context["currency"])
        if (
            workbook_context["scope"] not in ("consolidated", "standalone")
            or not workbook_context["evidence"].strip()
        ):
            raise ValueError(
                "Workbook context needs explicit scope and supporting evidence"
            )
    book = load_workbook(path, keep_links=False)
    values = load_workbook(path, keep_links=False, data_only=True)
    records, warnings = [], []
    for sheet in book:
        headers = []
        columns = {}
        for row in sheet.iter_rows():
            line = " ".join(text(c) for c in row).strip()
            if not columns:
                headers.append(line)
                for cell in row:
                    year = re.search(r"\b20\d{2}\b", text(cell))
                    if year and cell.column > 1:
                        columns[cell.column] = int(year[0])
                continue
            identity = identify(headers)
            supplied = (
                workbook_context
                if workbook_context and workbook_context["sheet"] == sheet.title
                else None
            )
            if (
                not identity
                and supplied
                and any(key(h) in ("balancesheet", "balancesheets") for h in headers)
            ):
                identity = (supplied["scope"], "balance_sheet")
            if not identity:
                break
            scope, kind = identity
            header = " ".join(headers)
            currency, unit = context(header)
            if supplied:
                if (currency and supplied["currency"] != currency) or supplied[
                    "scope"
                ] != scope:
                    raise ValueError("Workbook context conflicts with the sheet")
                currency = supplied["currency"]
            label = text(row[0])
            if not label:
                continue
            code = NAMES.get((kind, key(label)))
            for col, year in columns.items():
                cell = row[col - 1]
                start, end = period(header, year, kind)
                ref = {
                    "format": "xlsx",
                    "document_name": path.name,
                    "sheet": sheet.title,
                    "cell": cell.coordinate,
                }
                raw = text(values[sheet.title][cell.coordinate])
                formula = text(cell) if cell.data_type == "f" else None
                issues = []
                if formula:
                    issues.append(
                        "check_formula_cache" if raw else "missing_formula_result"
                    )
                if not company:
                    issues.append("company_identity")
                meta = {
                    "filename": path.name,
                    "page": None,
                    "company": company,
                    "sha256": digest,
                    "scope": scope,
                    "statement": kind,
                    "start": start,
                    "end": end,
                    "year": str(year),
                    "unit": unit,
                    "currency": currency,
                    "method": "xlsx",
                    "formula": formula,
                    "number_format": cell.number_format,
                    "header_text": header,
                    "supplied_context": supplied,
                }
                records.append(observe(meta, code, label, raw, issues, ref))
        if not columns or not any(r["source"]["sheet"] == sheet.title for r in records):
            warnings.append([sheet.title, "check statement and period headers"])
    book.close()
    values.close()
    return records, warnings
