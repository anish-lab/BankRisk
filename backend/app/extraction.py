"""Two-column annual statements. Keep raw candidates distinct from accepted values."""

import calendar
import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal, localcontext
from pathlib import Path

import pymupdf as pdf
import yaml

from .schemas.catalog import CATALOG, CATALOG_PATH
from .schemas.financial import Observation

SCALE = {
    "units": 1,
    "thousands": 1000,
    "lakhs": 100000,
    "millions": 1000000,
    "crores": 10000000,
    "billions": 1000000000,
}
HEAD = {
    "balance_sheet": r"balance sheets?|statements? of financial position",
    "income_statement": r"statements? of (?:profit and loss|operations|income)|income statements?",
    "cash_flow": r"statements? of cash flows?|cash flow statements?",
}
ALIASES = yaml.safe_load(
    CATALOG_PATH.with_name("terminology.yaml").read_text(encoding="utf8")
)


def key(label):
    return re.sub(r"[^a-z0-9]", "", label.lower())


NAMES = {
    (f.statement, key(label)): code
    for code, f in CATALOG.items()
    for label in [code, *ALIASES.get(code, [])]
}


def number(raw, decimal_comma=False):
    text = re.sub(
        r", +(?=\d)", ",", raw.strip().replace("−", "-").replace("\u00a0", " ")
    )
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    text = re.sub(r"^(?:₹|US\$|[$£€]|INR|USD|GBP|EUR)\s*", "", text)
    if decimal_comma:
        text = text.translate(str.maketrans(",.", ".,"))
    if not re.fullmatch(
        r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?: \d{3})+)(?:\.\d+)?",
        text,
    ):
        return None
    if negative and text.startswith(("+", "-")):
        return None
    return Decimal(("-" if negative else "") + text.replace(",", "").replace(" ", ""))


def context(text):
    currencies = {
        code
        for code, pattern in {
            "INR": r"₹|\bINR\b|\bRs\.|\brupees\b",
            "USD": r"US\$|\bUSD\b",
            "GBP": r"£|\bGBP\b",
            "EUR": r"€|\bEUR\b",
        }.items()
        if re.search(pattern, text, re.IGNORECASE)
    }
    units = {
        unit
        for unit in SCALE
        if re.search(r"\b" + unit[:-1] + r"s?\b", text, re.IGNORECASE)
    }
    return (
        next(iter(currencies)) if len(currencies) == 1 else None,
        next(iter(units)) if len(units) == 1 else None,
    )


def period(header, year, kind):
    for i, month in enumerate(calendar.month_name):
        if not i:
            continue
        pattern = r"\s*".join(month)
        match = re.search(
            rf"\b(?:(\d{{1,2}})\s+{pattern}|{pattern}\s+(\d{{1,2}}))\b",
            header,
            re.IGNORECASE,
        )
        if match:
            try:
                day = int(match[1] or match[2])
                end = date(year, i, day)
                if kind == "balance_sheet":
                    return None, end.isoformat()
                if not re.search(r"year\s+ended", header, re.IGNORECASE):
                    break
                prior = date(year - 1, i, min(day, calendar.monthrange(year - 1, i)[1]))
                return (prior + timedelta(days=1)).isoformat(), end.isoformat()
            except ValueError:
                break
    return None, None


def group(words):
    rows = []
    for w in sorted(words, key=lambda w: w[1]):
        if not rows or w[1] - rows[-1][0][1] > 3:
            rows.append([])
        rows[-1].append(w)
    return [sorted(row) for row in rows]


def join(row):
    return " ".join(w[4] for w in row)


def identify(lines):
    for line in lines[:16]:
        for kind, pattern in HEAD.items():
            m = re.fullmatch(
                r"(consolidated|standalone|separate)\s+(?:"
                + pattern
                + r")(?:\s*\(?cont(?:d|inued)\.?\)?)?",
                line,
                re.IGNORECASE,
            )
            if m:
                return (
                    "consolidated" if m[1].lower() == "consolidated" else "standalone"
                ), kind
    return None


def observe(meta, code, label, raw, issues, source):
    unit = "units" if code and CATALOG[code].measure == "per_share" else meta["unit"]
    value = number(raw)
    issues = list(issues)
    if value is None:
        issues.append("missing_or_ambiguous_number")
    if not code:
        issues.append("unmapped_label")
    for k in ("currency", "end"):
        if not meta[k]:
            issues.append("unknown_" + k)
    if not unit:
        issues.append("unknown_unit")
    symbol, _ = context(raw)
    if (symbol and symbol != meta["currency"]) or ("$" in raw and not symbol):
        issues.append("currency_conflict")
    if not issues:
        with localcontext() as ctx:
            ctx.prec = len(value.as_tuple().digits) + 12
            normalized = value * SCALE[unit]
        Observation(
            code=code,
            original_label=label,
            raw_text=raw,
            unit=unit,
            origin="extracted",
            source=source,
            reported_value=value,
            normalized_value=normalized,
        )
    return dict(
        meta,
        code=code,
        label=label,
        raw=raw,
        unit=unit,
        origin="extracted",
        value=None if issues else str(value),
        normalized=None if issues else str(normalized),
        source=source,
        issues=issues,
        status="review_required" if issues else "unreviewed",
    )


