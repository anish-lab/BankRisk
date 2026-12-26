"""Authenticated Phase 5 API, direct parity and PostgreSQL job lifecycle."""

import os
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_advisory_persistence import _forecast_run, _source_credit, benchmark
from test_credit_api import _csrf, _make_app
from test_deal_structuring import ORIGIN
from test_deal_structuring import request as deal_request

from backend.app.core.security import hash_password
from backend.app.db.advisory_repository import load_advisory_result
from backend.app.db.models import AdvisoryRun, AuditEvent, Company, ProcessingJob, User
from backend.app.db.session import make_session_factory
from backend.app.services import jobs as job_service
from backend.app.services.advisory import public_advisory
from backend.app.services.jobs import LeaseLost, Worker, claim_job, database_now

ADVISORY = "/api/v1/advisory"
JOBS = "/api/v1/jobs"
PASSWORD = "Strong-fixture-password!2026"


def login(app, email):
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return client


def setup(tmp_path, live=False):
    url = os.environ.get("TEST_DATABASE_URL") if live else None
    if live and not url:
        pytest.skip("TEST_DATABASE_URL not set for isolated PostgreSQL integration")
    _, app, engine = _make_app(tmp_path, url)
    emails = {
        role: f"{role}-{uuid4().hex}@example.test"
        for role in ("admin", "analyst", "viewer", "other")
    }
    with Session(engine) as db:
        company = db.scalar(select(Company).where(Company.legal_name == "Synthetic"))
        if company is None:
            company = Company(legal_name="Synthetic", reporting_currency="INR")
            db.add(company)
        for role, email in emails.items():
            db.add(
                User(
                    email=email,
                    password_hash=hash_password(PASSWORD),
                    role="analyst" if role == "other" else role,
                )
            )
        db.flush()
        company_id = str(company.id)
        db.commit()
    clients = {role: login(app, email) for role, email in emails.items()}
    return app, engine, clients, company_id


def config_body(company_id, kind, inputs, **changes):
    return {
        "company_id": company_id,
        "name": f"{kind}-{uuid4().hex[:10]}",
        "scope": "consolidated",
        "standard": "IND AS",
        "currency": "INR",
        "amount_unit": "synthetic units",
        "period_end": ORIGIN.isoformat(),
        "configuration": {
            "advisory_type": kind,
            "inputs": inputs.model_dump(mode="json"),
        },
    } | changes


def create(client, company_id, kind, inputs, **changes):
    response = client.post(
        f"{ADVISORY}/configs",
        json=config_body(company_id, kind, inputs, **changes),
        headers=_csrf(client),
    )
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, config_id, **options):
    result = client.post(
        f"{ADVISORY}/configs/{config_id}/runs", json=options, headers=_csrf(client)
    )
    assert result.status_code == 202, result.text
    return result.json()


