"""Synthetic layout and value tests only."""

from decimal import Decimal
from pathlib import Path

import openpyxl
import pymupdf as pdf
import pytest

from backend.app.extraction import context, extract, number, period
from scripts.benchmark_extraction import score
from scripts.extract_report import export


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1,23,456", "123456"),
        ("1,234,567.80", "1234567.80"),
        ("(1,200)", "-1200"),
        ("−15", "-15"),
        ("0", "0"),
        ("₹ 2", "2"),
        ("1 200", "1200"),
        ("1,2O0", None),
        ("-", None),
        ("—", None),
        ("", None),
        ("1,23", None),
        ("N/A", None),
    ],
)
def test_numbers(raw, expected):
    assert number(raw) == (Decimal(expected) if expected else None)


def test_european():
    assert number("1.234,56", decimal_comma=True) == Decimal("1234.56")


@pytest.mark.parametrize(
    "header,expected",
    [
        ("INR lakh", ("INR", "lakhs")),
        ("₹ crore", ("INR", "crores")),
        ("US$ millions", ("USD", "millions")),
        ("$ thousands", (None, "thousands")),
        ("GBP units", ("GBP", "units")),
        ("€ billion", ("EUR", "billions")),
        ("INR or USD", (None, None)),
    ],
)
def test_headers(header, expected):
    assert context(header) == expected


def test_period():
    assert period("Year ended 30 June", 2024, "cash_flow") == (
        "2023-07-01",
        "2024-06-30",
    )
    assert period("As at Marc h 31", 2025, "balance_sheet") == (None, "2025-03-31")
    assert period("Quarter ended May 31", 2024, "income_statement") == (None, None)


def make_pdf(path, scanned=False):
    with pdf.open() as doc:
        for n in range(2):
            p = doc.new_page()
            p.insert_text(
                (42, 60),
                "Consolidated Balance Sheet" + (" (contd.)" if n else ""),
                fontsize=16,
            )
            if not n:
                p.insert_text((42, 90), "INR lakhs")
            p.insert_text((200, 115), "As at March 31,")
            for x, year, val in [(350, "2025", "100"), (450, "2024", "(20)")]:
                p.insert_text((x, 140), year)
                p.insert_text((x, 180), val)
            p.insert_text((42, 180), "Total equity" if n else "Total assets")
        if scanned:
            with pdf.open() as scan:
                scan.new_page().insert_image(
                    doc[0].rect,
                    stream=doc[0].get_pixmap(matrix=pdf.Matrix(3, 3)).tobytes(),
                )
                scan.save(path)
        else:
            doc.save(path)


def test_pdf(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "sample.pdf"
    make_pdf(path)
    rows = extract(path, "Synthetic")["observations"]
    assert [r["normalized"] for r in rows] == ["10000000", "-2000000"] * 2
    assert rows[-1]["source"]["page"] == 2
    assert rows[-1]["label"] == "Total equity"
    out = export(path, "Synthetic")
    assert (out / "page-2.png").exists()
    import json

    first = json.loads((out / "statements.json").read_text())["observations"][0]
    (out / "flags.txt").write_text(first["id"])
    export(path, "Synthetic")
    reviewed = json.loads((out / "statements.json").read_text())["observations"][0]
    assert reviewed["value"] is None and "manual_review" in reviewed["issues"]


def test_scan(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    make_pdf(path, True)
    assert extract(path, "Synthetic")["warnings"]
    folder = Path("C:/Program Files/Tesseract-OCR/tessdata")
    if folder.exists():
        monkeypatch.setenv("TESSDATA_PREFIX", str(folder))
    elif not pdf.get_tessdata():
        pytest.skip("English Tesseract data unavailable")
    result = extract(path, "Synthetic", True)
    assert result["observations"], result["warnings"]
    assert all(
        "ocr" in r["issues"] and r["value"] is None for r in result["observations"]
    )


def test_excel(tmp_path):
    path = tmp_path / "test.xlsx"
    book = openpyxl.Workbook()
    s = book.active
    s.merge_cells("A1:C1")
    s["A1"] = "Standalone Balance Sheet"
    s.append(["USD millions"])
    s.append(["As at December 31", 2025, 2024])
    s.append(["Total assets", 20, "=1+1"])
    book.save(path)
    first, second = extract(path, "Synthetic")["observations"]
    assert first["normalized"] == "20000000" and first["scope"] == "standalone"
    assert second["source"]["cell"] == "C4" and second["value"] is None
    assert second["formula"] == "=1+1" and "missing_formula_result" in second["issues"]


def test_invalid_pdf(tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"invalid")
    with pytest.raises(pdf.FileDataError):
        extract(path)


def test_missing_and_incorrect_are_counted():
    ref = {
        "status": "confirmed",
        "code": "total_assets",
        "scope": "consolidated",
        "end": "2025-03-31",
        "sha256": "abc",
        "company": "Synthetic",
        "filename": "test.pdf",
        "page": "1",
        "label": "Total assets",
        "start": "",
        "currency": "INR",
        "unit": "crores",
        "statement": "balance_sheet",
        "value": "25",
    }
    bad = dict(ref, status="unreviewed", value="20", normalized="200000000")
    result = score([ref, dict(ref, code="goodwill")], [bad])
    assert result["false_acceptance"] == [1, 1]
    assert (
        result["accuracy"] == [0, 1]
        and result["coverage"] == [1, 2]
        and result["overall"] == [0, 2]
    )
