"""Phase 6 D2 tests: Portfolio Risk API, ownership privacy, worker lifecycle & parity."""

import json
import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_forecast import inputs as shared_forecast_inputs
from test_portfolio_optimization import benchmark_policies, offer, optimization
from test_portfolio_persistence import (
    _borrower_scenario,
    _forecast_rows,
    risk_portfolio,
)
from test_portfolio_risk import USD, credit, limit, loan, priced, request
from test_portfolio_stress import custom, point

from alembic import command
from backend.app.analysis.portfolio_optimization import (
    OptimizationOptions,
    OptimizationRequest,
    ScopedPolicy,
    optimize_portfolio,
)
from backend.app.analysis.portfolio_risk import (
    MonetaryBasis,
    PortfolioRequest,
    analyze_portfolio,
)
from backend.app.analysis.portfolio_stress import (
    StressOptions,
    StressRequest,
    compare_stress,
)
from backend.app.core.config import Settings
from backend.app.db.models import PortfolioRun, ProcessingJob, User
from backend.app.db.portfolio_repository import BorrowerBinding
from backend.app.db.repository import get_or_create_company
from backend.app.db.session import make_session_factory
from backend.app.main import create_app
from backend.app.services.jobs import JobCancelled, LeaseLost, Worker, claim_job

D = Decimal
INR = MonetaryBasis(currency="INR", scale="units")
SECRET = "test-secret-key-for-bankrisk-portfolio-api-tests-only"
inputs = shared_forecast_inputs