def test_configuration_validation_roles_redaction_and_openapi(tmp_path):
    app, engine, clients, company = setup(tmp_path)
    analyst, viewer = clients["analyst"], clients["viewer"]
    inputs, _ = benchmark("deal_structuring")
    try:
        body = config_body(company, "deal_structuring", inputs)
        assert TestClient(app).get(f"{ADVISORY}/configs").status_code == 401
        assert (
            analyst.post(f"{ADVISORY}/configs", json=body).json()["error"]["code"]
            == "csrf_failed"
        )
        assert (
            viewer.post(
                f"{ADVISORY}/configs", json=body, headers=_csrf(viewer)
            ).status_code
            == 403
        )
        for field, value in (
            ("evaluation_limit", 1001),
            ("grid", {"principal": {"start": "bad"}}),
            ("monetary_quantum", 0.01),
        ):
            invalid = config_body(company, "deal_structuring", inputs)
            invalid["configuration"]["inputs"][field] = value
            response = analyst.post(
                f"{ADVISORY}/configs", json=invalid, headers=_csrf(analyst)
            )
            assert response.status_code == 422, response.text
        invalid_range = config_body(company, "deal_structuring", inputs)
        invalid_range["configuration"]["inputs"]["grid"]["principal"] = {
            "start": "1",
            "stop": "2",
            "step": ".3",
        }
        assert (
            analyst.post(
                f"{ADVISORY}/configs", json=invalid_range, headers=_csrf(analyst)
            ).status_code
            == 422
        )
        invalid_type = config_body(company, "deal_structuring", inputs)
        invalid_type["configuration"]["advisory_type"] = "corporate_financing"
        assert (
            analyst.post(
                f"{ADVISORY}/configs", json=invalid_type, headers=_csrf(analyst)
            ).status_code
            == 422
        )
        bad_units = config_body(
            company, "deal_structuring", inputs, amount_unit="millions"
        )
        assert (
            analyst.post(
                f"{ADVISORY}/configs", json=bad_units, headers=_csrf(analyst)
            ).status_code
            == 400
        )
        assert (
            analyst.post(
                f"{ADVISORY}/configs",
                json=body | {"currency": "USD"},
                headers=_csrf(analyst),
            ).status_code
            == 400
        )

        changed = inputs.model_copy(
            update={"unresolved_inputs": ("File at C:/Private/not-for-api.xlsx",)}
        )
        redaction_body = config_body(company, "deal_structuring", changed)
        serialized = redaction_body["configuration"]["inputs"]
        serialized["existing_debt"]["principal_repayments"]["2026-03-31"] = {
            "value": "0",
            "source": "observed",
            "status": "validated",
            "methodology": "Source testing",
            "evidence": [
                {
                    "key": {
                        "basis": inputs.scenarios[0].forecast.basis.model_dump(
                            mode="json"
                        ),
                        "statement": "balance_sheet",
                        "code": "total_liabilities",
                        "end": ORIGIN.isoformat(),
                    },
                    "status": "provisional",
                    "value": "0",
                    "evidence": [
                        {
                            "observation_id": "synthetic-evidence",
                            "document_path": "C:/Private/original-report.pdf",
                            "document_sha256": "a" * 64,
                            "export_path": "/private/extracted.json",
                            "export_sha256": "b" * 64,
                            "source": {
                                "format": "pdf",
                                "document_name": "fixture.pdf",
                                "page": 2,
                            },
                            "original_label": "Test obligations",
                            "raw_text": "Never expose this text",
                            "extraction_status": "unreviewed",
                            "origin": "extracted",
                            "source_check": "matched",
                        }
                    ],
                }
            ],
        }
        save = analyst.post(
            f"{ADVISORY}/configs", json=redaction_body, headers=_csrf(analyst)
        )
        assert save.status_code == 201, save.text
        header = save.json()
        key = header["id"]
        assert "not-for-api" not in str(header)
        assert "synthetic-evidence" in str(header) and "fixture.pdf" in str(header)
        assert all(
            text not in str(header)
            for text in ("original-report", "extracted.json", "Never expose")
        )
        assert public_advisory(
            {
                "document_path": "/private/report.pdf",
                "raw_text": "private",
                "observation_id": "a",
            }
        ) == {"observation_id": "a"}
        read = viewer.get(f"{ADVISORY}/configs/{key}/readiness").json()
        assert read["eligible_for_execution"] and not read["material_inputs_complete"]
        assert read["issues"][0]["code"] == "unresolved_evidence"
        assert "not-for-api" not in str(read)
        assert (
            viewer.post(
                f"{ADVISORY}/configs/{key}/runs", json={}, headers=_csrf(viewer)
            ).status_code
            == 403
        )
        assert (
            analyst.post(
                f"{ADVISORY}/configs/{key}/runs",
                json={"result": {}},
                headers=_csrf(analyst),
            ).status_code
            == 422
        )
        assert viewer.get(f"{ADVISORY}/configs/{key}/versions/1").status_code == 200

        schema = analyst.get("/api/v1/openapi.json").json()
        root = schema["paths"][f"{ADVISORY}/configs"]
        assert root["post"]["security"] == [{"SessionCookie": [], "CSRFHeader": []}]
        assert root["get"]["security"] == [{"SessionCookie": []}]
        components = schema["components"]["schemas"]
        definition = components["AdvisoryConfigCreate"]["properties"]["configuration"]
        assert definition["discriminator"]["propertyName"] == "advisory_type"
        assert set(definition["discriminator"]["mapping"]) == {
            "deal_structuring",
            "counterfactual_credit",
            "corporate_financing",
        }
        detail = schema["paths"][f"{ADVISORY}/runs/{{run_id}}/candidates/{{ordinal}}"][
            "get"
        ]
        assert (
            detail["responses"]["200"]["content"]["application/json"]["schema"][
                "discriminator"
            ]["propertyName"]
            == "advisory_type"
        )
        assert (
            components["AdvisoryCandidateSummary"]["properties"]["bank_raroc"]["anyOf"][
                0
            ]["type"]
            == "string"
        )
    finally:
        engine.dispose()


