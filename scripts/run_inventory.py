"""Batch processing with explicit analyst-provided company names."""

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from scripts.extract_report import export


def run(pair):
    path, company = pair
    export(path, company)


if __name__ == "__main__":
    import sys

    jobs = []
    for item in sys.argv[1:]:
        folder, company = item.split("=", 1)
        jobs.extend((p, company) for p in sorted(Path(folder).glob("*.pdf")))
    with ProcessPoolExecutor(max_workers=3) as pool:
        list(pool.map(run, jobs))