def _make_app(tmp_path: Path, db_url: str | None = None):
    if db_url is None:
        db_file = tmp_path / "portfolio_api.sqlite"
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
    reg = client.post(
        "/api/v1/auth/register", json={"email": email, "password": password}
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200, login.text
    return reg.json()


def _promote(engine, email: str, role: str):
    with Session(engine) as s:
        u = s.scalar(select(User).where(User.email == email))
        assert u is not None
        u.role = role
        s.commit()
        return u.id


def _assert_no_private_evidence(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k.lower().replace("-", "_") not in {
                "document_path",
                "export_path",
                "storage_path",
                "api_key",
                "database_url",
                "password_hash",
            }
            _assert_no_private_evidence(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_private_evidence(item)


def test_portfolio_api_lifecycle_privacy_rbac_limits_and_parity(
    tmp_path: Path, inputs
):
    # The parity fixture asserts that unrelated accounts see an empty job queue.
    # Its optional PostgreSQL database is separate from the shared regression database.
    client, app, engine = _make_app(tmp_path, os.environ.get("BANKRISK_PORTFOLIO_TEST_DATABASE_URL"))
    worker = Worker(make_session_factory(engine), export_root=tmp_path / "exports")
    try:
        # OpenAPI exposes versioned portfolio endpoints
        schema = client.get("/api/v1/openapi.json").json()
        assert "/api/v1/portfolios/configs" in schema["paths"]
        assert "/api/v1/portfolios/configs/{config_id}/runs" in schema["paths"]
        assert "/api/v1/portfolios/configs/{config_id}/runs/{run_id}/pareto" in schema["paths"]

        # Create admin, owner analyst, second analyst, and viewer
        _login(client, "portfolio-parity-admin@example.test")
        _promote(engine, "portfolio-parity-admin@example.test", "admin")
        owner_client = TestClient(app)
        _login(owner_client, "portfolio-parity-owner@example.test")
        _promote(engine, "portfolio-parity-owner@example.test", "analyst")

        other_client = TestClient(app)
        _login(other_client, "portfolio-parity-other@example.test")
        _promote(engine, "portfolio-parity-other@example.test", "analyst")

        viewer_client = TestClient(app)
        _login(viewer_client, "portfolio-parity-viewer@example.test")

        # 1) Assessment parity (EAD 1000, HHI 0.30, EL 7) + private evidence redaction
        base = risk_portfolio()
        create_body = {
            "name": "Owner Risk Portfolio data/secret/report.pdf",
            "request": base.model_dump(mode="json"),
            "reporting_basis": USD.model_dump(mode="json"),
            "change_reason": "Initial assessment",
        }
        # CSRF enforced
        assert owner_client.post("/api/v1/portfolios/configs", json=create_body).status_code == 403
        # Viewer cannot create
        assert (
            viewer_client.post(
                "/api/v1/portfolios/configs",
                json=create_body,
                headers=_csrf(viewer_client),
            ).status_code
            == 403
        )
        # 8 MiB payload limit enforced with 413
        oversized = create_body | {"name": "x" * (8 * 1024 * 1024 + 64)}
        assert (
            owner_client.post(
                "/api/v1/portfolios/configs",
                json=oversized,
                headers=_csrf(owner_client),
            ).status_code
            == 413
        )

        r_cfg = owner_client.post(
            "/api/v1/portfolios/configs", json=create_body, headers=_csrf(owner_client)
        )
        assert r_cfg.status_code == 201, r_cfg.text
        cfg_id = r_cfg.json()["id"]
        assert "[redacted" in r_cfg.json()["name"]
        assert owner_client.get("/api/v1/portfolios/configs").json()["total"] == 1

        # Ownership isolation: other analyst & viewer get 404 / empty list; admin sees all
        assert other_client.get("/api/v1/portfolios/configs").json()["total"] == 0
        assert other_client.get(f"/api/v1/portfolios/configs/{cfg_id}").status_code == 404
        assert viewer_client.get(f"/api/v1/portfolios/configs/{cfg_id}").status_code == 404
        assert client.get(f"/api/v1/portfolios/configs/{cfg_id}").status_code == 200

        # Submit v1 assessment, append v2 BEFORE worker runs -> pinned v1 executes!
        j1 = owner_client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "assess-v1"},
            headers=_csrf(owner_client),
        )
        assert j1.status_code == 202, j1.text
        job1_id = j1.json()["job_id"]
        # Duplicate idempotency key returns same job
        j1_dup = owner_client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "assess-v1"},
            headers=_csrf(owner_client),
        )
        assert j1_dup.status_code == 202 and j1_dup.json()["job_id"] == job1_id

        # Private /jobs isolation: other analyst & viewer cannot view/cancel/retry/result
        assert other_client.get(f"/api/v1/jobs/{job1_id}").status_code == 404
        assert other_client.post(f"/api/v1/jobs/{job1_id}/cancel", headers=_csrf(other_client)).status_code == 404
        assert viewer_client.get(f"/api/v1/jobs/{job1_id}").status_code == 404
        assert client.get(f"/api/v1/jobs/{job1_id}").status_code == 200
        assert other_client.get("/api/v1/jobs").json()["total"] == 0

        # Append v2 (modified exposure) while v1 job is still queued
        precise_amount = "500.1234567890123456789"
        v2_base = request(loan("borrower-1", precise_amount, risk=credit([".01"], [".5"])))
        r_v2 = owner_client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/versions",
            json={
                "request": v2_base.model_dump(mode="json"),
                "reporting_basis": USD.model_dump(mode="json"),
                "change_reason": "v2 change after queueing v1",
            },
            headers=_csrf(owner_client),
        )
        assert r_v2.status_code == 201 and r_v2.json()["version"] == 2
        saved = owner_client.get(f"/api/v1/portfolios/configs/{cfg_id}").json()["current"]
        assert saved["portfolio"]["facilities"][0]["ead"] == precise_amount
        # Reusing key on v2 -> 409 Conflict
        assert (
            owner_client.post(
                f"/api/v1/portfolios/configs/{cfg_id}/runs",
                json={"version": 2, "idempotency_key": "assess-v1"},
                headers=_csrf(owner_client),
            ).status_code
            == 409
        )

        # The worker executes the pinned v1, even after the precise v2 edit.
        assert worker.run_once() is True
        j1_done = owner_client.get(f"/api/v1/jobs/{job1_id}").json()
        assert j1_done["status"] == "completed"
        run1_id = j1_done["result_json"]["portfolio_run_id"]
        run1 = owner_client.get(f"/api/v1/portfolios/configs/{cfg_id}/runs/{run1_id}").json()
        assert D(run1["exposure_at_default"]) == D("1000")
        assert D(run1["expected_loss"]) == D("7")
        assert D(run1["result"]["native"][0]["concentration"]["hhi_0_to_1"]) == D("0.30")
        direct_assessment = analyze_portfolio(base).native[0].model_dump(mode="json")
        stored_assessment = run1["result"]["native"][0]
        for section in ("exposure", "concentration", "risk", "groups", "collateral_covered_ead"):
            assert stored_assessment[section] == direct_assessment[section]
        _assert_no_private_evidence(run1)
        assert (
            D(
                owner_client.get(
                    f"/api/v1/portfolios/configs/{cfg_id}/runs/{run1_id}/facilities/borrower-1"
                ).json()["expected_loss"]
            )
            == D("2")
        )
        ev = owner_client.get(
            f"/api/v1/portfolios/configs/{cfg_id}/evidence?version=1&run_id={run1_id}"
        ).json()
        assert ev["version"] == 1
        _assert_no_private_evidence(ev)
        # Other user cannot inspect run, facilities, or evidence
        assert other_client.get(f"/api/v1/portfolios/configs/{cfg_id}/runs/{run1_id}").status_code == 404
        assert other_client.get(f"/api/v1/portfolios/configs/{cfg_id}/evidence").status_code == 404

        # 2) Separate pricing benchmark RAROC 25.71%
        pricing = request(
            priced("A", 100, ".10", 2, ".02", 1, ".02", ".5", ".1"),
            priced("B", 300, ".08", 0, ".03", 2, ".04", ".25", ".2"),
        )
        p_cfg = owner_client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "Pricing Benchmark",
                "request": pricing.model_dump(mode="json"),
                "reporting_basis": USD.model_dump(mode="json"),
            },
            headers=_csrf(owner_client),
        ).json()["id"]
        pj = owner_client.post(
            f"/api/v1/portfolios/configs/{p_cfg}/runs",
            json={},
            headers=_csrf(owner_client),
        ).json()["job_id"]
        assert worker.run_once() is True
        p_run_id = owner_client.get(f"/api/v1/jobs/{pj}").json()["result_json"]["portfolio_run_id"]
        p_exp = owner_client.get(
            f"/api/v1/portfolios/configs/{p_cfg}/runs/{p_run_id}/exposures"
        ).json()
        assert D(p_exp["data"]["native"][0]["profitability"]["raroc"]).quantize(D("0.0001")) == D("0.2571")

        # 3) Stress parity: EL 4 -> 18, forecast DSCR 2.00x -> 0.77x, reconciled statements
        case, forecast = _borrower_scenario(inputs)
        with Session(engine) as s:
            company, _ = get_or_create_company(s, forecast.history.basis.company)
            _, fc_ver, _ = _forecast_rows(s, company.id, case, forecast)
            comp_id, fc_ver_id = company.id, fc_ver.id
            s.commit()

        s_base = request(
            loan("A", 1000, money=INR, risk=credit([".01"], [".40"])),
            limits=(limit("EL", "expected_loss", ".01"),),
        )
        binding = BorrowerBinding(
            company_id=comp_id, scope="consolidated", standard="IND AS"
        )
        s_cfg = owner_client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "Stress Benchmark",
                "request": s_base.model_dump(mode="json"),
                "reporting_basis": INR.model_dump(mode="json"),
                "borrowers": {"A": binding.model_dump(mode="json")},
            },
            headers=_csrf(owner_client),
        )
        assert s_cfg.status_code == 201, s_cfg.text
        s_cfg_id = s_cfg.json()["id"]
        adverse = custom(
            shocks=(
                point("pd", ".02"),
                point("lgd", ".2"),
                point("revenue_growth", "-.1"),
                point("operating_margin_before_depreciation", "-.2"),
            )
        )
        sj = owner_client.post(
            f"/api/v1/portfolios/configs/{s_cfg_id}/runs",
            json={
                "execution": {
                    "kind": "stress",
                    "options": StressOptions(
                        borrower_forecasts={"A": forecast}
                    ).model_dump(mode="json"),
                    "scenarios": [adverse.model_dump(mode="json")],
                    "forecast_versions": {"A": str(fc_ver_id)},
                }
            },
            headers=_csrf(owner_client),
        )
        assert sj.status_code == 202, sj.text
        assert worker.run_once() is True
        s_run_id = owner_client.get(f"/api/v1/jobs/{sj.json()['job_id']}").json()[
            "result_json"
        ]["portfolio_run_id"]
        s_all = owner_client.get(
            f"/api/v1/portfolios/configs/{s_cfg_id}/runs/{s_run_id}/scenarios"
        ).json()
        sc_detail = owner_client.get(
            f"/api/v1/portfolios/configs/{s_cfg_id}/runs/{s_run_id}/scenarios/Adverse"
        ).json()
        direct_s = compare_stress(
            StressRequest(portfolio=s_base, borrower_forecasts={"A": forecast}),
            (adverse,),
        ).scenarios[0]
        el_metric = sc_detail["comparisons"][0]["metrics"]["expected_loss"]
        assert (D(el_metric["baseline"]), D(el_metric["stressed"])) == (D("4"), D("18"))
        assert sc_detail == json.loads(json.dumps(direct_s.model_dump(mode="json")))
        assert all(
            D(v) == 0
            for yr in sc_detail["borrowers"][0]["forecast"]["years"]
            for v in yr["reconciliation"].values()
        )
        assert D(s_all["baseline"]["borrowers"][0]["years"][0]["dscr"]) == D("2")
        assert D(sc_detail["borrowers"][0]["years"][0]["dscr"]).quantize(D("0.01")) == D("0.77")
        borrower = sc_detail["borrower_comparisons"][0]["metrics"]
        assert (D(borrower["operating_profit"]["baseline"]), D(borrower["operating_profit"]["stressed"])) == (D("260"), D("50"))
        assert (D(borrower["closing_cash"]["baseline"]), D(borrower["closing_cash"]["stressed"])) == (D("230"), D("161.25"))

        # 4) Optimization parity: baseline 500/500 (profit 20, EL 7), adverse 400/600 (profit 19, stressed EL 6.8), 121 combinations
        def _unlinked(*args, **kwargs):
            it = offer(*args, **kwargs)
            return it.model_copy(
                update={"facility": it.facility.model_copy(update={"advisory_ref": None})}
            )

        opt_base = optimization(
            _unlinked("IT"),
            _unlinked("MFG", it=False),
            policies=benchmark_policies(),
        )
        opt_cfg = owner_client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "Opt Benchmark",
                "request": opt_base.portfolio.model_dump(mode="json"),
                "reporting_basis": USD.model_dump(mode="json"),
            },
            headers=_csrf(owner_client),
        ).json()["id"]
        opt_opts = OptimizationOptions.model_validate(
            opt_base.model_dump(mode="python", exclude={"portfolio"})
        )
        oj = owner_client.post(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs",
            json={
                "execution": {
                    "kind": "optimization",
                    "options": opt_opts.model_dump(mode="json"),
                }
            },
            headers=_csrf(owner_client),
        )
        assert oj.status_code == 202, oj.text
        assert worker.run_once() is True
        o_run_id = owner_client.get(f"/api/v1/jobs/{oj.json()['job_id']}").json()[
            "result_json"
        ]["portfolio_run_id"]
        direct_opt = optimize_portfolio(opt_base)
        o_diag = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o_run_id}/diagnostics"
        ).json()["diagnostics"]
        assert o_diag["search"]["grid_size"] == 121
        assert o_diag["search"]["evaluated"] == 11
        assert o_diag["search"]["safely_pruned"] == 110
        cand_page = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o_run_id}/candidates?feasibility=feasible&limit=20"
        ).json()
        assert cand_page["total"] == direct_opt.status_counts["feasible"]
        pareto = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o_run_id}/pareto"
        ).json()
        picked = next(
            item["candidate_ordinal"]
            for item in pareto["frontiers"][0]["selections"]
            if item["purpose"] == "profit_focused"
        )
        c_best = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o_run_id}/candidates/{picked}"
        ).json()
        assert [D(a["commitment"]) for a in c_best["allocations"]] == [D("500"), D("500")]
        assert D(c_best["objectives"]["risk_adjusted_profit"]) == D("20")
        assert D(c_best["total"]["risk"]["expected_loss"]) == D("7")
        assert c_best == next(c for c in direct_opt.candidates if c.ordinal == picked).model_dump(mode="json")

        # Adverse IT shock selects 400/600 (profit 19, stressed loss 6.8)
        adv_it = custom("Required", sectors={"IT": (point("pd", ".002"),)})
        opt_adv = opt_base.model_copy(
            update={
                "stresses": (adv_it,),
                "required_stresses": (adv_it.name,),
                "policies": (
                    *benchmark_policies(),
                    ScopedPolicy(
                        limit=limit("stress-cap", "expected_loss", 7, measure="amount", money=USD),
                        scenario=adv_it.name,
                    ),
                ),
                "objectives": ("risk_adjusted_profit", "stressed_expected_loss"),
            }
        )
        opt_adv_opts = OptimizationOptions.model_validate(
            opt_adv.model_dump(mode="python", exclude={"portfolio"})
        )
        oj2 = owner_client.post(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs",
            json={
                "execution": {
                    "kind": "optimization",
                    "options": opt_adv_opts.model_dump(mode="json"),
                }
            },
            headers=_csrf(owner_client),
        )
        assert oj2.status_code == 202, oj2.text
        assert worker.run_once() is True
        o2_id = owner_client.get(f"/api/v1/jobs/{oj2.json()['job_id']}").json()[
            "result_json"
        ]["portfolio_run_id"]
        pareto2 = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o2_id}/pareto"
        ).json()
        p2_ord = next(
            item["candidate_ordinal"]
            for item in pareto2["frontiers"][0]["selections"]
            if item["purpose"] == "profit_focused"
        )
        c_adv = owner_client.get(
            f"/api/v1/portfolios/configs/{opt_cfg}/runs/{o2_id}/candidates/{p2_ord}"
        ).json()
        assert [D(a["commitment"]) for a in c_adv["allocations"]] == [D("400"), D("600")]
        assert D(c_adv["objectives"]["risk_adjusted_profit"]) == D("19")
        assert D(c_adv["objectives"]["stressed_expected_loss"]) == D("6.8")
        direct_adverse = optimize_portfolio(opt_adv)
        assert c_adv == next(c for c in direct_adverse.candidates if c.ordinal == p2_ord).model_dump(mode="json")

        # 5) Incomplete config readiness preserves missing inputs without inventing zeros
        inc_req = request(loan("Wipro", 100, risk=credit([], [])))
        inc_cfg = owner_client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "Incomplete Config",
                "request": inc_req.model_dump(mode="json"),
                "reporting_basis": USD.model_dump(mode="json"),
            },
            headers=_csrf(owner_client),
        ).json()["id"]
        inc_ready = owner_client.get(
            f"/api/v1/portfolios/configs/{inc_cfg}/readiness"
        ).json()
        assert inc_ready["ready_for_complete_assessment"] is False
        assert inc_ready["ready_for_partial_assessment"] is True
        assert inc_ready["missing_risk_facilities"] == ["Wipro"]
    finally:
        engine.dispose()


