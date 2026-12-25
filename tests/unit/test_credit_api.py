"""Phase 4 D2 integration tests: Corporate banking API, RBAC, CSRF, worker & Wipro parity."""

import json
import os
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from alembic import command
from backend.app.analysis.credit import (
    BorrowingCapacityInput,
    ProposedFacility,
    assess_creditworthiness,
)
from backend.app.analysis.credit_recommendation import build_credit_recommendation
from backend.app.analysis.credit_risk import multi_period_expected_loss
from backend.app.analysis.forecast import Input
from backend.app.analysis.loan_pricing import BankEconomicsInput, solve_loan_pricing
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    LoanTerms,
    build_amortization_schedule,
)
from backend.app.core.config import Settings
from backend.app.db.models import CreditAssessmentRun, CreditConfigVersion
from backend.app.db.session import make_session_factory
from backend.app.main import create_app
from backend.app.schemas.analysis import Basis
from backend.app.services.credit_assessment import build_evidence_envelope
from backend.app.services.jobs import JobCancelled, Worker, claim_job
from scripts.run_reference_case import ReferenceCaseConfig, run_reference_case

SECRET = "test-secret-key-for-bankrisk-credit-api-tests-only"


def test_credit_run_evidence_distinguishes_unknown_and_exact_units():
    version = CreditConfigVersion(
        config_id=uuid4(),
        version=1,
        config_sha256="a" * 64,
        existing_debt_schedule_json={},
    )
    assert build_evidence_envelope(version, [])["amount_unit"] is None

    version.existing_debt_schedule_json = {"_amount_unit": "units"}
    assert build_evidence_envelope(version, [])["amount_unit"] == "units"


def _make_app(tmp_path: Path, db_url: str | None = None):
    if db_url is None:
        db_file = tmp_path / "credit_api.sqlite"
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


def _in_payload(val, note="Synthetic D2 API", provenance="hypothetical_assumption"):
    return {
        "value": str(val),
        "methodology": note,
        "provenance": provenance,
    }


def _in_model(val, note="Synthetic D2 API | provenance=hypothetical_assumption"):
    return Input(value=val, source="manual", status="user_supplied", methodology=note)


