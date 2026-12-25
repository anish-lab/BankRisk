"""Block D3 tests: Forecast & Valuation API, RBAC, CSRF, worker execution and parity."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from alembic import command
from backend.app.core.config import Settings
from backend.app.db.session import make_session_factory
from backend.app.main import create_app
from backend.app.services.jobs import Worker
from scripts.run_reference_case import ReferenceCaseConfig, run_reference_case

SECRET = "test-secret-key-for-bankrisk-forecast-api-tests-only"


def _make_app(tmp_path: Path, db_url: str | None = None):
    if db_url is None:
        db_file = tmp_path / "fv_api.sqlite"
        db_url = f"sqlite:///{db_file.as_posix()}"
        engine = create_engine(db_url, connect_args={"check_same_thread": False})
    else:
        engine = create_engine(db_url)
    with engine.begin() as conn:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    settings = Settings(
        database_url=db_url,
        jwt_secret_key=SECRET,
        upload_root=tmp_path / "uploads",
        cookie_secure=False,
    )
    app = create_app(settings=settings, engine=engine)
    return TestClient(app), app, engine


def _csrf(client: TestClient) -> dict[str, str]:
    tok = client.cookies.get("bankrisk_csrf")
    return {"X-CSRF-Token": tok} if tok else {}


def _login(client: TestClient, email: str, password: str = "StrongPass!2026"):
    reg = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert reg.status_code == 201, reg.text
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return reg.json()


def _manual(val, note="API synthetic test"):
    return {"value": str(val), "methodology": note}


def _opening_payload():
    return {
        k: _manual(v)
        for k, v in {
            "revenue": 100,
            "cash": 20,
            "receivables": 0,
            "inventory": 0,
            "fixed_assets": 100,
            "payables": 0,
            "debt": 40,
            "retained_earnings": 20,
            "total_assets": 120,
            "total_liabilities": 40,
            "total_equity": 80,
        }.items()
    }


def _annual_row():
    return {
        k: _manual(v)
        for k, v in {
            "revenue_growth": "0",
            "operating_margin_before_depreciation": "0.30",
            "cost_of_sales_share": "0.40",
            "tax_rate": "0.25",
            "capex_share": "0.10",
            "depreciation_rate": "0.10",
            "receivable_days": 0,
            "inventory_days": 0,
            "payable_days": 0,
            "closing_debt": 40,
            "interest_rate": "0.05",
            "dividend_payout": 0,
        }.items()
    }


def test_forecast_valuation_api_workflow_rbac_csrf_and_parity(tmp_path: Path):
    client, _app, engine = _make_app(tmp_path)
    try:
        # First registered user is admin
        _login(client, "admin@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": "Synthetic API Co", "reporting_currency": "INR"},
            headers=_csrf(client),
        )
        assert co.status_code == 201, co.text
        company_id = co.json()["id"]

        # Create config without CSRF -> blocked 403
        cfg_body = {
            "company_id": company_id,
            "name": "FY2025 Base",
            "scope": "consolidated",
            "standard": "IND AS",
            "currency": "INR",
            "opening_end": "2025-03-31",
            "use_suggestions": False,
            "opening_overrides": _opening_payload(),
            "annual_assumptions": [_annual_row(), _annual_row(), _annual_row()],
            "use_illustrative_scenarios": True,
            "minimum_cash": ["5", "5", "5"],
        }
        assert client.post("/api/v1/forecasts/configs", json=cfg_body).status_code == 403

        # Create config with CSRF -> 201
        r_cfg = client.post(
            "/api/v1/forecasts/configs", json=cfg_body, headers=_csrf(client)
        )
        assert r_cfg.status_code == 201, r_cfg.text
        config_id = r_cfg.json()["id"]

        # Readiness reports complete & disclosures present
        r_ready = client.get(f"/api/v1/forecasts/configs/{config_id}/readiness")
        assert r_ready.status_code == 200
        assert r_ready.json()["complete"] is True
        assert any("cfads_proxy" in d for d in r_ready.json()["disclosures"])

        # Duplicate config name -> 409
        assert (
            client.post(
                "/api/v1/forecasts/configs", json=cfg_body, headers=_csrf(client)
            ).status_code
            == 409
        )

        # Submit forecast run job -> 202
        run_req = {
            "sensitivities": [
                {
                    "scenario_name": "FY2025 Base Base",
                    "axes": [
                        {
                            "assumption": "revenue_growth",
                            "start": "0",
                            "stop": "0.10",
                            "step": "0.05",
                            "year": 1,
                        }
                    ],
                    "outcome": "closing_cash",
                    "year": 1,
                }
            ],
            "idempotency_key": "fc-run-1",
        }
        r_sub = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json=run_req,
            headers=_csrf(client),
        )
        assert r_sub.status_code == 202, r_sub.text
        job_id = r_sub.json()["job_id"]

        # Same idempotency key returns same job; conflicting payload returns 409
        r_dup = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json=run_req,
            headers=_csrf(client),
        )
        assert r_dup.status_code == 202 and r_dup.json()["job_id"] == job_id
        r_conflict = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json={"idempotency_key": "fc-run-1"},
            headers=_csrf(client),
        )
        assert r_conflict.status_code == 409

        # Worker executes forecast_run job atomically
        worker = Worker(make_session_factory(engine), export_root=tmp_path / "worker")
        assert worker.run_once() is True
        job_status = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job_status["status"] == "completed"
        fc_run_id = job_status["result_json"]["forecast_run_id"]

        # Verify statements, scenarios, funding, sensitivity, reconciliation & no local paths
        r_run = client.get(f"/api/v1/forecasts/runs/{fc_run_id}")
        assert r_run.status_code == 200
        assert len(r_run.json()["scenarios"]) == 3
        r_stmt = client.get(f"/api/v1/forecasts/runs/{fc_run_id}/statements")
        assert r_stmt.status_code == 200
        assert "document_path" not in r_stmt.text
        assert "export_path" not in r_stmt.text
        assert Decimal(r_stmt.json()["forecast"]["years"][0]["income_statement"]["revenue"]) == 100
        assert client.get(f"/api/v1/forecasts/runs/{fc_run_id}/funding").status_code == 200
        assert client.get(f"/api/v1/forecasts/runs/{fc_run_id}/sensitivity").json()["sensitivity"] is not None
        assert client.get(f"/api/v1/forecasts/runs/{fc_run_id}/reconciliation").status_code == 200
        assert client.get(f"/api/v1/forecasts/runs/{fc_run_id}/valuation-readiness").status_code == 200

        # Submit valuation job (illustrative DCF + sensitivity; no fabricated bridge)
        val_req = {
            "company_id": company_id,
            "forecast_run_id": fc_run_id,
            "valuation_nature": "illustrative_scenario_based",
            "currency": "INR",
            "wacc": {
                "equity_weight": _manual("0.8"),
                "debt_weight": _manual("0.2"),
                "cost_of_equity": _manual("0.11"),
                "cost_of_debt": _manual("0.08"),
                "tax_rate": _manual("0.25"),
            },
            "terminal": {"terminal_growth": _manual("0.02")},
            "sensitivity_wacc_axis": {"start": "0.08", "stop": "0.10", "step": "0.02"},
            "sensitivity_growth_axis": {"start": "0.02", "stop": "0.04", "step": "0.02"},
            "idempotency_key": "val-run-1",
        }
        r_val_sub = client.post(
            "/api/v1/valuations/runs", json=val_req, headers=_csrf(client)
        )
        assert r_val_sub.status_code == 202, r_val_sub.text
        val_job_id = r_val_sub.json()["job_id"]
        assert worker.run_once() is True
        val_run_id = client.get(f"/api/v1/jobs/{val_job_id}").json()["result_json"]["valuation_run_id"]

        val_data = client.get(f"/api/v1/valuations/runs/{val_run_id}").json()
        assert val_data["enterprise_value"] == "180.99"
        assert val_data["equity_value"] is None
        assert val_data["implied_value_per_share"] is None
        assert val_data["valuation_nature"] == "illustrative_scenario_based"
        assert val_data["wacc"] == "0.1000" or Decimal(val_data["wacc"]) == Decimal("0.10")
        assert len(client.get(f"/api/v1/valuations/runs/{val_run_id}/sensitivity").json()["sensitivity"]["cells"]) == 4

        # Reject currency mismatch and market_calibrated without market snapshot
        bad_val = val_req | {"currency": "USD", "idempotency_key": "val-bad-1"}
        assert client.post("/api/v1/valuations/runs", json=bad_val, headers=_csrf(client)).status_code == 400
        bad_mkt = val_req | {"valuation_nature": "market_calibrated", "idempotency_key": "val-bad-2"}
        assert client.post("/api/v1/valuations/runs", json=bad_mkt, headers=_csrf(client)).status_code == 400

        # Append config v2; verify v1 & run1 stay immutable
        v2_body = {
            "use_suggestions": False,
            "opening_overrides": _opening_payload(),
            "annual_assumptions": [
                _annual_row() | {"revenue_growth": _manual("0.05")},
                _annual_row(),
                _annual_row(),
            ],
            "change_reason": "Revision v2",
        }
        r_v2 = client.post(
            f"/api/v1/forecasts/configs/{config_id}/versions",
            json=v2_body,
            headers=_csrf(client),
        )
        assert r_v2.status_code == 201 and r_v2.json()["version"] == 2
        assert len(client.get(f"/api/v1/forecasts/configs/{config_id}/versions").json()) == 2
        # Original run1 revenue unchanged
        assert Decimal(client.get(f"/api/v1/forecasts/runs/{fc_run_id}/statements").json()["forecast"]["years"][0]["income_statement"]["revenue"]) == 100

        # Cancel pending job before worker claims it
        cancel_sub = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json={"version": 2, "idempotency_key": "fc-cancel-1"},
            headers=_csrf(client),
        )
        c_job_id = cancel_sub.json()["job_id"]
        assert client.post(f"/api/v1/jobs/{c_job_id}/cancel", headers=_csrf(client)).status_code == 200
        assert worker.run_once() is False
        assert client.get(f"/api/v1/jobs/{c_job_id}").json()["status"] == "cancelled"

        # Viewer RBAC: read allowed, mutations blocked 403
        client.post("/api/v1/auth/logout", headers=_csrf(client))
        client.cookies.clear()
        _login(client, "viewer@example.test")
        assert client.get(f"/api/v1/forecasts/runs/{fc_run_id}").status_code == 200
        assert client.get(f"/api/v1/valuations/runs/{val_run_id}").status_code == 200
        assert client.post("/api/v1/forecasts/configs", json=cfg_body, headers=_csrf(client)).status_code == 403
        assert client.post(f"/api/v1/forecasts/configs/{config_id}/versions", json=v2_body, headers=_csrf(client)).status_code == 403
        assert client.post(f"/api/v1/forecasts/configs/{config_id}/runs", json={"idempotency_key": "v-no"}, headers=_csrf(client)).status_code == 403
        assert client.post("/api/v1/valuations/runs", json=val_req, headers=_csrf(client)).status_code == 403

        # OpenAPI includes new forecast & valuation paths
        schema = client.get("/api/v1/openapi.json").json()
        assert "/api/v1/forecasts/configs" in schema["paths"]
        assert "/api/v1/valuations/runs" in schema["paths"]
    finally:
        engine.dispose()


def test_wipro_local_reference_pipeline_parity(tmp_path: Path):
    cfg_path = Path("data/analysis/d1/wipro_indas_fy2025_reference.json")
    if not cfg_path.exists():
        pytest.skip("Local ignored D1 reference config not present")

    ref_cfg = ReferenceCaseConfig.model_validate_json(cfg_path.read_text(encoding="utf-8"))
    direct = run_reference_case(ref_cfg)

    client, _, engine = _make_app(tmp_path)
    try:
        _login(client, "admin@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": ref_cfg.basis.company, "reporting_currency": ref_cfg.basis.currency},
            headers=_csrf(client),
        )
        company_id = co.json()["id"]
        cfg_body = {
            "company_id": company_id,
            "name": ref_cfg.name,
            "scope": ref_cfg.basis.scope,
            "standard": ref_cfg.basis.standard,
            "currency": ref_cfg.basis.currency,
            "opening_end": ref_cfg.opening_end.isoformat(),
            "use_suggestions": False,
            "monetary_quantum": "0.01",
            "opening_overrides": {
                k: {"value": str(v.value), "methodology": v.methodology, "source_reference": v.source_reference}
                for k, v in ref_cfg.opening_overrides.items()
            }
            | {
                k: {"value": v["value"], "methodology": "From local Stage 3A snapshot"}
                for k, v in _wipro_stage3a_opening(ref_cfg).items()
            },
            "annual_assumptions": [
                {
                    k: {"value": str(v.value), "methodology": v.methodology, "source_reference": v.source_reference}
                    for k, v in y.items()
                }
                | {
                    "revenue_growth": {
                        "value": str(
                            Decimal(direct["base_forecast"]["years"][0]["assumptions"]["revenue_growth"]["value"])
                        ),
                        "methodology": "Matched historical suggestion from direct run",
                    }
                }
                for y in ref_cfg.annual_assumptions
            ],
            "use_illustrative_scenarios": True,
            "minimum_cash": [str(v) for v in (ref_cfg.minimum_cash or ())],
        }
        r_cfg = client.post("/api/v1/forecasts/configs", json=cfg_body, headers=_csrf(client))
        assert r_cfg.status_code == 201, r_cfg.text
        cfg_id = r_cfg.json()["id"]
        r_sub = client.post(
            f"/api/v1/forecasts/configs/{cfg_id}/runs",
            json={"idempotency_key": "wipro-parity-fc"},
            headers=_csrf(client),
        )
        worker = Worker(make_session_factory(engine), export_root=tmp_path / "worker")
        assert worker.run_once() is True
        fc_run_id = client.get(f"/api/v1/jobs/{r_sub.json()['job_id']}").json()["result_json"]["forecast_run_id"]
        api_base = client.get(f"/api/v1/forecasts/runs/{fc_run_id}/statements").json()["forecast"]
        for direct_y, api_y in zip(direct["base_forecast"]["years"], api_base["years"], strict=True):
            assert Decimal(api_y["income_statement"]["revenue"]) == Decimal(direct_y["income_statement"]["revenue"])
            assert Decimal(api_y["income_statement"]["net_income"]) == Decimal(direct_y["income_statement"]["net_income"])
            assert Decimal(api_y["balance_sheet"]["cash"]) == Decimal(direct_y["balance_sheet"]["cash"])

        val_req = {
            "company_id": company_id,
            "forecast_run_id": fc_run_id,
            "valuation_nature": "illustrative_scenario_based",
            "currency": ref_cfg.basis.currency,
            "wacc": {k: {"value": str(v.value), "methodology": v.methodology} for k, v in ref_cfg.wacc.items()},
            "terminal": {k: {"value": str(v.value), "methodology": v.methodology} for k, v in ref_cfg.terminal.items()},
            "idempotency_key": "wipro-parity-val",
        }
        r_val = client.post("/api/v1/valuations/runs", json=val_req, headers=_csrf(client))
        assert worker.run_once() is True
        val_id = client.get(f"/api/v1/jobs/{r_val.json()['job_id']}").json()["result_json"]["valuation_run_id"]
        api_val = client.get(f"/api/v1/valuations/runs/{val_id}").json()
        assert Decimal(api_val["enterprise_value"]) == Decimal(direct["illustrative_dcf"]["enterprise_value"])
        assert api_val["equity_value"] is None
    finally:
        engine.dispose()


def _wipro_stage3a_opening(ref_cfg: ReferenceCaseConfig) -> dict[str, dict]:
    from backend.app.analysis.forecast import historical_inputs
    from backend.app.schemas.analysis import PreparedField

    fields = [
        PreparedField.model_validate(r)
        for r in json.loads(Path(ref_cfg.prepared_fields_path).read_text(encoding="utf-8"))
    ]
    hist = historical_inputs(fields, ref_cfg.basis, ref_cfg.opening_end)
    return {k: {"value": str(v.value)} for k, v in hist.opening.items() if k not in ref_cfg.opening_overrides}


def test_live_postgresql_fv_worker_retry_cancel_and_no_partial_publish(tmp_path: Path):
    import os

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from backend.app.db.models import ForecastRun, ProcessingJob, ValuationRun
    from backend.app.services.jobs import JobCancelled, claim_job

    db_url = os.environ.get("TEST_DATABASE_URL")
    if not db_url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")

    client, _, engine = _make_app(tmp_path, db_url=db_url)
    try:
        _login(client, "admin@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": "PG Worker FV Co", "reporting_currency": "INR"},
            headers=_csrf(client),
        )
        company_id = co.json()["id"]
        cfg_body = {
            "company_id": company_id,
            "name": "PG Worker Base",
            "scope": "consolidated",
            "standard": "IND AS",
            "currency": "INR",
            "opening_end": "2025-03-31",
            "use_suggestions": False,
            "opening_overrides": _opening_payload(),
            "annual_assumptions": [_annual_row(), _annual_row(), _annual_row()],
            "use_illustrative_scenarios": True,
        }
        config_id = client.post(
            "/api/v1/forecasts/configs", json=cfg_body, headers=_csrf(client)
        ).json()["id"]

        worker = Worker(make_session_factory(engine), export_root=tmp_path / "worker")

        # 1. Successful execution + idempotent result persistence
        sub1 = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json={"idempotency_key": "pg-fc-ok"},
            headers=_csrf(client),
        )
        assert sub1.status_code == 202
        job1_id = sub1.json()["job_id"]
        assert worker.run_once() is True
        j1 = client.get(f"/api/v1/jobs/{job1_id}").json()
        assert j1["status"] == "completed"
        fc_run_id = j1["result_json"]["forecast_run_id"]
        assert fc_run_id is not None

        # Submit valuation job referencing fc_run_id
        vsub = client.post(
            "/api/v1/valuations/runs",
            json={
                "company_id": company_id,
                "forecast_run_id": fc_run_id,
                "valuation_nature": "illustrative_scenario_based",
                "currency": "INR",
                "wacc": {
                    "equity_weight": _manual("0.8"),
                    "debt_weight": _manual("0.2"),
                    "cost_of_equity": _manual("0.11"),
                    "cost_of_debt": _manual("0.08"),
                    "tax_rate": _manual("0.25"),
                },
                "terminal": {"terminal_growth": _manual("0.02")},
                "idempotency_key": "pg-val-ok",
            },
            headers=_csrf(client),
        )
        assert vsub.status_code == 202
        assert worker.run_once() is True
        vj = client.get(f"/api/v1/jobs/{vsub.json()['job_id']}").json()
        assert vj["status"] == "completed"
        assert vj["result_json"]["valuation_run_id"] is not None

        # 2. Failed execution followed by retry
        with Session(engine) as s:
            before_fc_count = len(s.scalars(select(ForecastRun)).all())
            before_val_count = len(s.scalars(select(ValuationRun)).all())
        bad_sub = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json={"version": 99, "idempotency_key": "pg-fc-fail"},
            headers=_csrf(client),
        )
        bad_id = bad_sub.json()["job_id"]
        assert worker.run_once() is True
        assert client.get(f"/api/v1/jobs/{bad_id}").json()["status"] == "failed"
        retry = client.post(
            f"/api/v1/jobs/{bad_id}/retry", headers=_csrf(client)
        )
        assert retry.status_code == 200
        assert client.get(f"/api/v1/jobs/{bad_id}").json()["status"] == "pending"

        # 3. Running cancellation prevents any partial publication
        cancel_sub = client.post(
            f"/api/v1/forecasts/configs/{config_id}/runs",
            json={"idempotency_key": "pg-fc-cancel-running"},
            headers=_csrf(client),
        )
        c_job_id = cancel_sub.json()["job_id"]
        # Clear bad_id pending so claim_job picks c_job_id
        with Session(engine) as s:
            bad_job = s.get(ProcessingJob, bad_id)
            bad_job.status = "cancelled"
            s.commit()
        claim = claim_job(make_session_factory(engine), lease_seconds=60)
        assert claim is not None and str(claim.job_id) == c_job_id
        assert (
            client.post(f"/api/v1/jobs/{c_job_id}/cancel", headers=_csrf(client)).status_code
            == 200
        )
        with pytest.raises(JobCancelled):
            worker.execute(claim)
        with Session(engine) as s:
            assert len(s.scalars(select(ForecastRun)).all()) == before_fc_count
            assert len(s.scalars(select(ValuationRun)).all()) == before_val_count
    finally:
        engine.dispose()