def table(rows, state, base, ocr, page=None):
    scope, kind = identify([join(r) for r in rows[:16]]) or (None, None)
    if not kind:
        return [], None
    for index, row in enumerate(rows[:30]):
        years = [w for w in row if re.fullmatch(r"20\d\d", w[4])]
        if len(years) == 2 and abs(int(years[0][4]) - int(years[1][4])) == 1:
            break
    else:
        return [], None
    header = " ".join(join(r) for r in rows[: index + 1])
    standard = re.search(r"\b(Ind AS|IFRS)\b", header, re.IGNORECASE)
    base["standard"] = standard[0].upper() if standard else None
    if "notes to the" in header.lower():
        return [], None
    if page is not None and not ocr:
        # Some embedded fonts encode ₹ as a Latin letter. Retain the original text.
        clip = pdf.Rect(0, 0, page.rect.width, max(w[3] for w in row))
        if base.get("vertical_heading"):
            clip = page.rect
        spans = [
            s
            for b in page.get_text("dict", clip=clip, flags=pdf.TEXTFLAGS_TEXT)[
                "blocks"
            ]
            for line in b.get("lines", [])
            for s in line["spans"]
            if not base.get("vertical_heading") or line["dir"] == (0, -1)
            if "rupee" in s["font"].lower() and s["text"].strip()
        ]
        if spans:
            base["currency_font"] = spans[0]["font"]
            header += " INR"
    base["header_text"] = " ".join(join(r) for r in rows[: index + 1])
    currency, unit = context(header)
    signature = (scope, kind, tuple(w[4] for w in years), base["standard"])
    if (
        state
        and state[0] == signature
        and re.search(r"cont(?:d|inued)", header, re.IGNORECASE)
        and not currency
        and not unit
    ):
        currency, unit = state[1:]
    anchors = [w[2] for w in years]
    gap = anchors[1] - anchors[0]
    if gap < 25:
        return [], None
    # The word tokenizer drops zero-width glyphs. Only use exact same-line
    # span evidence that resolves to an existing catalogue label.
    span_labels = []
    if page is not None and not ocr:
        for block in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]:
            for line in block.get("lines", []):
                spans = line["spans"]
                if any(
                    s["text"].strip() and s["bbox"][0] == s["bbox"][2] for s in spans
                ):
                    span_labels.append(
                        (line["bbox"], "".join(s["text"] for s in spans).strip())
                    )
    section = ""
    signature_block = False
    result = []
    for row in rows[index + 1 :]:
        left = [w for w in row if w[2] < anchors[0] - 0.72 * gap]
        while left and re.fullmatch(r"[\d.,]+(?:\([a-z]\))?|and", left[-1][4]):
            left.pop()
        label = join(left)
        if not label:
            continue
        if re.search(
            r"as per our report|for and on behalf of|chartered accountants|firm registration",
            label,
            re.IGNORECASE,
        ):
            signature_block = True
        evidence = {}
        if signature_block:
            evidence["signature_block"] = True
        recovered = [
            s
            for box, s in span_labels
            if abs(box[1] - left[0][1]) < 1
            and abs(box[0] - left[0][0]) < 1
            and (kind, key(s)) in NAMES
        ]
        if len(recovered) == 1 and (kind, key(label)) not in NAMES:
            evidence.update(word_label=label, span_label=recovered[0])
            label = recovered[0]
        token = key(re.sub(r"^\([a-z0-9]+\)\s+", "", label, flags=re.IGNORECASE))
        if token in (
            "noncurrentassets",
            "currentassets",
            "currentliabilities",
            "noncurrentliabilities",
        ):
            section = "non_current" if token.startswith("non") else "current"
        if token.startswith("total"):
            section = ""
        code = NAMES.get((kind, token))
        if (
            kind == "balance_sheet"
            and section
            and token in ("investments", "borrowings", "leaseliabilities")
        ):
            code = (
                section + "_" + token.replace("leaseliabilities", "lease_liabilities")
            )
        cells = [
            [w for w in row if x - gap * 0.66 < w[2] < x + gap * 0.3] for x in anchors
        ]
        if not any(cells) and not code:
            continue
        for y, cell in zip(years, cells):
            start, end = period(header, int(y[4]), kind)
            source = {
                "format": "pdf",
                "document_name": base["filename"],
                "page": base["page"],
            }
            issues = ["ocr"] if ocr else []
            if signature_block:
                issues.append("signature_block")
            if len(cell) != 1 and not re.fullmatch(
                r"\d{1,3}(?:, \d{2})*, \d{3}", join(cell)
            ):
                issues.append("check_column")
            meta = dict(
                base,
                **evidence,
                statement=kind,
                scope=scope,
                currency=currency,
                unit=unit,
                start=start,
                end=end,
                year=y[4],
                method="ocr" if ocr else "pdf",
                bbox=[
                    min(w[0] for w in row),
                    min(w[1] for w in row),
                    max(w[2] for w in row),
                    max(w[3] for w in row),
                ],
            )
            result.append(observe(meta, code, label, join(cell), issues, source))
    return result, (signature, currency, unit)