def _fc_opening():
    return {
        k: {"value": str(v), "methodology": "Synthetic D2 forecast"}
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


def _fc_annual():
    return {
        k: {"value": str(v), "methodology": "Synthetic D2 forecast"}
        for k, v in {
            "revenue_growth": "0.02",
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


def _full_credit_config_body(company_id: str, forecast_run_id: str):
    return {
        "company_id": company_id,
        "name": "FY2025 Synthetic Credit",
        "scope": "consolidated",
        "standard": "IND AS",
        "currency": "INR",
        "period_end": "2025-03-31",
        "forecast_run_id": forecast_run_id,
        "direct_metrics": {
            "current_ratio": {"value": "2.2", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "debt_to_equity_incl_leases": {"value": "0.3", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "debt_to_ebitda_proxy": {"value": "0.8", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "net_profit_margin": {"value": "0.18", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "cfo_to_pat": {"value": "1.1", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "cfo_to_debt": {"value": "0.5", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
            "interest_coverage_proxy": {"value": "10", "is_proxy": False, "source_note": "s", "provenance": "user_supplied"},
        },
        "existing_debt_schedule": {
            "principal_repayments": {
                "2026-03-31": _in_payload("5", "Contractual FY26", "sourced_contractual"),
                "2027-03-31": _in_payload("5", "Contractual FY27", "sourced_contractual"),
                "2028-03-31": _in_payload("5", "Contractual FY28", "sourced_contractual"),
            },
            "interest_payments": {
                "2026-03-31": _in_payload("2", "Contractual FY26", "sourced_contractual"),
                "2027-03-31": _in_payload("2", "Contractual FY27", "sourced_contractual"),
                "2028-03-31": _in_payload("2", "Contractual FY28", "sourced_contractual"),
            },
            "lease_obligations": {
                "2026-03-31": _in_payload("0", "None", "sourced_contractual"),
                "2027-03-31": _in_payload("0", "None", "sourced_contractual"),
                "2028-03-31": _in_payload("0", "None", "sourced_contractual"),
            },
            "leases_already_in_principal_or_interest": False,
            "source_note": "Synthetic contractual schedule",
        },
        "borrowing_input": {
            "min_dscr": _in_payload("1.25"),
            "min_interest_coverage": _in_payload("2.50"),
            "max_debt_to_ebitda": _in_payload("3.50"),
            "min_operating_cash": _in_payload("5"),
            "proposed_facility": {
                "annual_interest_rate": _in_payload("0.08"),
                "tenure_years": 3,
                "repayment_convention": "straight_line_annual",
            },
            "existing_debt": _in_payload("40", "Opening debt", "sourced_contractual"),
            "existing_principal_service": _in_payload("5", "Annual principal", "sourced_contractual"),
            "existing_interest_service": _in_payload("2", "Annual interest", "sourced_contractual"),
            "existing_lease_obligations": _in_payload("0", "No leases", "sourced_contractual"),
            "cfads_amount": _in_payload("25"),
            "cfads_is_proxy": False,
            "ebitda_amount": _in_payload("30"),
            "ebitda_is_proxy": False,
            "ebit_amount": _in_payload("20"),
            "projected_closing_cash_before_new_debt": _in_payload("30"),
        },
        "proposed_loan": {
            "principal": "30",
            "annual_interest_rate": "0.10",
            "tenure_months": 36,
            "frequency": "quarterly",
            "origination_date": "2025-03-31",
            "grace_periods": 0,
            "structure": "equal_principal",
            "upfront_fee": "0.30",
            "annual_commitment_fee": "0",
            "monetary_quantum": "0.01",
            "provenance": "hypothetical_assumption",
        },
        "covenants": {
            "min_dscr": "1.25",
            "min_interest_coverage": "2.50",
            "max_debt_to_ebitda": "3.50",
            "min_operating_cash": "5",
            "forecast_includes_proposed_debt": False,
        },
        "risk_and_collateral": {
            "pd_values": ["0.01", "0.015", "0.02"],
            "pd_basis": "conditional_hazard",
            "lgd_values": ["0.45", "0.45", "0.45"],
            "discount_rates": ["0.08", "0.08", "0.08"],
            "risk_sensitivity_driver": "pd",
            "risk_sensitivity_values": ["0.005", "0.01", "0.03"],
            "provenance": "hypothetical_assumption",
        },
        "economics": {
            "cost_of_funds_rate": _in_payload("0.06"),
            "annual_operating_cost": _in_payload("0.20"),
            "tax_rate": _in_payload("0.25"),
            "economic_capital_ratio": _in_payload("0.10"),
            "cost_of_capital_rate": _in_payload("0.12"),
            "target_raroc": _in_payload("0.15"),
            "discount_rate": _in_payload("0.08"),
            "max_rate": "0.50",
            "pricing_sensitivity_driver": "cost_of_funds_rate",
            "pricing_sensitivity_values": ["0.05", "0.06", "0.07"],
        },
        "scenarios": [],
        "change_reason": "Initial synthetic credit config",
    }


def _assert_no_private_paths(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert k not in {"document_path", "export_path", "storage_path"}
            _assert_no_private_paths(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_private_paths(item)


def test_credit_api_workflow_rbac_csrf_compatibility_and_parity(tmp_path: Path):
    client, app, engine = _make_app(tmp_path)
    worker = Worker(make_session_factory(engine), export_root=tmp_path / "exports")
    try:
        # OpenAPI contains our versioned corporate banking routes
        schema = client.get("/api/v1/openapi.json").json()
        assert "/api/v1/credit-assessments/configs" in schema["paths"]
        assert "/api/v1/credit-assessments/configs/{config_id}/runs" in schema["paths"]
        assert "/api/v1/credit-assessments/runs/{run_id}/sections/{section}" in schema["paths"]

        # First registered user is admin
        _login(client, "admin@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": "Synthetic Credit Co", "reporting_currency": "INR"},
            headers=_csrf(client),
        )
        assert co.status_code == 201, co.text
        company_id = co.json()["id"]

        co2 = client.post(
            "/api/v1/companies",
            json={"legal_name": "Other Co", "reporting_currency": "USD"},
            headers=_csrf(client),
        )
        assert co2.status_code == 201, co2.text
        other_company_id = co2.json()["id"]

        # Create & execute a forecast run first
        fc_cfg = client.post(
            "/api/v1/forecasts/configs",
            json={
                "company_id": company_id,
                "name": "FY2025 FC",
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "opening_end": "2025-03-31",
                "use_suggestions": False,
                "opening_overrides": _fc_opening(),
                "annual_assumptions": [_fc_annual(), _fc_annual(), _fc_annual()],
                "use_illustrative_scenarios": False,
                "minimum_cash": ["5", "5", "5"],
            },
            headers=_csrf(client),
        )
        assert fc_cfg.status_code == 201, fc_cfg.text
        fc_job = client.post(
            f"/api/v1/forecasts/configs/{fc_cfg.json()['id']}/runs",
            json={"idempotency_key": "fc-run-1"},
            headers=_csrf(client),
        )
        assert fc_job.status_code == 202, fc_job.text
        assert worker.run_once() is True
        fc_status = client.get(f"/api/v1/jobs/{fc_job.json()['job_id']}").json()
        assert fc_status["status"] == "completed"
        forecast_run_id = fc_status["result_json"]["forecast_run_id"]

        # Compatibility rejection: wrong company / currency / scope / standard
        base_body = _full_credit_config_body(company_id, forecast_run_id)
        for overrides in (
            {"company_id": other_company_id, "name": "Bad Company"},
            {"currency": "USD", "name": "Bad Currency"},
            {"scope": "standalone", "name": "Bad Scope"},
            {"standard": "IFRS", "name": "Bad Standard"},
        ):
            bad = base_body | overrides
            resp = client.post(
                "/api/v1/credit-assessments/configs", json=bad, headers=_csrf(client)
            )
            assert resp.status_code == 400, f"Expected 400 for {overrides}, got {resp.status_code}: {resp.text}"

        # CSRF required on mutation
        assert (
            client.post("/api/v1/credit-assessments/configs", json=base_body).status_code
            == 403
        )

        # Create config -> 201
        r_cfg = client.post(
            "/api/v1/credit-assessments/configs", json=base_body, headers=_csrf(client)
        )
        assert r_cfg.status_code == 201, r_cfg.text
        config_id = r_cfg.json()["id"]
        assert r_cfg.json()["current_version"] == 1

        # List & retrieve config
        listed = client.get(
            f"/api/v1/credit-assessments/configs?company_id={company_id}"
        )
        assert listed.status_code == 200 and listed.json()["total"] == 1
        assert client.get(f"/api/v1/credit-assessments/configs/{config_id}").status_code == 200

        # Readiness reports missing historical analysis_run_id? No, direct_metrics supplied!
        r_ready = client.get(f"/api/v1/credit-assessments/configs/{config_id}/readiness")
        assert r_ready.status_code == 200
        ready_json = r_ready.json()
        assert ready_json["ready_for_full_assessment"] is True
        assert ready_json["provenance_summary"]["sourced_contractual"] > 0
        assert ready_json["provenance_summary"]["hypothetical_assumption"] > 0

        # Submit job -> 202; identical idempotency key deduplicates; different payload -> 409
        j1 = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"idempotency_key": "credit-job-1"},
            headers=_csrf(client),
        )
        assert j1.status_code == 202, j1.text
        j1_dup = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"idempotency_key": "credit-job-1"},
            headers=_csrf(client),
        )
        assert j1_dup.status_code == 202 and j1_dup.json()["job_id"] == j1.json()["job_id"]

        # Append v2 WITHOUT altering v1
        v2_body = {
            k: v
            for k, v in base_body.items()
            if k not in {"company_id", "name", "scope", "standard", "currency", "period_end"}
        }
        v2_body["covenants"] = base_body["covenants"] | {"min_dscr": "1.60"}
        v2_body["change_reason"] = "Tightened DSCR covenant"
        r_v2 = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/versions",
            json=v2_body,
            headers=_csrf(client),
        )
        assert r_v2.status_code == 201 and r_v2.json()["version"] == 2

        # Conflicting idempotency key (version=2 vs version=None) -> 409
        j_conflict = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"version": 2, "idempotency_key": "credit-job-1"},
            headers=_csrf(client),
        )
        assert j_conflict.status_code == 409

        # Run worker to execute v1 job
        assert worker.run_once() is True
        job_detail = client.get(f"/api/v1/jobs/{j1.json()['job_id']}").json()
        assert job_detail["status"] == "completed"
        run_id = job_detail["result_json"]["credit_assessment_run_id"]
        assert run_id is not None

        # Retrieve run & all focused sections; verify zero private paths
        run_resp = client.get(f"/api/v1/credit-assessments/runs/{run_id}")
        assert run_resp.status_code == 200
        run_json = run_resp.json()
        _assert_no_private_paths(run_json)
        assert run_json["recommendation"]["is_autonomous_approval"] is False
        assert run_json["evidence"]["config_version"] == 1
        assert run_json["credit_risk"]["multi_period_ecl"] is not None
        assert run_json["sensitivity"]["credit_risk"] is not None
        assert run_json["sensitivity"]["pricing"] is not None

        for sec in (
            "creditworthiness",
            "debt-capacity",
            "loan-schedule",
            "affordability",
            "credit-risk",
            "pricing",
            "sensitivity",
            "recommendation",
            "evidence",
        ):
            s_resp = client.get(f"/api/v1/credit-assessments/runs/{run_id}/sections/{sec}")
            assert s_resp.status_code == 200, f"section {sec} failed: {s_resp.text}"

        # Direct-engine vs API exact Decimal parity
        terms = LoanTerms(
            principal=Decimal(30),
            annual_interest_rate=Decimal("0.10"),
            tenure_months=36,
            frequency="quarterly",
            origination_date=date(2025, 3, 31),
            structure="equal_principal",
            upfront_fee=Decimal("0.30"),
        )
        direct_sched = build_amortization_schedule(terms)
        direct_ecl = multi_period_expected_loss(
            exposures=tuple(y.opening_principal for y in direct_sched.annual_summary),
            pd_values=(Decimal("0.01"), Decimal("0.015"), Decimal("0.02")),
            pd_basis="conditional_hazard",
            lgd_values=(Decimal("0.45"), Decimal("0.45"), Decimal("0.45")),
            discount_rates=(Decimal("0.08"), Decimal("0.08"), Decimal("0.08")),
        )
        direct_econ = BankEconomicsInput(
            cost_of_funds_rate=_in_model("0.06"),
            annual_operating_cost=_in_model("0.20"),
            pd_values=(Decimal("0.01"), Decimal("0.015"), Decimal("0.02")),
            pd_basis="conditional_hazard",
            lgd_values=(Decimal("0.45"), Decimal("0.45"), Decimal("0.45")),
            tax_rate=_in_model("0.25"),
            economic_capital_ratio=_in_model("0.10"),
            cost_of_capital_rate=_in_model("0.12"),
            target_raroc=_in_model("0.15"),
            discount_rate=_in_model("0.08"),
        )
        direct_pricing = solve_loan_pricing(terms, direct_econ)
        with localcontext() as ctx:
            ctx.prec = 60
            assert Decimal(run_json["loan_schedule"]["total_interest"]) == direct_sched.total_interest
            assert (
                Decimal(run_json["credit_risk"]["multi_period_ecl"]["total_undiscounted_el"])
                == direct_ecl.total_undiscounted_el
            )
            assert Decimal(run_json["raroc"]) == direct_pricing.proposed_profitability.raroc
            assert Decimal(run_json["break_even_rate"]) == direct_pricing.break_even_rate
            assert Decimal(run_json["target_raroc_rate"]) == direct_pricing.target_raroc_rate

        # Missing-input preservation config (no debt schedule, no PD, no LGD/collateral, no loan)
        miss_cfg = client.post(
            "/api/v1/credit-assessments/configs",
            json={
                "company_id": company_id,
                "name": "Minimal Missing Inputs",
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "period_end": "2025-03-31",
                "change_reason": "Verify missing input preservation",
            },
            headers=_csrf(client),
        )
        assert miss_cfg.status_code == 201
        miss_id = miss_cfg.json()["id"]
        miss_ready = client.get(f"/api/v1/credit-assessments/configs/{miss_id}/readiness").json()
        assert miss_ready["ready_for_full_assessment"] is False
        assert "existing_debt_schedule" in miss_ready["missing_inputs"]
        assert "pd_values" in miss_ready["missing_inputs"]
        miss_job = client.post(
            f"/api/v1/credit-assessments/configs/{miss_id}/runs",
            json={},
            headers=_csrf(client),
        )
        assert miss_job.status_code == 202
        assert worker.run_once() is True
        miss_run_id = client.get(f"/api/v1/jobs/{miss_job.json()['job_id']}").json()[
            "result_json"
        ]["credit_assessment_run_id"]
        miss_run = client.get(f"/api/v1/credit-assessments/runs/{miss_run_id}").json()
        assert miss_run["aggregate_status"] == "incomplete"
        assert miss_run["aggregate_score"] is None
        assert miss_run["max_affordable_borrowing"] is None
        assert miss_run["raroc"] is None
        assert miss_run["loan_schedule"] is None
        assert miss_run["recommendation_status"] == "insufficient_information"

        # Viewer RBAC: read allowed, all mutations rejected (403)
        viewer_client = TestClient(app)
        _login(viewer_client, "viewer@example.test")
        assert viewer_client.get(f"/api/v1/credit-assessments/configs/{config_id}").status_code == 200
        assert viewer_client.get(f"/api/v1/credit-assessments/runs/{run_id}").status_code == 200
        assert viewer_client.get(f"/api/v1/credit-assessments/runs/{run_id}/sections/pricing").status_code == 200
        assert (
            viewer_client.post(
                "/api/v1/credit-assessments/configs",
                json=base_body | {"name": "Viewer Attempt"},
                headers=_csrf(viewer_client),
            ).status_code
            == 403
        )
        assert (
            viewer_client.post(
                f"/api/v1/credit-assessments/configs/{config_id}/versions",
                json=v2_body,
                headers=_csrf(viewer_client),
            ).status_code
            == 403
        )
        assert (
            viewer_client.post(
                f"/api/v1/credit-assessments/configs/{config_id}/runs",
                json={},
                headers=_csrf(viewer_client),
            ).status_code
            == 403
        )
    finally:
        engine.dispose()


def test_credit_worker_retry_and_cancellation_live_pg(tmp_path: Path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")

    client, _app, engine = _make_app(tmp_path, db_url=url)
    factory = make_session_factory(engine)
    worker = Worker(factory, export_root=tmp_path / "exports")
    try:
        _login(client, "credit_pg_admin@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": "PG Credit Worker Co", "reporting_currency": "INR"},
            headers=_csrf(client),
        )
        company_id = co.json()["id"]
        cfg = client.post(
            "/api/v1/credit-assessments/configs",
            json={
                "company_id": company_id,
                "name": "Worker Lifecycle Config",
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "period_end": "2025-03-31",
                "change_reason": "Worker lifecycle test",
            },
            headers=_csrf(client),
        )
        config_id = cfg.json()["id"]

        # 1) Pending cancellation stops before execution
        j_pend = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"idempotency_key": "pend-cancel"},
            headers=_csrf(client),
        ).json()["job_id"]
        c_resp = client.post(f"/api/v1/jobs/{j_pend}/cancel", headers=_csrf(client))
        assert c_resp.status_code == 200 and c_resp.json()["status"] == "cancelled"
        assert worker.run_once() is False
        with Session(engine) as s:
            assert s.query(CreditAssessmentRun).count() == 0

        # 2) Failed execution followed by retry completes under the same job_id
        j_fail = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"idempotency_key": "fail-retry"},
            headers=_csrf(client),
        ).json()["job_id"]
        with patch(
            "backend.app.services.jobs.execute_credit_assessment_job",
            side_effect=RuntimeError("simulated engine failure"),
        ):
            assert worker.run_once() is True
        st_fail = client.get(f"/api/v1/jobs/{j_fail}").json()
        assert st_fail["status"] == "failed"
        r_retry = client.post(f"/api/v1/jobs/{j_fail}/retry", headers=_csrf(client))
        assert r_retry.status_code == 200 and r_retry.json()["status"] == "pending"
        assert worker.run_once() is True
        st_done = client.get(f"/api/v1/jobs/{j_fail}").json()
        assert st_done["status"] == "completed"
        assert st_done["result_json"]["credit_assessment_run_id"] is not None

        # 3) Running cancellation via real HTTP cancel endpoint prevents any partial publication
        with Session(engine) as s:
            before_count = s.query(CreditAssessmentRun).count()
        j_run_cancel = client.post(
            f"/api/v1/credit-assessments/configs/{config_id}/runs",
            json={"idempotency_key": "run-cancel"},
            headers=_csrf(client),
        ).json()["job_id"]
        claim = claim_job(factory, lease_seconds=60)
        assert claim is not None and str(claim.job_id) == j_run_cancel
        c_run = client.post(
            f"/api/v1/jobs/{j_run_cancel}/cancel", headers=_csrf(client)
        )
        assert c_run.status_code == 200
        with pytest.raises(JobCancelled):
            worker.execute(claim)
        with Session(engine) as s:
            assert s.query(CreditAssessmentRun).count() == before_count
    finally:
        engine.dispose()