def test_snapshot_compatibility_and_immutable_version_pin(tmp_path):
    _, engine, clients, company = setup(tmp_path)
    analyst, other = clients["analyst"], clients["other"]
    inputs = deal_request().model_copy(update={"amount_unit": "units"})
    try:
        with Session(engine) as db:
            forecast_id = _forecast_run(db, UUID(company), inputs)
            credit_id = _source_credit(
                db, UUID(company), scale="millions", forecast_run_id=forecast_id
            )
            db.commit()
        foreign = analyst.post(
            f"{ADVISORY}/configs",
            json=config_body(
                company,
                "deal_structuring",
                inputs,
                amount_unit="units",
                sources={"credit_run_id": str(credit_id)},
            ),
            headers=_csrf(analyst),
        )
        assert (
            foreign.status_code == 400
            and foreign.json()["error"]["code"] == "bad_request"
        )
        header = create(
            analyst,
            company,
            "deal_structuring",
            inputs,
            amount_unit="units",
            sources={"forecast_run_id": str(forecast_id)},
        )
        key = header["id"]
        old = submit(analyst, key, idempotency_key="pinned")
        altered = inputs.model_copy(update={"evaluation_limit": 2})
        append = analyst.post(
            f"{ADVISORY}/configs/{key}/versions",
            headers=_csrf(analyst),
            json={
                "configuration": {
                    "advisory_type": "deal_structuring",
                    "inputs": altered.model_dump(mode="json"),
                },
                "change_reason": "Bounded follow-up",
            },
        )
        assert append.status_code == 201, append.text
        assert append.json()["config_sha256"] != old["config_sha256"]
        assert submit(analyst, key, idempotency_key="pinned")["job_id"] == old["job_id"]
        assert (
            analyst.post(
                f"{ADVISORY}/configs/{key}/runs",
                json={"version": 2, "idempotency_key": "pinned"},
                headers=_csrf(analyst),
            ).status_code
            == 409
        )
        own = submit(other, key, idempotency_key="pinned")
        assert own["job_id"] != old["job_id"] and own["version"] == 2
        assert other.get(f"{JOBS}/{old['job_id']}").status_code == 404
        assert (
            other.post(
                f"{JOBS}/{old['job_id']}/cancel", headers=_csrf(other)
            ).status_code
            == 404
        )
        assert old["job_id"] not in {
            job["id"] for job in other.get(JOBS).json()["items"]
        }
        assert clients["admin"].get(f"{JOBS}/{old['job_id']}").status_code == 200
        worker = Worker(make_session_factory(engine))
        assert worker.run_once()
        first_status = analyst.get(f"{JOBS}/{old['job_id']}").json()
        assert first_status["status"] == "completed", first_status
        result = analyst.get(f"{JOBS}/{old['job_id']}/result").json()
        run = analyst.get(f"{ADVISORY}/runs/{result['advisory_run_id']}").json()
        assert run["version"] == 1 and run["evaluated"] == 6
        assert run["sources"]["forecast"]["id"] == str(forecast_id)
        assert (
            analyst.get(f"{ADVISORY}/configs/{key}/versions?limit=1").json()["items"][
                0
            ]["version"]
            == 2
        )
        assert (
            analyst.get(f"{ADVISORY}/configs/{key}/versions/1").json()["config_sha256"]
            == old["config_sha256"]
        )
    finally:
        engine.dispose()


def test_all_three_engines_live_postgresql_worker_api_parity(tmp_path):
    _, engine, clients, company = setup(tmp_path, live=True)
    analyst, viewer = clients["analyst"], clients["viewer"]
    worker = Worker(make_session_factory(engine))
    try:
        for kind in (
            "deal_structuring",
            "counterfactual_credit",
            "corporate_financing",
        ):
            inputs, direct = benchmark(kind)
            header = create(analyst, company, kind, inputs)
            accepted = submit(analyst, header["id"], version=1)
            assert worker.run_once()
            job = analyst.get(f"{JOBS}/{accepted['job_id']}").json()
            assert job["status"] == "completed", job
            run_id = job["result_json"]["advisory_run_id"]
            with Session(engine) as db:
                assert load_advisory_result(db, UUID(run_id)) == direct
            root = f"{ADVISORY}/runs/{run_id}"
            response = viewer.get(root)
            assert response.status_code == 200, response.text
            assert response.json()["evaluated"] == direct.evaluated
            amount = response.json()["maximum_feasible_net_funding"]
            assert isinstance(amount, str) and Decimal(amount) == Decimal(120)
            assert response.json()["disclosures"]
            rows = viewer.get(
                f"{root}/candidates", params={"feasibility": "feasible", "limit": 1}
            ).json()
            assert rows["total"] >= 1 and len(rows["items"]) == 1
            assert "result" not in rows["items"][0]
            ordinal = rows["items"][0]["ordinal"]
            candidate = viewer.get(f"{root}/candidates/{ordinal}")
            assert candidate.status_code == 200, candidate.text
            expected = (
                direct.deal_alternatives[ordinal - 1]
                if kind == "counterfactual_credit"
                else direct.candidates[ordinal - 1]
            )
            assert candidate.json()["result"] == public_advisory(
                expected.model_dump(mode="json")
            )
            assert viewer.get(f"{root}/frontier").json()["candidate_ordinals"]
            assert viewer.get(f"{root}/alternatives").json()["total"] >= 1
            assert (
                viewer.get(f"{root}/diagnostics").json()["evaluated"]
                == direct.evaluated
            )
            assert (
                viewer.get(f"{root}/evidence").json()["id"]
                == accepted["config_version_id"]
            )
            assert (
                viewer.get(
                    f"{ADVISORY}/runs",
                    params={"advisory_type": kind, "feasibility": "feasible"},
                ).json()["total"]
                >= 1
            )
            if kind == "deal_structuring":
                second = viewer.get(
                    f"{root}/candidates",
                    params={"feasibility": "feasible", "limit": 1, "offset": 1},
                ).json()
                assert second["items"][0]["ordinal"] != ordinal
    finally:
        engine.dispose()


