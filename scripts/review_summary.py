"""Compare local PDF outputs with an optional previous snapshot by source ID."""

import csv
import json
from collections import Counter
from pathlib import Path

from scripts.benchmark_extraction import score


def summarize(documents):
    groups = Counter()
    results = {}
    for doc in documents:
        source = Path(doc["path"])
        if source.suffix.lower() != ".pdf":
            continue
        rows = doc["observations"]
        groups.update(r.get("review_group", r["status"]) for r in rows)
        ref = (
            Path("data/reference")
            / source.parent.name
            / source.stem
            / "reference_figures.csv"
        )
        if not ref.exists():
            continue
        with ref.open(encoding="utf-8-sig") as stream:
            refs = list(csv.DictReader(stream))
        if {r["sha256"] for r in refs} != {doc["sha256"]}:
            raise ValueError(f"Source changed for {ref}")
        results[doc["path"]] = score(refs, rows)
    totals = {
        k: [sum(r[k][i] for r in results.values()) for i in (0, 1)]
        for k in ("accuracy", "coverage", "overall", "false_acceptance")
    }
    return {"groups": groups, "scores": results, "totals": totals}


if __name__ == "__main__":
    root = Path("data/processed")
    docs = [
        json.loads(p.read_text(encoding="utf8"))
        for p in root.glob("*/*/*/statements.json")
    ]
    summary = {"current": summarize(docs)}
    snapshot = root / "baseline_m2.json"
    if snapshot.exists():
        old = json.loads(snapshot.read_text(encoding="utf8"))
        summary["previous"] = summarize(old)
        groups = {
            (d["sha256"], r["id"]): r["review_group"]
            for d in docs
            for r in d["observations"]
        }
        summary["previous_review_destinations"] = Counter(
            groups.get((d["sha256"], r["id"]), "missing")
            for d in old
            for r in d["observations"]
            if r["issues"]
        )
    (root / "review_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf8"
    )
    for k, v in summary.items():
        print(k, v.get("totals", v))