def pdf_rows(path, company, digest, use_ocr=False):
    state = None
    names = {}
    results, warnings = [], []
    with pdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError("Encrypted PDF")
        for page in doc:
            n = page.number + 1
            words = page.get_text("words")
            ocr = len(words) < 12 and bool(page.get_images())
            if ocr:
                if not use_ocr:
                    warnings.append([n, "sparse page, check OCR"])
                    state = None
                    continue
                try:
                    tp = page.get_textpage_ocr(full=True, dpi=220)
                    words = page.get_text("words", textpage=tp)
                except RuntimeError as error:
                    warnings.append([n, str(error)])
                    state = None
                    continue
            plain = " ".join(w[4] for w in words)
            for match in re.finditer(
                r"\bto the (?:members|shareholders) of\s+([a-z][a-z&. ]{1,65}? limited)\b",
                plain,
                re.IGNORECASE,
            ):
                names.setdefault(match[1].lower(), n)
            if not any(
                w[4].lower() in ("consolidated", "standalone", "separate")
                for w in words
            ):
                state = None
                continue
            rows = group(words)
            base = {
                "company": company,
                "filename": path.name,
                "sha256": digest,
                "page": n,
            }
            if not ocr and not identify([join(r) for r in rows[:16]]):
                # Some reports rotate only the heading and unit along the left margin.
                vertical = [
                    line
                    for block in page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)[
                        "blocks"
                    ]
                    for line in block.get("lines", [])
                    if line["dir"] == (0, -1)
                ]
                titles = [
                    "".join(s["text"] for s in line["spans"]).strip()
                    for line in vertical
                ]
                if identify(titles):

                    def horizontal(w, vertical=vertical):
                        return not any(
                            pdf.Rect(line["bbox"]).contains(
                                pdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
                            )
                            for line in vertical
                        )

                    rows = [[(0, 0, 0, 0, t)] for t in titles] + group(
                        filter(horizontal, words)
                    )
                    base["vertical_heading"] = True
            found, state = table(rows, state, base, ocr, page)
            if not found and identify([join(r) for r in rows[:16]]):
                warnings.append([n, "check heading or unsupported layout"])
            results.extend(found)
    if not company and len(names) == 1:
        company = next(iter(names)).title()
        for r in results:
            r["company"] = company
            r["company_page"] = next(iter(names.values()))
    if not company or (names and (len(names) > 1 or company.lower() not in names)):
        warnings.append([None, "Confirm company identity", names])
        for r in results:
            r.update(status="review_required", value=None, normalized=None)
            r["issues"].append("company_identity")
    return results, warnings


def review_group(row):
    """Route candidates without discarding evidence or changing their amounts."""
    if not row["issues"]:
        return "unreviewed"
    if row.get("code") or "manual_review" in row["issues"]:
        return "financial"
    label = row["label"]
    if row.get("signature_block") or re.search(
        r"\b(?:DIN|membership|chief financial officer|managing director|annual report|company secretary|registered office)\b",
        label,
        re.IGNORECASE,
    ):
        return "likely_page_content"
    if re.search(
        r"\b(?:assets?|cash|profit|tax(?:es)?|income|liabilities|equity|expenses?|loans?|investments?|receivables?|payables?|provisions?|revenue|interest|dividends?|loss|capital|debt|billed|unbilled|payments?|shares?|borrowings?|depreciation|operations|gains?|proceeds|balances?|reserves?)\b",
        label,
        re.IGNORECASE,
    ):
        return "financial"
    return "uncertain"


def extract(path, company=None, use_ocr=False, *, workbook_context=None):
    path = Path(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if path.suffix.lower() == ".pdf":
        records, warnings = pdf_rows(path, company, digest, use_ocr)
    elif path.suffix.lower() == ".xlsx":
        from .workbook import excel_rows

        records, warnings = excel_rows(path, company, digest, workbook_context)
    else:
        raise ValueError("Expected .pdf or .xlsx")
    seen = {}
    for r in records:
        if r["code"] and r["raw"] and r["end"]:
            k = (r["scope"], r.get("standard"), r["statement"], r["code"], r["end"])
            if k in seen:
                for candidate in (r, seen[k]):
                    candidate.update(
                        status="review_required", value=None, normalized=None
                    )
                    candidate["issues"].append("multiple_candidates")
            seen[k] = r
    if not records:
        warnings.append([None, "no supported tables found"])
    return {
        "path": str(path),
        "sha256": digest,
        "observations": records,
        "warnings": warnings,
    }