def test_live_postgresql_cancel_retry_and_stale_lease_rollback(tmp_path, monkeypatch):
    _, engine, clients, company = setup(tmp_path, live=True)
    analyst = clients["analyst"]
    worker = Worker(make_session_factory(engine))
    original_run = job_service.run_advisory
    original_persist = job_service.persist_advisory_run
    inputs = deal_request()
    try:
        config = create(analyst, company, "deal_structuring", inputs)["id"]
        pending = submit(analyst, config)["job_id"]
        canceled = analyst.post(f"{JOBS}/{pending}/cancel", headers=_csrf(analyst))
        assert canceled.json()["status"] == "cancelled"
        assert worker.run_once() is False

        running = submit(analyst, config)["job_id"]

        def cancel_at_boundary(request, *, progress):
            def cancellation(done, total):
                if done == 1:
                    response = analyst.post(
                        f"{JOBS}/{running}/cancel", headers=_csrf(analyst)
                    )
                    assert response.status_code == 200
                progress(done, total)

            return original_run(request, progress=cancellation)

        with monkeypatch.context() as patch:
            patch.setattr(job_service, "run_advisory", cancel_at_boundary)
            assert worker.run_once()
        assert analyst.get(f"{JOBS}/{running}").json()["status"] == "cancelled"

        failure = submit(analyst, config)["job_id"]

        def failed_engine(*args, **kwargs):
            raise ValueError("private detail C:/Private/forbidden.xslx")

        with monkeypatch.context() as patch:
            patch.setattr(job_service, "run_advisory", failed_engine)
            assert worker.run_once()
        failed = analyst.get(f"{JOBS}/{failure}").json()
        assert failed["status"] == "failed" and "forbidden" not in str(failed)
        assert (
            analyst.post(f"{JOBS}/{failure}/retry", headers=_csrf(analyst)).json()[
                "status"
            ]
            == "pending"
        )
        assert worker.run_once()
        assert analyst.get(f"{JOBS}/{failure}").json()["status"] == "completed"

        stale_id = submit(analyst, config)["job_id"]
        # Use a separate version so a raced publish would be a distinct result.
        other = create(
            analyst,
            company,
            "deal_structuring",
            inputs.model_copy(update={"evaluation_limit": 2}),
        )["id"]
        analyst.post(f"{JOBS}/{stale_id}/cancel", headers=_csrf(analyst))
        stale = submit(analyst, other)
        claim = claim_job(worker.factory)
        assert claim.job_id == UUID(stale["job_id"])

        def expire_at_publication(db, **kwargs):
            run, created = original_persist(db, **kwargs)
            assert created
            db.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == claim.job_id)
                .values(
                    lease_expires_at=database_now(db) - timedelta(seconds=1),
                )
            )
            return run, created

        with monkeypatch.context() as patch:
            patch.setattr(job_service, "persist_advisory_run", expire_at_publication)
            with pytest.raises(LeaseLost):
                worker.execute(claim)
        with Session(engine) as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(AdvisoryRun)
                    .where(
                        AdvisoryRun.config_version_id
                        == UUID(stale["config_version_id"]),
                    )
                )
                == 0
            )
            assert not any(
                event.after_json.get("config_version_id") == stale["config_version_id"]
                for event in db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.action == "advisory_run_persisted"
                    )
                )
            )
            db.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == claim.job_id)
                .values(
                    lease_expires_at=database_now(db) - timedelta(seconds=1),
                )
            )
            db.commit()
        # The queue recovers the expired attempt, then a fresh token can publish.
        assert worker.run_once() is False
        with Session(engine) as db:
            db.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == claim.job_id)
                .values(next_attempt_at=None)
            )
            db.commit()
        assert worker.run_once()
        assert analyst.get(f"{JOBS}/{stale['job_id']}").json()["status"] == "completed"
    finally:
        engine.dispose()
