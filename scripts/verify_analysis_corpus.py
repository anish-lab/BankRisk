"""Opt-in real-corpus verification on a dedicated disposable PostgreSQL database."""

import argparse
import json
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from alembic import command
from backend.app.analysis.peers import compare_peers
from backend.app.analysis.preparation import digest
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.trends import analyze_trends
from backend.app.analysis.validation import validate
from backend.app.analysis.warnings import detect_warnings
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.core.config import Settings
from backend.app.db.models import AnalysisRun, Company, ExtractionSnapshot
from backend.app.extraction import extract
from backend.app.main import create_app
from backend.app.schemas.analysis import PreparedField
from backend.app.schemas.warnings import load_thresholds
from backend.app.services.analysis import get_snapshot_fields
from backend.app.services.analysis_inputs import load_inputs
from backend.app.services.jobs import Worker
from scripts.import_local_corpus import _load_context, import_directory


def canonical(items):
    return sorted(json.dumps(x, sort_keys=True) for x in items)


def verify_upload(engine, url, path):
    """Exercise a fresh, real document through upload and the entire worker."""
    original_hash = digest(path)
    working = Path("data/worker-verification") / url.database
    app = create_app(
        Settings(
            database_url=url.render_as_string(hide_password=False),
            upload_root=working / "uploads",
            allow_open_registration=True,
        ),
        engine,
    )
    company_name = path.parent.name
    with TestClient(app) as client:
        account = {
            "email": f"upload-{uuid4().hex}@example.test",
            "password": uuid4().hex,
        }
        assert client.post("/api/v1/auth/register", json=account).status_code == 201
        assert client.post("/api/v1/auth/login", json=account).status_code == 200
        headers = {"X-CSRF-Token": client.cookies["bankrisk_csrf"]}
        company = client.post(
            "/api/v1/companies", json={"legal_name": company_name}, headers=headers
        )
        assert company.status_code == 201
        upload = client.post(
            f"/api/v1/companies/{company.json()['id']}/documents",
            files={"file": (path.name, path.read_bytes(), "application/pdf")},
            headers=headers,
        )
        assert upload.status_code == 201
        document_id = upload.json()["document"]["id"]
        submission = client.post(
            "/api/v1/jobs",
            json={"job_type": "pipeline", "document_id": document_id},
            headers=headers,
        )
        assert submission.status_code == 201
        job_id = submission.json()["id"]
        worker = Worker(app.state.session_factory, export_root=working / "exports")
        assert worker.run_once()
        response = client.get(f"/api/v1/jobs/{job_id}/result")
        assert response.status_code == 200, client.get(f"/api/v1/jobs/{job_id}").json()[
            "status"
        ]
        from uuid import UUID

        with app.state.session_factory() as db:
            result = response.json()
            snapshot = db.get(
                ExtractionSnapshot, UUID(result["extraction_snapshot_id"])
            )
            direct = extract(path, company_name)
            # Export metadata adds identity and review information; compare every original extracted attribute.
            actual = snapshot.document_json["observations"]
            assert len(actual) == len(direct["observations"])
            for expected, stored in zip(direct["observations"], actual, strict=True):
                assert expected == {key: stored[key] for key in expected}
            run = db.get(AnalysisRun, UUID(result["analysis_run_id"]))
            fields, _, _ = load_inputs(db)
            assert get_snapshot_fields(run) == fields
            print(
                f"Fresh PDF: {len(actual)} observations, {len(fields)} prepared fields, stages {run.summary_json['stage_counts']}"
            )
        assert digest(path) == original_hash
        print(
            "Fresh PDF verified unchanged; exact extraction and prepared snapshot parity."
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--worker",
        action="store_true",
        help="Submit through the job API and execute the worker",
    )
    parser.add_argument(
        "--extract-report",
        type=Path,
        help="Verify fresh PDF upload in an empty isolated database",
    )
    args = parser.parse_args()
    url = make_url(os.environ["TEST_DATABASE_URL"])
    if (
        url.database == make_url(Settings().database_url).database
        or "test" not in url.database
        and "codex" not in url.database
    ):
        raise ValueError("Use a dedicated isolated test database")
    engine = create_engine(url)
    with engine.begin() as conn:
        assert conn.execute(text("show server_version_num")).scalar().startswith("16")
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    if args.extract_report:
        verify_upload(engine, url, args.extract_report)
        engine.dispose()
        return
    first = import_directory(
        Path("data/processed"), url.render_as_string(hide_password=False)
    )
    repeated = import_directory(
        Path("data/processed"), url.render_as_string(hide_password=False)
    )
    assert first["inputs_unchanged"] and repeated["inputs_unchanged"]
    assert not any(k.endswith("_created") and v for k, v in repeated["counts"].items())
    prepared = [
        PreparedField.model_validate(x)
        for x in json.loads(
            Path("data/analysis/stage3a/prepared_fields.json").read_text(
                encoding="utf8"
            )
        )
    ]
    direct = {f.key: f for f in prepared}
    companies = sorted({k.basis.company for k in direct})
    _, _, contexts = _load_context(Path("data/analysis"), {})
    confirmed = {
        stage: [value for s, value in contexts if s == stage]
        for stage in ("3B", "3C", "3D")
    }
    validation = validate(direct, confirmed["3B"])
    ratios = compute_ratios(direct, validation, confirmed["3C"])
    wc = analyze_working_capital(direct, validation, confirmed["3D"])
    trends = analyze_trends(direct, ratios, wc)
    warnings = detect_warnings(
        validations=validation,
        ratios=ratios,
        wc_results=wc,
        trends=trends,
        thresholds=load_thresholds(),
    )
    peers = compare_peers(
        companies=tuple(companies),
        period_end=date(2025, 3, 31),
        ratios=ratios,
        wc_results=wc,
        trends=trends,
    )
    config = Settings(
        database_url=url.render_as_string(hide_password=False),
        environment="development",
        allow_open_registration=True,
        cookie_secure=False,
    )
    app = create_app(config, engine)
    with TestClient(app) as client:
        account = {
            "email": f"corpus-{uuid4().hex}@example.test",
            "password": uuid4().hex,
        }
        assert client.post("/api/v1/auth/register", json=account).status_code == 201
        assert client.post("/api/v1/auth/login", json=account).status_code == 200
        with app.state.session_factory() as db:
            ids = [
                str(c.id)
                for c in db.scalars(
                    select(Company).where(Company.legal_name.in_(companies))
                )
            ]
        parameters = {"company_ids": ids, "peer_period_end": "2025-03-31"}
        headers = {"X-CSRF-Token": client.cookies["bankrisk_csrf"]}
        if args.worker:
            response = client.post(
                "/api/v1/jobs",
                json={"job_type": "pipeline", "payload_json": parameters},
                headers=headers,
            )
            assert response.status_code == 201, response.status_code
            job_id = response.json()["id"]
            assert Worker(app.state.session_factory).run_once()
            result = client.get(f"/api/v1/jobs/{job_id}/result")
            assert result.status_code == 200, client.get(
                f"/api/v1/jobs/{job_id}"
            ).json()["status"]
            run_id = result.json()["analysis_run_id"]
        else:
            response = client.post(
                "/api/v1/analysis-runs", json=parameters, headers=headers
            )
            assert response.status_code == 201, response.status_code
            run_id = response.json()["id"]
        with app.state.session_factory() as db:
            from uuid import UUID

            assert get_snapshot_fields(db.get(AnalysisRun, UUID(run_id))) == direct
        print("3A independent snapshot parity:", len(direct))
        groups = {
            "validations": validation,
            "ratios": ratios,
            "working-capital": [r for r in wc if r.group == "working_capital"],
            "cash-flow": [r for r in wc if r.group == "cash_flow"],
            "trends": [
                *trends.series,
                *trends.yoy_changes,
                *trends.cagrs,
                *trends.profit_vs_cash,
                *trends.consistency_issues,
            ],
            "financial-risk-warnings": [
                r for r in warnings.warnings if r.signal_kind == "financial_risk"
            ],
            "data-quality-warnings": [
                r for r in warnings.warnings if r.signal_kind == "data_quality"
            ],
            "peer-comparisons": peers.comparisons,
        }
        for endpoint, expected in groups.items():
            actual = []
            while True:
                page = client.get(
                    f"/api/v1/analysis-runs/{run_id}/{endpoint}",
                    params={"limit": 100, "offset": len(actual)},
                )
                assert page.status_code == 200, (endpoint, page.status_code)
                payload = page.json()
                actual.extend(item["result"] for item in payload["items"])
                if len(actual) >= payload["total"]:
                    break
                assert payload["items"]
            assert canonical(actual) == canonical(
                r.model_dump(mode="json") for r in expected
            ), endpoint
            print(endpoint, len(actual), "matched")
    print("All seven engines matched; imports idempotent, originals unchanged.")
    engine.dispose()


if __name__ == "__main__":
    main()
