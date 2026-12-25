"""Run real HTTP and worker checks using a fresh, disposable PostgreSQL database."""

import argparse
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from backend.app.analysis.preparation import digest
from backend.app.core.config import Settings
from backend.app.db.models import AnalysisRun, AuditEvent, Document, ExtractionSnapshot
from backend.app.extraction import extract
from backend.app.services.analysis import get_snapshot_fields
from backend.app.services.analysis_inputs import load_inputs


@contextmanager
def service(
    args: list[str], env: dict[str, str], logfile: Path
) -> Iterator[subprocess.Popen]:
    with logfile.open("w", encoding="utf-8") as log:
        worker = subprocess.Popen(
            [sys.executable, "-m", *args],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            yield worker
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait(timeout=10)


def expect(response: httpx.Response, status: int = 200) -> dict:
    assert response.status_code == status, (
        response.request.method,
        response.request.url.path,
        response.status_code,
    )
    return response.json()


def wait_job(
    client: httpx.Client,
    job_id: str,
    status: str,
    ready: Callable[[dict], bool] = lambda _: True,
) -> dict:
    until = time.monotonic() + 120
    while time.monotonic() < until:
        job = expect(client.get(f"/jobs/{job_id}"))
        if job["status"] == status and ready(job):
            return job
        if (
            job["status"] in {"completed", "failed", "cancelled"}
            and job["status"] != status
        ):
            raise AssertionError((job_id, status, job["status"], job["error_message"]))
        time.sleep(0.25)
    raise TimeoutError(f"Job did not reach {status}: {job_id}")


def sign_in(client: httpx.Client, role: str) -> dict[str, str]:
    credentials = {
        "email": f"phase3i-{uuid4().hex}@example.test",
        "password": uuid4().hex,
    }
    assert expect(client.post("/auth/register", json=credentials), 201)["role"] == role
    assert expect(client.post("/auth/login", json=credentials))["role"] == role
    assert expect(client.get("/auth/me"))["role"] == role
    return {"X-CSRF-Token": client.cookies["bankrisk_csrf"]}


def verify(report: Path) -> None:
    url = make_url(os.environ["TEST_DATABASE_URL"])
    if url.get_backend_name() != "postgresql" or not (url.database or "").startswith(
        "bankrisk_3i_live_"
    ):
        raise ValueError("Use a fresh PostgreSQL database named bankrisk_3i_live_*")
    if url.database == make_url(Settings().database_url).database:
        raise ValueError(
            "The configured application database cannot be used for this check"
        )

    original_hash = digest(report)
    work = Path("data/phase3i") / url.database
    work.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)
    config = Config("alembic.ini")
    with engine.begin() as connection:
        assert not connection.scalar(
            text("SELECT to_regclass('public.users') IS NOT NULL")
        ), "The live verification database must start empty"
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        command.check(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    env = dict(
        os.environ,
        DATABASE_URL=url.render_as_string(hide_password=False),
        UPLOAD_ROOT=str((work / "uploads").resolve()),
        ENVIRONMENT="development",
        ALLOW_OPEN_REGISTRATION="true",
        API_V1_PREFIX="/api/v1",
        COOKIE_NAME="bankrisk_session",
        CSRF_COOKIE_NAME="bankrisk_csrf",
        COOKIE_SECURE="false",
    )
    with ExitStack() as stack:
        api = stack.enter_context(
            service(
                [
                    "uvicorn",
                    "backend.app.main:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    port,
                ],
                env,
                work / "api.log",
            )
        )
        base = f"http://127.0.0.1:{port}/api/v1"
        admin = stack.enter_context(
            httpx.Client(base_url=base, timeout=30, trust_env=False)
        )
        viewer = stack.enter_context(
            httpx.Client(base_url=base, timeout=30, trust_env=False)
        )
        for _ in range(100):
            try:
                assert expect(admin.get("/health"))["database"] == "connected"
                break
            except httpx.ConnectError:
                assert api.poll() is None, f"API exited; see {work / 'api.log'}"
                time.sleep(0.15)
        else:
            raise TimeoutError("Isolated API failed to start")
        expect(admin.get("/companies"), 401)
        admin_headers = sign_in(admin, "admin")
        viewer_headers = sign_in(viewer, "viewer")
        company = expect(
            admin.post(
                "/companies",
                json={"legal_name": report.parent.name},
                headers=admin_headers,
            ),
            201,
        )
        payload = {
            "job_type": "pipeline",
            "payload_json": {"company_ids": [company["id"]]},
        }

        expect(viewer.post("/jobs", json=payload, headers=viewer_headers), 403)
        expect(admin.post("/jobs", json=payload), 403)
        pending = expect(admin.post("/jobs", json=payload, headers=admin_headers), 201)
        expect(
            viewer.post(f"/jobs/{pending['id']}/cancel", headers=viewer_headers), 403
        )
        assert (
            expect(admin.post(f"/jobs/{pending['id']}/cancel", headers=admin_headers))[
                "status"
            ]
            == "cancelled"
        )
        retry = expect(admin.post("/jobs", json=payload, headers=admin_headers), 201)
        stack.enter_context(service(["backend.app.worker"], env, work / "worker.log"))
        assert wait_job(admin, retry["id"], "failed")["attempt_count"] == 1
        expect(viewer.post(f"/jobs/{retry['id']}/retry", headers=viewer_headers), 403)
        print(
            "Live HTTP: authentication, CSRF, viewer denial, pending cancellation and initial failure passed.",
            flush=True,
        )

        def upload(client: httpx.Client, headers: dict[str, str], status: int) -> dict:
            with report.open("rb") as data:
                return expect(
                    client.post(
                        f"/companies/{company['id']}/documents",
                        files={"file": (report.name, data, "application/pdf")},
                        headers=headers,
                    ),
                    status,
                )

        upload(viewer, viewer_headers, 403)
        document = upload(admin, admin_headers, 201)
        document_id = document["document"]["id"]
        duplicate = upload(admin, admin_headers, 201)
        assert (
            document["created"]
            and duplicate["duplicate_detected"]
            and duplicate["document"]["id"] == document_id
        )

        # Let the worker claim and extract the PDF while its snapshot write is fenced
        # by a real PostgreSQL row lock. NO KEY UPDATE permits the job's FK check.
        with engine.begin() as gate:
            gate.execute(
                text("SELECT id FROM documents WHERE id = :id FOR NO KEY UPDATE"),
                {"id": UUID(document_id)},
            )
            running = expect(
                admin.post(
                    "/jobs",
                    json={**payload, "document_id": document_id},
                    headers=admin_headers,
                ),
                201,
            )
            wait_job(admin, running["id"], "running", lambda job: job["progress"] >= 10)
            expect(
                viewer.post(f"/jobs/{running['id']}/cancel", headers=viewer_headers),
                403,
            )
            cancelled = expect(
                admin.post(f"/jobs/{running['id']}/cancel", headers=admin_headers)
            )
            assert cancelled["status"] == "running" and cancelled["cancel_requested_at"]
        wait_job(admin, running["id"], "cancelled")
        expect(admin.get(f"/jobs/{running['id']}/result"), 409)
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(ExtractionSnapshot)) == 0
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(AnalysisRun)
                    .where(AnalysisRun.status == "completed")
                )
                == 0
            )
            assert db.scalar(select(func.count()).select_from(Document)) == 1
        print(
            "Live worker: running cancellation stopped at the write boundary with no published snapshot or completed analysis.",
            flush=True,
        )

        fresh = expect(
            admin.post(
                "/jobs",
                json={**payload, "document_id": document_id},
                headers=admin_headers,
            ),
            201,
        )
        assert wait_job(admin, fresh["id"], "completed")["progress"] == 100
        result = expect(viewer.get(f"/jobs/{fresh['id']}/result"))
        assert (
            expect(admin.post(f"/jobs/{retry['id']}/retry", headers=admin_headers))[
                "status"
            ]
            == "pending"
        )
        assert wait_job(admin, retry["id"], "completed")["attempt_count"] == 2
        expect(admin.post(f"/jobs/{retry['id']}/retry", headers=admin_headers), 409)
        direct = extract(report, company["legal_name"])["observations"]
        with Session(engine) as db:
            snapshot = db.get(
                ExtractionSnapshot, UUID(result["extraction_snapshot_id"])
            )
            run = db.get(AnalysisRun, UUID(result["analysis_run_id"]))
            actual = snapshot.document_json["observations"]
            assert len(actual) == len(direct) > 0
            for expected, stored in zip(direct, actual, strict=True):
                assert expected == {key: stored[key] for key in expected}
            fields, _, _ = load_inputs(db)
            assert get_snapshot_fields(run) == fields
            audit = {
                (entity_id, action)
                for entity_id, action in db.execute(
                    select(AuditEvent.entity_id, AuditEvent.action).where(
                        AuditEvent.entity_id.in_(
                            [pending["id"], running["id"], retry["id"]]
                        )
                    )
                )
            }
            assert (pending["id"], "job_cancelled") in audit
            assert (running["id"], "job_cancelled") in audit
            assert (retry["id"], "job_retried") in audit
        root = f"/analysis-runs/{result['analysis_run_id']}"
        statements = expect(viewer.get(f"{root}/statements"))["items"]
        evidence = next(
            e
            for item in statements
            for field in item["fields"]
            for e in field["evidence"]
            if e["source"].get("page") and e["document_sha256"] == original_hash
        )
        source = expect(
            viewer.get(
                f"{root}/source-evidence",
                params={"observation_id": evidence["observation_id"]},
            )
        )
        assert any(entry["evidence"] == evidence for entry in source["entries"])
        assert evidence["normalized_value"] is None or isinstance(
            evidence["normalized_value"], str
        )
        ratios = expect(viewer.get(f"{root}/ratios"))["items"]
        # Fresh uploads lack the reviewed presentation and reference context used
        # by the corpus parity check. An ineligible ratio remains explicitly null.
        assert ratios
        metric = next(
            (row for row in ratios if row["result"]["value"] is not None), ratios[0]
        )
        for row in ratios:
            record = row["result"]
            if record["status"] == "COMPUTED":
                assert isinstance(record["value"], str)
            else:
                assert record["value"] is None
        assert metric["result"]["formula"]
        assert (
            expect(viewer.get(f"{root}/calculations/{metric['id']}"))["result"]
            == metric["result"]
        )
        assert digest(report) == original_hash
        unavailable = sum(field.value is None for field in fields.values())
        print(
            f"Fresh upload: {len(actual)} extraction observations and {len(fields)} prepared fields matched exactly ({unavailable} unavailable values retained); duplicate detected; retry succeeded on attempt 2; source and formula traceable; original unchanged.",
            flush=True,
        )
    engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Path to a local annual report PDF")
    verify(parser.parse_args().report)
