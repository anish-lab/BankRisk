"""Read-only inventory. Collect header evidence, never infer dates from filenames."""

import hashlib
import json
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf as pdf

ROOT = Path("data/raw")
OUT = Path("data/processed/inventory/document_inventory.json")
HEAD = re.compile(
    r"(?:consolidated|standalone)\s+(?:balance sheets?|statements? of (?:financial position|profit|cash flows?)|cash flow statements?)",
    re.IGNORECASE,
)
DATE = re.compile(
    r"(?:31(?:st)?\s+march|march\s+31(?:st)?)[, ]+\s*20\d\d", re.IGNORECASE
)


def inspect(path):
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    with pdf.open(path) as doc:
        result = {
            "path": path.as_posix(),
            "sha256": digest,
            "size": path.stat().st_size,
            "pages": len(doc),
            "title": doc.metadata.get("title"),
            "sparse": [],
            "evidence": [],
        }
        for p in doc:
            text = " ".join(p.get_text().split())
            if len(text) < 60:
                result["sparse"].append(p.number + 1)
            if not p.number:
                result["cover"] = text[:150]
            matches = list(HEAD.finditer(text))
            if not matches:
                continue
            dates = list(dict.fromkeys(DATE.findall(text)))
            result["evidence"].append(
                {
                    "page": p.number + 1,
                    "heading": matches[0][0],
                    "dates": dates[:4],
                    "years": list(
                        dict.fromkeys(re.findall(r"\b20[12]\d\b", text[:450]))
                    )[:4],
                    "table": bool(
                        re.search(
                            r"total assets|total equity|total non.current assets|revenue from operations|profit before tax",
                            text,
                            re.IGNORECASE,
                        )
                    ),
                    "audit": "audit" in text.lower(),
                }
            )
        return result


if __name__ == "__main__":
    with ProcessPoolExecutor(max_workers=4) as pool:
        items = list(pool.map(inspect, sorted(ROOT.glob("*/*.pdf"))))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(items, indent=2), encoding="utf8")
    for r in items:
        print(
            r["path"],
            r["pages"],
            r["sha256"][:8],
            len(r["sparse"]),
            [
                (x["page"], x["years"])
                for x in r["evidence"]
                if x["table"] and "consolidated balance" in x["heading"].lower()
            ][:3],
        )