def test_portfolio_worker_cancel_retry_and_stale_lease_live_pg(tmp_path: Path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")

    client, _app, engine = _make_app(tmp_path, db_url=url)
    factory = make_session_factory(engine)
    worker = Worker(factory, export_root=tmp_path / "exports")
    try:
        _login(client, "pg_port_admin@example.test")
        _promote(engine, "pg_port_admin@example.test", "admin")
        base = risk_portfolio()
        r_cfg = client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "PG Worker Portfolio",
                "request": base.model_dump(mode="json"),
                "reporting_basis": USD.model_dump(mode="json"),
            },
            headers=_csrf(client),
        )
        assert r_cfg.status_code == 201, r_cfg.text
        cfg_id = r_cfg.json()["id"]
        cfg_uuid = UUID(cfg_id)

        # 1) Pending cancellation stops before execution
        j_pend = client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "p-pend"},
            headers=_csrf(client),
        ).json()["job_id"]
        assert client.post(f"/api/v1/jobs/{j_pend}/cancel", headers=_csrf(client)).json()["status"] == "cancelled"
        assert worker.run_once() is False
        with Session(engine) as s:
            assert s.query(PortfolioRun).filter_by(config_id=cfg_uuid).count() == 0

        # 2) Failed execution followed by retry completes cleanly under same job_id
        j_fail = client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "p-retry"},
            headers=_csrf(client),
        ).json()["job_id"]
        with patch(
            "backend.app.services.jobs.execute_pinned_portfolio",
            side_effect=RuntimeError("simulated crash"),
        ):
            assert worker.run_once() is True
        assert client.get(f"/api/v1/jobs/{j_fail}").json()["status"] == "failed"
        assert client.post(f"/api/v1/jobs/{j_fail}/retry", headers=_csrf(client)).json()["status"] == "pending"
        assert worker.run_once() is True
        assert client.get(f"/api/v1/jobs/{j_fail}").json()["status"] == "completed"
        with Session(engine) as s:
            before_runs = s.query(PortfolioRun).filter_by(config_id=cfg_uuid).count()
            assert before_runs == 1

        # 3) Running cancellation prevents publication
        j_canc = client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "p-run-cancel"},
            headers=_csrf(client),
        ).json()["job_id"]
        claim = claim_job(factory, lease_seconds=60)
        assert claim is not None and str(claim.job_id) == j_canc
        assert client.post(f"/api/v1/jobs/{j_canc}/cancel", headers=_csrf(client)).status_code == 200
        with pytest.raises(JobCancelled):
            worker.execute(claim)
        with Session(engine) as s:
            assert s.query(PortfolioRun).filter_by(config_id=cfg_uuid).count() == before_runs

        # 4) Stale lease token blocks publication before commit
        with Session(engine) as s:
            job_row = s.get(ProcessingJob, UUID(j_canc))
            job_row.status = "cancelled"
            s.commit()
        j_stale = client.post(
            f"/api/v1/portfolios/configs/{cfg_id}/runs",
            json={"idempotency_key": "p-stale"},
            headers=_csrf(client),
        ).json()["job_id"]
        stale_claim = claim_job(factory, lease_seconds=60)
        assert stale_claim is not None and str(stale_claim.job_id) == j_stale
        # Simulate reclaim by another worker rotating lease_token
        with Session(engine) as s:
            jrow = s.get(ProcessingJob, UUID(j_stale))
            jrow.lease_token = UUID("00000000-0000-0000-0000-000000000099")
            s.commit()
        with pytest.raises(LeaseLost):
            worker.execute(stale_claim)
        with Session(engine) as s:
            assert s.query(PortfolioRun).filter_by(config_id=cfg_uuid).count() == before_runs
    finally:
        engine.dispose()


