"""Synthetic checks for M2.1 evidence recovery and routing."""

import openpyxl
import pymupdf
import pytest

from backend.app.extraction import extract, group, review_group, table


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Membership Number:", "likely_page_content"),
        ("Trade payables", "financial"),
        ("Unclear caption", "uncertain"),
    ],
)
def test_routing(label, expected):
    row = {"label": label, "issues": ["unmapped_label"]}
    assert review_group(row) == expected
    row["issues"].append("manual_review")
    assert review_group(row) == "financial"


def test_zero_width_evidence():
    class FakePage:
        rect = pymupdf.Rect(0, 0, 400, 500)

        def get_text(self, *args, **kwargs):
            line = {
                "bbox": (10, 90, 100, 100),
                "spans": [
                    {"text": "Total eq", "bbox": (10, 90, 55, 100), "font": "Regular"},
                    {"text": "u", "bbox": (55, 90, 55, 100), "font": "Regular"},
                    {"text": "ity", "bbox": (55, 90, 100, 100), "font": "Regular"},
                ],
            }
            return {"blocks": [{"lines": [line]}]}

    rows = group(
        [
            (10, 10, 120, 20, "Consolidated Balance Sheet"),
            (10, 30, 120, 40, "As at March 31, INR millions"),
            (200, 60, 230, 70, "2025"),
            (300, 60, 330, 70, "2024"),
            (10, 90, 100, 100, "Total eq ity"),
            (200, 90, 230, 100, "11"),
            (300, 90, 330, 100, "12"),
        ]
    )
    base = {"filename": "sample.pdf", "page": 1, "company": "Synthetic"}
    before, _ = table(rows, None, base.copy(), False)
    assert before[0]["value"] is None
    after, _ = table(rows, None, base.copy(), False, FakePage())
    assert after[0]["word_label"] == "Total eq ity"
    assert after[0]["span_label"] == "Total equity"
    assert after[0]["code"] == "total_equity" and after[0]["value"] == "11"


def test_sheet_context(tmp_path):
    path = tmp_path / "sample.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Balance Sheets"])
    sheet.append(["In millions"])
    sheet.append([None, "June 30, 2025", None, "June 30, 2024"])
    sheet.append(["Total assets", 10, None, 9])
    book.save(path)
    hint = {
        "sheet": sheet.title,
        "scope": "consolidated",
        "currency": "USD",
        "evidence": "Synthetic test",
    }
    assert not extract(path, "Sample")["observations"]
    rows = extract(path, "Sample", workbook_context=hint)["observations"]
    assert rows[1]["source"]["cell"] == "D4" and rows[1]["end"] == "2024-06-30"
    assert rows[0]["supplied_context"] == hint and rows[0]["normalized"] == "10000000"
    sheet["A2"] = "INR millions"
    book.save(path)
    with pytest.raises(ValueError, match="conflicts"):
        extract(path, "Sample", workbook_context=hint)
