"""Worker state and persistence contracts; all inputs here are synthetic."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError
from test_analysis_service import seed
from test_api import _csrf, _make_client, _register_and_login
from test_extraction import make_pdf

from backend.app.db.base import Base
from backend.app.db.models import AnalysisRun, ProcessingJob, User
from backend.app.db.session import make_session_factory
from backend.app.services import jobs
from backend.app.services.analysis import get_snapshot_fields


@pytest.fixture
def queue(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'queue.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory() as db:
        direct = seed(db, tmp_path)
    yield factory, direct
    engine.dispose()


def enqueue(factory, **kwargs):
    with factory.begin() as db:
        user = User(
            email=f"{uuid4()}@example.test", password_hash="fixture", role="analyst"
        )
        db.add(user)
        db.flush()
        job = ProcessingJob(job_type="pipeline", created_by=user.id, **kwargs)
        db.add(job)
        db.flush()
        return job.id


def test_pipeline_parity_and_duplicate_execution(queue):
    factory, direct = queue
    job_id = enqueue(factory)
    worker = jobs.Worker(factory)
    assert worker.run_once()
    assert not worker.run_once()
    with factory() as db:
        job = db.get(ProcessingJob, job_id)
        assert (job.status, job.progress, job.attempt_count) == ("completed", 100, 1)
        run = db.get(AnalysisRun, job.analysis_run_id)
        assert get_snapshot_fields(run) == direct
        assert db.scalar(select(func.count(AnalysisRun.id))) == 1
        assert job.result_json["analysis_run_id"] == str(run.id)


def test_recovery_fences_old_attempt_and_cancels_expired(queue):
    factory, _ = queue
    job_id = enqueue(factory)
    old = jobs.claim_job(factory)
    with factory.begin() as db:
        job = db.get(ProcessingJob, job_id)
        job.lease_expires_at = jobs.now() - timedelta(seconds=1)
    assert jobs.claim_job(factory) is None
    with factory.begin() as db:
        job = db.get(ProcessingJob, job_id)
        assert job.status == "pending"
        job.next_attempt_at = jobs.now()
    new = jobs.claim_job(factory)
    assert old != new
    with factory.begin() as db:
        with pytest.raises(jobs.LeaseLost):
            jobs.owned_job(db, old)
        job = jobs.owned_job(db, new)
        assert job.attempt_count == 2
        job.cancel_requested_at = jobs.now()
        job.lease_expires_at = jobs.now() - timedelta(seconds=1)
    assert jobs.claim_job(factory) is None
    with factory() as db:
        assert db.get(ProcessingJob, job_id).status == "cancelled"


def test_transient_retry_bounded_and_sanitized(queue, monkeypatch):
    factory, _ = queue
    job_id = enqueue(factory, attempt_limit=2)
    worker = jobs.Worker(factory)

    def fail(_):
        raise OperationalError("private statement", {}, Exception("private data"))

    monkeypatch.setattr(worker, "execute", fail)
    assert worker.run_once()
    assert not worker.run_once()
    with factory.begin() as db:
        job = db.get(ProcessingJob, job_id)
        assert job.status == "pending" and job.next_attempt_at is not None
        job.next_attempt_at = jobs.now()
    assert worker.run_once()
    with factory() as db:
        job = db.get(ProcessingJob, job_id)
        assert job.status == "failed" and job.attempt_count == 2
        assert "private" not in job.error_message


def test_cancel_and_rollback_at_analysis_completion(queue, monkeypatch):
    factory, _ = queue
    job_id = enqueue(factory)
    original = jobs.owned_job

    def cancel_before_commit(db, claim, **kw):
        if db.scalar(select(func.count(AnalysisRun.id))):
            raise jobs.JobCancelled()
        return original(db, claim, **kw)

    monkeypatch.setattr(jobs, "owned_job", cancel_before_commit)
    assert jobs.Worker(factory).run_once()
    with factory() as db:
        assert db.scalar(select(func.count(AnalysisRun.id))) == 0
        job = db.get(ProcessingJob, job_id)
        assert job.status == "failed" and job.result_json is None


def test_running_cancel_prevents_execution(queue):
    factory, _ = queue
    job_id = enqueue(factory)
    claim = jobs.claim_job(factory)
    with factory.begin() as db:
        db.get(ProcessingJob, job_id).cancel_requested_at = jobs.now()
    with pytest.raises(jobs.JobCancelled):
        jobs.Worker(factory).execute(claim)


def test_upload_worker_api_idempotency_and_access(tmp_path):
    client, app, engine = _make_client(tmp_path)
    try:
        _register_and_login(client, "worker-admin@example.test")
        headers = _csrf(client)
        company = client.post(
            "/api/v1/companies", json={"legal_name": "Synthetic PDF"}, headers=headers
        ).json()
        source = tmp_path / "original-report.pdf"
        make_pdf(source)
        upload = client.post(
            f"/api/v1/companies/{company['id']}/documents",
            files={"file": (source.name, source.read_bytes(), "application/pdf")},
            headers=headers,
        )
        assert upload.status_code == 201
        body = {
            "job_type": "pipeline",
            "document_id": upload.json()["document"]["id"],
            "idempotency_key": "synthetic",
        }
        response = client.post("/api/v1/jobs", json=body, headers=headers)
        assert response.status_code == 201
        jid = response.json()["id"]
        assert (
            client.post("/api/v1/jobs", json=body, headers=headers).json()["id"] == jid
        )
        assert (
            client.post(
                "/api/v1/jobs", json={**body, "job_type": "extract"}, headers=headers
            ).status_code
            == 409
        )
        assert client.get(f"/api/v1/jobs/{jid}/result").status_code == 409
        worker = jobs.Worker(
            app.state.session_factory, export_root=tmp_path / "exports"
        )
        assert worker.run_once()
        status = client.get(f"/api/v1/jobs/{jid}").json()
        assert status["status"] == "completed", status
        result = client.get(f"/api/v1/jobs/{jid}/result").json()
        from uuid import UUID

        from backend.app.db.models import ExtractionSnapshot

        with app.state.session_factory() as db:
            snap = db.get(ExtractionSnapshot, UUID(result["extraction_snapshot_id"]))
            assert snap.document_json["document_name"] == source.name
            assert all(
                r["source"]["document_name"] == source.name
                for r in snap.document_json["observations"]
            )
        assert (
            client.post(f"/api/v1/jobs/{jid}/retry", headers=headers).status_code == 409
        )
        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
        assert client.get(f"/api/v1/jobs/{jid}/result").status_code == 401
        _register_and_login(client, "worker-viewer@example.test")
        assert client.get(f"/api/v1/jobs/{jid}/result").status_code == 200
        assert (
            client.post(f"/api/v1/jobs/{jid}/retry", headers=_csrf(client)).status_code
            == 403
        )
        assert (
            client.post(f"/api/v1/jobs/{jid}/cancel", headers=_csrf(client)).status_code
            == 403
        )
    finally:
        engine.dispose()


def test_postgresql_concurrent_claims_and_cancellation(tmp_path, monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    schema = f"worker_test_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as db:
        db.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(engine)
        factory = make_session_factory(engine)
        with factory() as db:
            seed(db, tmp_path)
        job_id = enqueue(factory)
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(pool.map(lambda _: jobs.claim_job(factory), range(8)))
        assert [c.job_id for c in claims if c] == [job_id]
        # Complete a real concurrent cancellation during engine execution. The
        # final fence must roll back the run and every result row.
        from backend.app.services import analysis

        claim = next(c for c in claims if c)
        with factory.begin() as db:
            db.get(ProcessingJob, job_id).lease_expires_at = jobs.database_now(
                db
            ) - timedelta(seconds=1)
        assert jobs.claim_job(factory) is None
        with factory.begin() as db:
            db.get(ProcessingJob, job_id).next_attempt_at = jobs.database_now(db)
        calculate = analysis._calculate

        def cancel_during_calculation(*args):
            with factory.begin() as db:
                db.get(ProcessingJob, job_id).cancel_requested_at = jobs.now()
            return calculate(*args)

        monkeypatch.setattr(analysis, "_calculate", cancel_during_calculation)
        assert jobs.Worker(factory).run_once()
        with factory() as db:
            job = db.get(ProcessingJob, job_id)
            assert job.status == "cancelled" and job.attempt_count == 2
            assert job.result_json is None and job.lease_token is None
            assert db.scalar(select(func.count(AnalysisRun.id))) == 0
            with pytest.raises(jobs.LeaseLost):
                jobs.owned_job(db, claim)
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
