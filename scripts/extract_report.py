"""Local preview and review exports. No web server."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import pymupdf

from backend.app.extraction import extract, review_group


def annotate_rows(result, path, marked=()):
    for r in result["observations"]:
        identity = [
            r["source"],
            r.get("word_label", r["label"]),
            r["year"],
            r.get("bbox"),
        ]
        r["id"] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:12]
        if r["id"] in marked:
            r["issues"].append("manual_review")
            r.update(status="review_required", value=None, normalized=None)
        r["review_group"] = review_group(r)
        r["link"] = path.resolve().as_uri() + (
            f"#page={r['page']}" if r["page"] else ""
        )


def export(path, company=None, ocr=False, workbook_context=None):
    path = Path(path)
    result = extract(path, company, ocr, workbook_context=workbook_context)
    out = Path("data/processed") / path.parent.name / path.stem / result["sha256"][:16]
    out.mkdir(parents=True, exist_ok=True)
    rows = result["observations"]
    flags = out / "flags.txt"
    flags.touch(exist_ok=True)
    marked = set(flags.read_text().split())
    annotate_rows(result, path, marked)
    (out / "statements.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8"
    )
    fields = [
        "review_group",
        "word_label",
        "id",
        "filename",
        "company",
        "page",
        "scope",
        "standard",
        "statement",
        "year",
        "start",
        "end",
        "currency",
        "unit",
        "label",
        "code",
        "raw",
        "value",
        "normalized",
        "status",
        "issues",
        "link",
        "source",
        "sha256",
    ]
    for file in ("observations", "review_required", "page_content"):
        with (out / f"{file}.csv").open(
            "w", newline="", encoding="utf-8-sig"
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                bucket = (
                    "page_content"
                    if r["review_group"] == "likely_page_content"
                    else "review_required"
                )
                if file == "observations" or (file == bucket and r["issues"]):
                    writer.writerow(
                        {
                            k: (
                                "'" + v
                                if isinstance(v, str)
                                and v.lstrip().startswith(("=", "+", "@", "-"))
                                and k not in ("value", "normalized")
                                else v
                            )
                            for k, v in r.items()
                        }
                    )
    lines = [
        "# Extraction preview",
        "",
        "Open the source link to inspect a figure. Record IDs for manual review in flags.txt, one per line.",
        "",
        "| ID | Source | Scope | Label | Period end | Currency | Unit | Reported | Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    if path.suffix.lower() == ".pdf":
        with pymupdf.open(path) as doc:
            for n in sorted({r["page"] for r in rows}):
                doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(
                    out / f"page-{n}.png"
                )
    previous = None
    for r in rows:
        if r["page"] != previous:
            previous = r["page"]
            if len(lines) == 6:
                lines = lines[:-2]
            lines.extend(
                [
                    "",
                    f"## PDF page {previous}",
                    "",
                    f"![Original statement](page-{previous}.png)",
                    "",
                    "| ID | Source | Scope | Label | Period end | Currency | Unit | Reported | Status |",
                    "|---|---|---|---|---|---|---|---|---|",
                ]
            )
        location = r["page"] or r["source"]["sheet"] + "!" + r["source"]["cell"]
        status = (
            "manual review"
            if str(r["id"]) in marked
            else ", ".join(r["issues"]) or r["status"]
        )
        label = r["label"].replace("|", "/").replace("<", "&lt;")
        lines.append(
            f"|{r['id']}|[{path.name} · {location}]({r['link']})|{r['scope']} {r.get('standard') or ''}|{label}|{r['end'] or r['year']}|{r['currency']}|{r['unit']}|{r['raw']}|{status}|"
        )
    (out / "preview.md").write_text("\n".join(lines), encoding="utf8")
    print(out, len(rows), sum(not r["issues"] for r in rows), len(result["warnings"]))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--company")
    p.add_argument("--ocr", action="store_true")
    p.add_argument(
        "--workbook-context",
        type=Path,
        help="JSON with sheet, scope, currency and evidence",
    )
    args = p.parse_args()
    supplied = (
        json.loads(args.workbook_context.read_text(encoding="utf8"))
        if args.workbook_context
        else None
    )
    export(args.file, args.company, args.ocr, supplied)