def test_wipro_hypothetical_portfolio_reference_api_parity(tmp_path: Path):
    stress_request_file = Path("data/analysis/portfolio/hypothetical_stress_request.json")
    stress_file = Path("data/analysis/portfolio/hypothetical_stress_results.json")
    opt_file = Path("data/analysis/portfolio/hypothetical_optimization.json")
    cfg_file = Path("data/analysis/portfolio/hypothetical_config.json")
    if not all(path.exists() for path in (cfg_file, stress_request_file, stress_file, opt_file)):
        pytest.skip("Ignored local Wipro portfolio reference files not present")

    raw_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    raw_stress = json.loads(stress_file.read_text(encoding="utf-8"))
    raw_opt = json.loads(opt_file.read_text(encoding="utf-8"))

    # Confirm reference coverage invariants directly (zero Wipro fabrication!)
    base_risk = raw_stress["baseline"]["portfolio"]["native"][0]["risk"]
    assert D(base_risk["coverage"]) == D("0.9")
    assert base_risk["expected_loss"] is None

    # Confirm 95% conditional allocation coverage on ignored optimization artifact
    cond_cand = next(
        c for c in raw_opt["candidates"] if c.get("total") and c["total"]["risk"]["coverage"] == "0.95"
    )
    assert cond_cand["total"]["risk"]["expected_loss"] is None

    # Round-trip the raw hypothetical portfolio configuration through authenticated API + worker
    client, _app, engine = _make_app(tmp_path, os.environ.get("BANKRISK_PORTFOLIO_TEST_DATABASE_URL"))
    worker = Worker(make_session_factory(engine), export_root=tmp_path / "exports")
    try:
        _login(client, "wipro_port@example.test")
        _promote(engine, "wipro_port@example.test", "analyst")
        basis = {"currency": "INR", "scale": raw_cfg["facilities"][0]["money"]["scale"]}
        r_cfg = client.post(
            "/api/v1/portfolios/configs",
            json={
                "name": "Wipro 4-Company Hypothetical Reference",
                "request": raw_cfg,
                "reporting_basis": basis,
                "change_reason": "Phase 6 D2 reference replay",
            },
            headers=_csrf(client),
        )
        assert r_cfg.status_code == 201, r_cfg.text
        cfg_id = r_cfg.json()["id"]
        route = f"/api/v1/portfolios/configs/{cfg_id}/runs"

        def run(execution):
            job = client.post(route, json={"execution": execution}, headers=_csrf(client))
            assert job.status_code == 202, job.text
            assert worker.run_once() is True
            completed = client.get(f"/api/v1/jobs/{job.json()['job_id']}").json()
            assert completed["status"] == "completed"
            return f"{route}/{completed['result_json']['portfolio_run_id']}"

        api_run = client.get(run({"kind": "assessment"})).json()
        assert api_run["expected_loss"] is None
        native = api_run["result"]["native"][0]
        direct = analyze_portfolio(PortfolioRequest.model_validate(raw_cfg)).native[0].model_dump(mode="json")
        assert native["risk"] == direct["risk"]
        assert D(native["risk"]["coverage"]) == D("0.9")
        crore = {"crores": D(1), "millions": D("0.1"), "units": D("0.0000001")}[basis["scale"]]
        assert D(native["exposure"]["committed"]) * crore == D("1100")
        assert D(native["exposure"]["ead"]) * crore == D("1000")
        assert D(native["risk"]["known_loss"]) * crore == D("5.6")
        assert [(row["category"], D(row["share"])) for row in native["groups"]["sector"]] == [("IT services", D(1))]
        assert api_run["status"] == "incomplete"

        raw_stress_request = json.loads(stress_request_file.read_text(encoding="utf-8"))
        stress_route = run({
            "kind": "stress",
            "options": {key: value for key, value in raw_stress_request.items() if key != "portfolio"},
            "scenarios": [row["scenario"] for row in raw_stress["scenarios"]],
        })
        stored_stress = client.get(stress_route).json()["result"]
        for actual, expected in zip(stored_stress["scenarios"], raw_stress["scenarios"], strict=True):
            actual_risk = actual["portfolio"]["native"][0]["risk"]
            assert actual_risk == expected["portfolio"]["native"][0]["risk"]
            assert actual_risk["expected_loss"] is None

        opt_request = OptimizationRequest.model_validate(raw_opt["request"])
        # The illustrative opportunities are self-contained. Local reference names
        # are not IDs of saved advisory runs in this isolated database.
        options = opt_request.model_dump(mode="json", exclude={"portfolio"})
        for opportunity in options["opportunities"]:
            opportunity["facility"]["advisory_ref"] = None
        opt_route = run({"kind": "optimization", "options": options})
        replay = optimize_portfolio(OptimizationRequest(portfolio=PortfolioRequest.model_validate(raw_cfg), **options))
        ordinal = cond_cand["ordinal"]
        actual_candidate = client.get(f"{opt_route}/candidates/{ordinal}").json()
        expected_candidate = next(candidate for candidate in replay.candidates if candidate.ordinal == ordinal)
        assert actual_candidate["total"]["risk"] == expected_candidate.total.risk.model_dump(mode="json")
        assert D(actual_candidate["total"]["risk"]["coverage"]) == D("0.95")
        assert actual_candidate["total"]["risk"]["expected_loss"] is None
    finally:
        engine.dispose()
