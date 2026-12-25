"""Persistence, versioning, immutability, concurrency and parity tests for Phase 4 D1."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from alembic import command
from backend.app.analysis.credit import (
    BorrowingCapacityInput,
    CreditAssessment,
    ProposedFacility,
    assess_creditworthiness,
)
from backend.app.analysis.credit_recommendation import (
    CreditRecommendation,
    build_credit_recommendation,
)
from backend.app.analysis.credit_risk import multi_period_expected_loss
from backend.app.analysis.forecast import Input
from backend.app.analysis.loan_pricing import (
    BankEconomicsInput,
    LoanPricingResult,
    pricing_sensitivity,
    solve_loan_pricing,
)
from backend.app.analysis.loan_structuring import (
    AffordabilityResult,
    LoanSchedule,
    LoanTerms,
    build_amortization_schedule,
)
from backend.app.db.base import Base
from backend.app.db.credit_repository import (
    CREDIT_ENGINE_VERSION,
    append_credit_config_version,
    create_credit_config,
    get_credit_assessment_run,
    get_credit_config,
    list_credit_assessment_runs,
    persist_credit_assessment_run,
)
from backend.app.db.models import (
    AuditEvent,
    CreditAssessmentRun,
    CreditConfig,
    CreditConfigVersion,
)
from backend.app.db.repository import get_or_create_company
from backend.app.schemas.analysis import Basis


def _in(value, note="Synthetic Phase 4 D1 test"):
    return Input(
        value=value, source="manual", status="user_supplied", methodology=note
    )


def _synthetic_credit_bundle():
    basis = Basis(
        company="Synthetic D1 Credit Corp",
        scope="consolidated",
        standard="IND AS",
        currency="INR",
    )
    borrowing_input = BorrowingCapacityInput(
        min_dscr=_in("1.25"),
        min_interest_coverage=_in("2.50"),
        max_debt_to_ebitda=_in("3.50"),
        min_operating_cash=_in("10"),
        proposed_facility=ProposedFacility(
            annual_interest_rate=_in("0.08"),
            tenure_years=5,
            repayment_convention="straight_line_annual",
        ),
        existing_debt=_in("100"),
        existing_principal_service=_in("20"),
        existing_interest_service=_in("10"),
        existing_lease_obligations=_in("0"),
        cfads_amount=_in("120"),
        cfads_is_proxy=False,
        ebitda_amount=_in("150"),
        ebitda_is_proxy=False,
        ebit_amount=_in("120"),
        projected_closing_cash_before_new_debt=_in("50"),
    )
    credit = assess_creditworthiness(
        basis=basis,
        period_end=date(2025, 3, 31),
        direct_metrics={
            "current_ratio": (Decimal("2.2"), False, "synthetic"),
            "debt_to_equity_incl_leases": (Decimal("0.3"), False, "synthetic"),
            "debt_to_ebitda_proxy": (Decimal("0.8"), False, "synthetic"),
            "net_profit_margin": (Decimal("0.18"), False, "synthetic"),
            "cfo_to_pat": (Decimal("1.1"), False, "synthetic"),
            "cfo_to_debt": (Decimal("0.5"), False, "synthetic"),
            "interest_coverage_proxy": (Decimal(10), False, "synthetic"),
            "dscr": (Decimal("2.5"), False, "synthetic"),
        },
        borrowing_input=borrowing_input,
    )
    terms = LoanTerms(
        principal=Decimal(1000),
        annual_interest_rate=Decimal("0.10"),
        tenure_months=24,
        frequency="quarterly",
        origination_date=date(2025, 3, 31),
        structure="equal_principal",
        upfront_fee=Decimal(10),
    )
    schedule = build_amortization_schedule(terms)
    affordability = AffordabilityResult(status="affordable_no_breaches", years=())
    ecl = multi_period_expected_loss(
        exposures=(Decimal(1000), Decimal(500)),
        pd_values=(Decimal("0.012345678901"), Decimal("0.015")),
        pd_basis="conditional_hazard",
        lgd_values=(Decimal("0.45"), Decimal("0.45")),
        discount_rates=(Decimal("0.08"), Decimal("0.08")),
    )
    econ = BankEconomicsInput(
        cost_of_funds_rate=_in("0.06"),
        annual_operating_cost=_in("5"),
        pd_values=(Decimal("0.012345678901"), Decimal("0.015")),
        pd_basis="conditional_hazard",
        lgd_values=(Decimal("0.45"), Decimal("0.45")),
        tax_rate=_in("0.25"),
        economic_capital_ratio=_in("0.10"),
        cost_of_capital_rate=_in("0.12"),
        target_raroc=_in("0.15"),
        discount_rate=_in("0.08"),
    )
    pricing = solve_loan_pricing(terms, econ)
    sens_rows = pricing_sensitivity(
        terms,
        econ,
        "cost_of_funds_rate",
        [Decimal("0.05"), Decimal("0.06"), Decimal("0.07")],
    )
    sensitivity = {
        "parameter": "cost_of_funds_rate",
        "rows": [r.model_dump(mode="json") for r in sens_rows],
    }
    recommendation = build_credit_recommendation(
        credit=credit, affordability=affordability, pricing=pricing
    )
    risk_payload = {
        "ecl": ecl.model_dump(mode="json"),
        "high_precision_probe": "12345678901234567890.01234567890123456789",
    }
    return {
        "basis": basis,
        "terms": terms,
        "credit": credit,
        "schedule": schedule,
        "affordability": affordability,
        "risk": risk_payload,
        "econ": econ,
        "pricing": pricing,
        "sensitivity": sensitivity,
        "recommendation": recommendation,
    }


def _incomplete_credit_bundle():
    basis = Basis(
        company="Incomplete D1 Corp",
        scope="consolidated",
        standard="IND AS",
        currency="INR",
    )
    return assess_creditworthiness(
        basis=basis,
        period_end=date(2025, 3, 31),
        direct_metrics={"current_ratio": (Decimal("1.5"), False, "synthetic")},
        borrowing_input=None,
    )


def test_credit_persistence_parity_dedup_versioning_and_orm_guards():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    bundle = _synthetic_credit_bundle()
    credit = bundle["credit"]
    schedule = bundle["schedule"]
    affordability = bundle["affordability"]
    pricing = bundle["pricing"]
    recommendation = bundle["recommendation"]

    with Session(engine) as session:
        company, _ = get_or_create_company(session, bundle["basis"].company)
        cfg, v1 = create_credit_config(
            session,
            company_id=company.id,
            name="FY2025 Credit Assessment",
            scope="consolidated",
            standard="IND AS",
            currency="INR",
            period_end=date(2025, 3, 31),
            thresholds={"min_dscr": "1.25", "max_debt_to_ebitda": "3.50"},
            existing_debt_schedule={"principal": "20", "interest": "10", "leases": "0"},
            proposed_loan=bundle["terms"].model_dump(mode="json"),
            covenants={"min_dscr": "1.25"},
            risk_and_collateral={"pd_basis": "conditional_hazard", "collateral": None},
            economics=bundle["econ"].model_dump(mode="json"),
            scenarios=[{"name": "Base", "kind": "base"}],
            change_reason="Initial synthetic credit config",
        )
        run1, created = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=credit,
            loan_schedule=schedule,
            affordability=affordability,
            credit_risk=bundle["risk"],
            pricing=pricing,
            sensitivity=bundle["sensitivity"],
            recommendation=recommendation,
            idempotency_key="credit-1",
        )
        assert created is True

        # Retry deduplication by idempotency key and canonical SHA
        dup_key, created_key = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=credit,
            loan_schedule=schedule,
            affordability=affordability,
            credit_risk=bundle["risk"],
            pricing=pricing,
            sensitivity=bundle["sensitivity"],
            recommendation=recommendation,
            idempotency_key="credit-1",
        )
        dup_sha, created_sha = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=credit,
            loan_schedule=schedule,
            affordability=affordability,
            credit_risk=bundle["risk"],
            pricing=pricing,
            sensitivity=bundle["sensitivity"],
            recommendation=recommendation,
        )
        assert dup_key.id == run1.id and created_key is False
        assert dup_sha.id == run1.id and created_sha is False

        # Conflicting idempotency key reuse must raise ValueError
        with pytest.raises(ValueError, match="different credit assessment inputs"):
            persist_credit_assessment_run(
                session,
                company_id=company.id,
                config_version=v1,
                credit_assessment=credit,
                engine_version="different-engine",
                idempotency_key="credit-1",
            )

        # Persist incomplete run verifying NULL/unavailable preservation
        incomplete_credit = _incomplete_credit_bundle()
        null_run, null_created = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=incomplete_credit,
            idempotency_key="credit-incomplete",
        )
        assert null_created is True
        assert null_run.aggregate_status == "incomplete"
        assert null_run.aggregate_score is None
        assert null_run.max_affordable_borrowing is None
        assert null_run.total_expected_credit_loss is None
        assert null_run.raroc is None
        assert null_run.break_even_rate is None
        assert null_run.target_raroc_rate is None
        assert null_run.recommendation_status is None
        assert null_run.loan_schedule_json is None
        assert null_run.pricing_json is None

        # Append v2 without altering v1 or run1
        v2 = append_credit_config_version(
            session,
            config_id=cfg.id,
            thresholds={"min_dscr": "1.40", "max_debt_to_ebitda": "3.00"},
            existing_debt_schedule={"principal": "20", "interest": "10", "leases": "0"},
            proposed_loan=bundle["terms"].model_dump(mode="json"),
            covenants={"min_dscr": "1.40"},
            risk_and_collateral={"pd_basis": "conditional_hazard", "collateral": None},
            economics=bundle["econ"].model_dump(mode="json"),
            scenarios=[{"name": "Base", "kind": "base"}],
            change_reason="Tightened illustrative DSCR threshold",
        )
        session.commit()

        assert v2.version == 2 and v2.supersedes_id == v1.id
        _, versions = get_credit_config(session, cfg.id)
        assert [v.version for v in versions] == [1, 2]
        assert versions[0].config_sha256 != versions[1].config_sha256
        assert versions[0].thresholds_json["min_dscr"] == "1.25"

        # Direct-engine vs persisted-result parity (60-digit engine context)
        reloaded = get_credit_assessment_run(session, run1.id)
        assert reloaded.engine_version == CREDIT_ENGINE_VERSION
        with localcontext() as ctx:
            ctx.prec = 60
            assert (
                CreditAssessment.model_validate(reloaded.credit_assessment_json)
                == credit
            )
            assert (
                LoanSchedule.model_validate(reloaded.loan_schedule_json) == schedule
            )
            assert (
                AffordabilityResult.model_validate(reloaded.affordability_json)
                == affordability
            )
            assert LoanPricingResult.model_validate(reloaded.pricing_json) == pricing
            assert (
                CreditRecommendation.model_validate(reloaded.recommendation_json)
                == recommendation
            )
            assert reloaded.raroc == pricing.proposed_profitability.raroc
            assert (
                reloaded.total_expected_credit_loss
                == pricing.proposed_profitability.total_expected_credit_loss
            )
            assert reloaded.break_even_rate == pricing.break_even_rate
            assert reloaded.target_raroc_rate == pricing.target_raroc_rate
            assert (
                Decimal(reloaded.credit_risk_json["high_precision_probe"])
                == Decimal("12345678901234567890.01234567890123456789")
            )

        assert len(list_credit_assessment_runs(session, company_id=company.id)) == 2
        assert len(list_credit_assessment_runs(session, config_id=cfg.id)) == 2
        # Audit events: config_created + run1 + null_run + config_versioned
        assert session.query(AuditEvent).count() == 4
        assert len(reloaded.disclosures_json) >= 5

        # ORM immutability guards block UPDATE and DELETE
        v1.change_reason = "tampered"
        with pytest.raises(ValueError, match="append-only"):
            session.flush()
        session.rollback()

        with pytest.raises(ValueError, match="append-only"):
            session.delete(session.get(CreditAssessmentRun, run1.id))
            session.flush()
        session.rollback()


def test_credit_atomic_rollback_leaves_no_orphan_records():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    bundle = _synthetic_credit_bundle()
    with Session(engine) as session:
        company, _ = get_or_create_company(session, "Credit Rollback Co")
        session.commit()
        try:
            _, v1 = create_credit_config(
                session,
                company_id=company.id,
                name="Rollback Config",
                scope="consolidated",
                standard="IND AS",
                currency="INR",
                period_end=date(2025, 3, 31),
                thresholds={"min_dscr": "1.25"},
                change_reason="Atomic rollback test",
            )
            persist_credit_assessment_run(
                session,
                company_id=company.id,
                config_version=v1,
                credit_assessment=bundle["credit"],
            )
            raise RuntimeError("Simulated mid-transaction failure")
        except RuntimeError:
            session.rollback()
        assert session.query(CreditConfig).count() == 0
        assert session.query(CreditConfigVersion).count() == 0
        assert session.query(CreditAssessmentRun).count() == 0
        assert session.query(AuditEvent).count() == 0


def test_live_postgresql_d1_migration_triggers_and_concurrency():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0004_forecast_valuation")
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    bundle = _synthetic_credit_bundle()
    credit = bundle["credit"]
    pricing = bundle["pricing"]

    with Session(engine) as session:
        company, _ = get_or_create_company(session, "PG D1 Credit Corp")
        cc, v1 = create_credit_config(
            session,
            company_id=company.id,
            name="PG D1 Base",
            scope="consolidated",
            standard="IND AS",
            currency="INR",
            period_end=date(2025, 3, 31),
            thresholds={"min_dscr": "1.25"},
            existing_debt_schedule={"principal": "20", "interest": "10", "leases": "0"},
            proposed_loan=bundle["terms"].model_dump(mode="json"),
            economics=bundle["econ"].model_dump(mode="json"),
            change_reason="PG D1 live verification",
        )
        run, created = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=credit,
            loan_schedule=bundle["schedule"],
            affordability=bundle["affordability"],
            credit_risk=bundle["risk"],
            pricing=pricing,
            sensitivity=bundle["sensitivity"],
            recommendation=bundle["recommendation"],
            idempotency_key="pg-credit-key",
        )
        null_run, null_created = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=_incomplete_credit_bundle(),
            idempotency_key="pg-credit-null",
        )
        session.commit()
        assert created is True and null_created is True
        original_json = run.credit_assessment_json

        # Exact high-precision Decimal round-trip in PG NUMERIC and JSON payloads
        reloaded = session.get(CreditAssessmentRun, run.id)
        with localcontext() as ctx:
            ctx.prec = 60
            assert reloaded.raroc == pricing.proposed_profitability.raroc
            assert (
                Decimal(reloaded.pricing_json["proposed_profitability"]["raroc"])
                == reloaded.raroc
            )
            assert (
                reloaded.total_expected_credit_loss
                == pricing.proposed_profitability.total_expected_credit_loss
            )
            assert reloaded.break_even_rate == pricing.break_even_rate
            assert reloaded.target_raroc_rate == pricing.target_raroc_rate
            assert (
                Decimal(reloaded.credit_risk_json["high_precision_probe"])
                == Decimal("12345678901234567890.01234567890123456789")
            )
        reloaded_null = session.get(CreditAssessmentRun, null_run.id)
        assert reloaded_null.aggregate_score is None
        assert reloaded_null.raroc is None
        assert reloaded_null.loan_schedule_json is None

        # Raw SQL UPDATE and DELETE blocked by PostgreSQL append-only triggers
        for table, row_id, update_sql in (
            (
                "credit_config_versions",
                v1.id,
                "UPDATE credit_config_versions SET change_reason = 'tampered' WHERE id = :id",
            ),
            (
                "credit_assessment_runs",
                run.id,
                "UPDATE credit_assessment_runs SET engine_version = 'tampered' WHERE id = :id",
            ),
        ):
            with pytest.raises(Exception, match="append-only"):
                session.execute(text(update_sql), {"id": row_id})
            session.rollback()
            with pytest.raises(Exception, match="append-only"):
                session.execute(
                    text(f"DELETE FROM {table} WHERE id = :id"), {"id": row_id}
                )
            session.rollback()

        # Conflicting idempotency key reuse fails loudly
        with pytest.raises(ValueError, match="different credit assessment inputs"):
            persist_credit_assessment_run(
                session,
                company_id=company.id,
                config_version=v1,
                credit_assessment=credit,
                engine_version="other-engine",
                idempotency_key="pg-credit-key",
            )

        # Concurrent config versioning serializes cleanly via SELECT ... FOR UPDATE
        def _append_concurrent(idx):
            with Session(engine) as s:
                ver = append_credit_config_version(
                    s,
                    config_id=cc.id,
                    thresholds={"min_dscr": f"1.{25 + idx}"},
                    change_reason=f"Concurrent update {idx}",
                )
                s.commit()
                return ver.version, ver.supersedes_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(_append_concurrent, (1, 2)))
        assert [v for v, _ in results] == [2, 3]
        assert results[0][1] == v1.id and results[1][1] is not None

        # Concurrent run persistence deduplicates cleanly without duplicate rows
        def _persist_concurrent(_idx):
            with Session(engine) as s:
                v_ref = s.get(CreditConfigVersion, v1.id)
                r, was_created = persist_credit_assessment_run(
                    s,
                    company_id=company.id,
                    config_version=v_ref,
                    credit_assessment=credit,
                    loan_schedule=bundle["schedule"],
                    affordability=bundle["affordability"],
                    credit_risk=bundle["risk"],
                    pricing=pricing,
                    sensitivity=bundle["sensitivity"],
                    recommendation=bundle["recommendation"],
                )
                s.commit()
                return r.id, was_created

        with ThreadPoolExecutor(max_workers=2) as pool:
            dedup = list(pool.map(_persist_concurrent, (1, 2)))
        assert dedup[0][0] == dedup[1][0] == run.id
        assert all(not was_created for _, was_created in dedup)

        # Reproducibility: v1 run JSON remains untouched after v2/v3 appended
        session.expire_all()
        assert session.get(CreditAssessmentRun, run.id).credit_assessment_json == original_json


def test_wipro_local_hypothetical_credit_persistence_parity():
    wipro_path = Path("data/analysis/d1/wipro_indas_fy2025_output.json")
    if not wipro_path.exists():
        pytest.skip("Ignored local Wipro D1 output file not present")

    data = json.loads(wipro_path.read_text(encoding="utf-8"))
    basis = Basis.model_validate(data["basis"])
    y0_is = data["base_forecast"]["years"][0]["income_statement"]
    y0_bs = data["base_forecast"]["years"][0]["balance_sheet"]
    ebit = Decimal(y0_is["operating_profit"])
    interest = Decimal(y0_is["interest"])
    dep = Decimal(y0_is["depreciation"])
    ebitda_proxy = ebit + dep
    closing_debt = Decimal(y0_bs["debt"])
    closing_cash = Decimal(y0_bs["cash"])

    # Strictly hypothetical credit assessment: missing debt schedules, PD, LGD and collateral remain unavailable
    credit = assess_creditworthiness(
        basis=basis,
        period_end=date.fromisoformat(data["opening_end"]),
        direct_metrics={
            "debt_to_ebitda_proxy": (closing_debt / ebitda_proxy, True, "wipro_d1_y1_forecast"),
            "interest_coverage_proxy": (ebit / interest, True, "wipro_d1_y1_forecast"),
        },
        borrowing_input=BorrowingCapacityInput(
            min_dscr=_in("1.25", "Illustrative threshold"),
            min_interest_coverage=_in("2.50", "Illustrative threshold"),
            max_debt_to_ebitda=_in("3.50", "Illustrative threshold"),
            min_operating_cash=_in("0", "Illustrative threshold"),
            proposed_facility=ProposedFacility(
                annual_interest_rate=_in("0.0828", "Illustrative FY2025 implied rate"),
                tenure_years=5,
                repayment_convention="straight_line_annual",
            ),
            existing_debt=_in(closing_debt, "Wipro D1 Y1 forecast debt"),
            existing_principal_service=None,
            existing_interest_service=_in(interest, "Wipro D1 Y1 forecast interest"),
            existing_lease_obligations=None,
            cfads_amount=None,
            cfads_is_proxy=True,
            ebitda_amount=_in(ebitda_proxy, "Wipro D1 Y1 EBITDA proxy"),
            ebitda_is_proxy=True,
            ebit_amount=_in(ebit, "Wipro D1 Y1 EBIT"),
            projected_closing_cash_before_new_debt=_in(closing_cash, "Wipro D1 Y1 cash"),
        ),
    )
    rec = build_credit_recommendation(
        credit=credit,
        affordability=AffordabilityResult(status="incomplete_missing_schedule", years=()),
        pricing=None,
    )

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        company, _ = get_or_create_company(session, basis.company)
        _, v1 = create_credit_config(
            session,
            company_id=company.id,
            name="Hypothetical Wipro D1 Credit Check",
            scope=basis.scope,
            standard=basis.standard,
            currency=basis.currency,
            period_end=date.fromisoformat(data["opening_end"]),
            thresholds={"min_dscr": "1.25", "source": "illustrative"},
            existing_debt_schedule={
                "existing_principal_service": None,
                "existing_lease_obligations": None,
            },
            risk_and_collateral={"pd": None, "lgd": None, "collateral": None},
            change_reason="Local hypothetical Wipro D1 persistence parity check",
        )
        run, created = persist_credit_assessment_run(
            session,
            company_id=company.id,
            config_version=v1,
            credit_assessment=credit,
            credit_risk={"pd": None, "lgd": None, "collateral": None, "source": "unavailable"},
            recommendation=rec,
        )
        session.commit()
        assert created is True
        reloaded = get_credit_assessment_run(session, run.id)
        assert reloaded.max_affordable_borrowing is None
        assert reloaded.recommendation_status == "insufficient_information"
        assert reloaded.credit_risk_json["pd"] is None
        assert reloaded.credit_risk_json["collateral"] is None
        with localcontext() as ctx:
            ctx.prec = 60
            assert type(credit).model_validate(reloaded.credit_assessment_json) == credit
            assert (
                CreditRecommendation.model_validate(reloaded.recommendation_json).is_autonomous_approval
                is False
            )
