"""Score a fixed independent transcription, including missing fields in coverage."""

import csv
import json
import sys
from decimal import Decimal
from pathlib import Path


def score(refs, rows):
    applicable = extracted = correct = accepted = false = 0
    errors = []
    for ref in refs:
        if ref["status"] != "confirmed":
            continue
        applicable += 1
        hits = [
            r
            for r in rows
            if r["code"] == ref["code"]
            and r["scope"] == ref["scope"]
            and (not ref.get("standard") or r.get("standard") == ref["standard"])
            and r["end"] == ref["end"]
            and r["value"] is not None
        ]
        if len(hits) != 1:
            errors.append((ref["code"], ref["end"], "missing or duplicate"))
            continue
        r = hits[0]
        extracted += 1
        ok = all(
            str(r[k] or "") == ref[k]
            for k in (
                "sha256",
                "company",
                "filename",
                "page",
                "start",
                "currency",
                "unit",
                "statement",
            )
        )
        # Ignore layout whitespace only. Missing letters still fail.
        ok = ok and "".join(r["label"].split()) == "".join(ref["label"].split())
        expected = Decimal(ref["value"])
        scale = {
            "units": 1,
            "crores": 10**7,
            "millions": 10**6,
            "lakhs": 10**5,
            "thousands": 10**3,
            "billions": 10**9,
        }
        ok = (
            ok
            and Decimal(r["value"]) == expected
            and Decimal(r["normalized"]) == expected * scale[ref["unit"]]
        )
        correct += ok
        if r["status"] == "unreviewed":
            accepted += 1
            false += not ok
        if not ok:
            errors.append((ref["code"], ref["end"], "incorrect"))
    return {
        "accuracy": [correct, extracted],
        "coverage": [extracted, applicable],
        "overall": [correct, applicable],
        "false_acceptance": [false, accepted],
        "excluded": len(refs) - applicable,
        "errors": errors,
    }


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8-sig") as f:
        refs = list(csv.DictReader(f))
    result = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))
    if {r["sha256"] for r in refs} != {result["sha256"]}:
        raise ValueError("Reference is for another document")
    report = score(refs, result["observations"])
    for k, v in report.items():
        print(
            k,
            v,
            round(100 * v[0] / v[1], 2)
            if k not in ("errors", "excluded") and v[1]
            else "",
        )
