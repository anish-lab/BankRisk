"""Read the local Stage 3 corpus and report forecast readiness without inventing inputs."""

import argparse
import json
from datetime import date
from pathlib import Path

from backend.app.analysis.forecast import OPENING, forecast, historical_inputs
from backend.app.analysis.forecast_readiness import readiness
from backend.app.schemas.analysis import PreparedField


def report(root: Path, end: date):
    fields = [
        PreparedField.model_validate(row)
        for row in json.loads(
            (root / "stage3a/prepared_fields.json").read_text(encoding="utf-8")
        )
    ]
    metrics = [
        row
        for path in ("stage3c/ratios.json", "stage3d/working_capital.json")
        for row in json.loads((root / path).read_text(encoding="utf-8"))
    ]
    findings = []
    bases = dict.fromkeys(field.key.basis for field in fields if field.key.end == end)
    for basis in bases:
        inputs = historical_inputs(fields, basis, end)
        model = forecast(inputs, [{}, {}, {}], use_suggestions=True)
        requirements = readiness(inputs, model)
        available_metrics = sorted(
            {
                row["metric_code"]
                for row in metrics
                if row["basis"] == basis.model_dump(mode="json")
                and row["end"] == end.isoformat()
                and row["status"] == "COMPUTED"
                and row["value"] is not None
            }
        )
        findings.append(
            {
                "basis": basis.model_dump(mode="json"),
                "opening_available": sorted(inputs.opening),
                "opening_missing": sorted(OPENING.keys() - inputs.opening.keys()),
                "historical_suggestions": sorted(inputs.suggestions),
                "computed_historical_metrics": available_metrics,
                "forecast_status": [year.status for year in model.years],
                "readiness_requirements": [
                    item.model_dump(mode="json") for item in requirements.requirements
                ],
                "first_year_available": {
                    section: sorted(
                        name
                        for name, value in getattr(model.years[0], section).items()
                        if value is not None
                    )
                    for section in ("income_statement", "balance_sheet", "cash_flow")
                },
            }
        )
    return findings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/analysis"))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 3, 31))
    args = parser.parse_args()
    print(json.dumps(report(args.root, args.end), indent=2))