def test_wipro_reference_credit_api_parity(tmp_path: Path):
    ref_path = Path("data/analysis/d1/wipro_indas_fy2025_reference.json")
    if not ref_path.exists():
        pytest.skip("Ignored local Wipro D1 reference config not present")

    ref_cfg = ReferenceCaseConfig.model_validate(
        json.loads(ref_path.read_text(encoding="utf-8"))
    )
    ref_out = run_reference_case(ref_cfg)
    y0_is = ref_out["base_forecast"]["years"][0]["income_statement"]
    y0_bs = ref_out["base_forecast"]["years"][0]["balance_sheet"]
    ebit = Decimal(y0_is["operating_profit"])
    dep = Decimal(y0_is["depreciation"])
    interest = Decimal(y0_is["interest"])
    ebitda_proxy = ebit + dep
    debt = Decimal(y0_bs["debt"])
    cash = Decimal(y0_bs["cash"])

    client, _app, engine = _make_app(tmp_path)
    worker = Worker(make_session_factory(engine), export_root=tmp_path / "exports")
    try:
        _login(client, "wipro_parity@example.test")
        co = client.post(
            "/api/v1/companies",
            json={"legal_name": ref_cfg.basis.company, "reporting_currency": ref_cfg.basis.currency},
            headers=_csrf(client),
        )
        company_id = co.json()["id"]

        # Persist hypothetical Wipro-sized loan configuration (actual Wipro debt schedule/ratings/PD/LGD/collateral stay unavailable)
        body = {
            "company_id": company_id,
            "name": "Wipro Hypothetical Lending Parity Check",
            "scope": ref_cfg.basis.scope,
            "standard": ref_cfg.basis.standard,
            "currency": ref_cfg.basis.currency,
            "period_end": ref_cfg.opening_end.isoformat(),
            "lease_accounting_provisional": True,
            "direct_metrics": {
                "debt_to_ebitda_proxy": {"value": str(debt / ebitda_proxy), "is_proxy": True, "source_note": "Wipro D1 Y1 forecast", "provenance": "hypothetical_assumption"},
                "interest_coverage_proxy": {"value": str(ebit / interest), "is_proxy": True, "source_note": "Wipro D1 Y1 forecast", "provenance": "hypothetical_assumption"},
            },
            "borrowing_input": {
                "min_dscr": _in_payload("1.25"),
                "min_interest_coverage": _in_payload("2.50"),
                "max_debt_to_ebitda": _in_payload("3.50"),
                "min_operating_cash": _in_payload("0"),
                "proposed_facility": {
                    "annual_interest_rate": _in_payload("0.0828"),
                    "tenure_years": 5,
                    "repayment_convention": "straight_line_annual",
                },
                "existing_debt": _in_payload(debt, "Wipro D1 Y1 forecast debt"),
                "existing_principal_service": None,
                "existing_interest_service": _in_payload(interest, "Wipro D1 Y1 forecast interest"),
                "existing_lease_obligations": None,
                "cfads_amount": None,
                "cfads_is_proxy": True,
                "ebitda_amount": _in_payload(ebitda_proxy, "Wipro D1 Y1 EBITDA proxy"),
                "ebitda_is_proxy": True,
                "ebit_amount": _in_payload(ebit, "Wipro D1 Y1 EBIT"),
                "projected_closing_cash_before_new_debt": _in_payload(cash, "Wipro D1 Y1 cash"),
            },
            "proposed_loan": {
                "principal": "100000",
                "annual_interest_rate": "0.0828",
                "tenure_months": 60,
                "frequency": "annual",
                "origination_date": "2025-03-31",
                "structure": "equal_principal",
                "upfront_fee": "500",
                "provenance": "hypothetical_assumption",
            },
            "risk_and_collateral": {
                "pd_values": ["0.01"] * 5,
                "pd_basis": "conditional_hazard",
                "lgd_values": ["0.45"] * 5,
                "discount_rates": ["0.0828"] * 5,
                "provenance": "hypothetical_assumption",
                "provenance_note": "Illustrative hypothetical Wipro-sized loan only; NOT actual Wipro PD/LGD/quote",
            },
            "economics": {
                "cost_of_funds_rate": _in_payload("0.065"),
                "annual_operating_cost": _in_payload("150"),
                "tax_rate": _in_payload("0.25"),
                "economic_capital_ratio": _in_payload("0.08"),
                "cost_of_capital_rate": _in_payload("0.12"),
                "target_raroc": _in_payload("0.15"),
                "discount_rate": _in_payload("0.0828"),
                "max_rate": "0.50",
            },
            "change_reason": "Hypothetical Block C vs API parity check on Wipro D1 reference",
        }
        r_cfg = client.post(
            "/api/v1/credit-assessments/configs", json=body, headers=_csrf(client)
        )
        assert r_cfg.status_code == 201, r_cfg.text
        job = client.post(
            f"/api/v1/credit-assessments/configs/{r_cfg.json()['id']}/runs",
            json={},
            headers=_csrf(client),
        )
        assert job.status_code == 202
        assert worker.run_once() is True
        run_id = client.get(f"/api/v1/jobs/{job.json()['job_id']}").json()[
            "result_json"
        ]["credit_assessment_run_id"]
        api_run = client.get(f"/api/v1/credit-assessments/runs/{run_id}").json()

        # Direct finalized Block C engine reference (no stale hardcoded values!)
        terms = LoanTerms(
            principal=Decimal(100000),
            annual_interest_rate=Decimal("0.0828"),
            tenure_months=60,
            frequency="annual",
            origination_date=date(2025, 3, 31),
            structure="equal_principal",
            upfront_fee=Decimal(500),
        )
        d_sched = build_amortization_schedule(terms)
        d_ecl = multi_period_expected_loss(
            exposures=tuple(y.opening_principal for y in d_sched.annual_summary),
            pd_values=(Decimal("0.01"),) * 5,
            pd_basis="conditional_hazard",
            lgd_values=(Decimal("0.45"),) * 5,
            discount_rates=(Decimal("0.0828"),) * 5,
        )
        d_econ = BankEconomicsInput(
            cost_of_funds_rate=_in_model("0.065"),
            annual_operating_cost=_in_model("150"),
            pd_values=(Decimal("0.01"),) * 5,
            pd_basis="conditional_hazard",
            lgd_values=(Decimal("0.45"),) * 5,
            tax_rate=_in_model("0.25"),
            economic_capital_ratio=_in_model("0.08"),
            cost_of_capital_rate=_in_model("0.12"),
            target_raroc=_in_model("0.15"),
            discount_rate=_in_model("0.0828"),
        )
        d_pricing = solve_loan_pricing(terms, d_econ)
        d_credit = assess_creditworthiness(
            basis=Basis.model_validate(ref_cfg.basis.model_dump()),
            period_end=ref_cfg.opening_end,
            direct_metrics={
                "debt_to_ebitda_proxy": (debt / ebitda_proxy, True, "Wipro D1 Y1 forecast"),
                "interest_coverage_proxy": (ebit / interest, True, "Wipro D1 Y1 forecast"),
            },
            borrowing_input=BorrowingCapacityInput(
                min_dscr=_in_model("1.25"),
                min_interest_coverage=_in_model("2.50"),
                max_debt_to_ebitda=_in_model("3.50"),
                min_operating_cash=_in_model("0"),
                proposed_facility=ProposedFacility(
                    annual_interest_rate=_in_model("0.0828"), tenure_years=5
                ),
                existing_debt=_in_model(debt),
                existing_principal_service=None,
                existing_interest_service=_in_model(interest),
                existing_lease_obligations=None,
                cfads_amount=None,
                cfads_is_proxy=True,
                ebitda_amount=_in_model(ebitda_proxy),
                ebitda_is_proxy=True,
                ebit_amount=_in_model(ebit),
                projected_closing_cash_before_new_debt=_in_model(cash),
            ),
            lease_accounting_provisional=True,
        )
        d_rec = build_credit_recommendation(
            credit=d_credit,
            affordability=AffordabilityResult(status="incomplete_missing_schedule", years=()),
            pricing=d_pricing,
        )

        with localcontext() as ctx:
            ctx.prec = 60
            assert Decimal(api_run["loan_schedule"]["total_interest"]) == d_sched.total_interest
            assert (
                Decimal(api_run["credit_risk"]["multi_period_ecl"]["total_undiscounted_el"])
                == d_ecl.total_undiscounted_el
            )
            assert Decimal(api_run["raroc"]) == d_pricing.proposed_profitability.raroc
            assert Decimal(api_run["break_even_rate"]) == d_pricing.break_even_rate
            assert Decimal(api_run["target_raroc_rate"]) == d_pricing.target_raroc_rate
            assert api_run["recommendation_status"] == d_rec.status == "insufficient_information"
            assert api_run["max_affordable_borrowing"] is None
            assert api_run["recommendation"]["is_autonomous_approval"] is False
    finally:
        engine.dispose()
