"""Persistence, versioning, immutability and migration tests for Block D2."""

import os
from datetime import date
from decimal import Decimal

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from alembic import command
from backend.app.analysis.forecast import (
    Forecast,
    HistoricalInputs,
    Input,
)
from backend.app.analysis.forecast_scenarios import (
    Scenario,
    SensitivityAxis,
    compare_scenarios,
    illustrative_scenarios,
    sensitivity,
)
from backend.app.analysis.valuation import (
    TerminalInputs,
    ValuationAxis,
    WaccInputs,
    dcf_sensitivity,
    dcf_valuation,
    valuation_readiness,
)
from backend.app.db.base import Base
from backend.app.db.forecast_repository import (
    append_forecast_config_version,
    create_forecast_config,
    get_forecast_config,
    get_forecast_run,
    list_forecast_runs,
    list_valuation_runs,
    persist_forecast_run,
    persist_valuation_run,
)
from backend.app.db.models import AuditEvent, ForecastConfigVersion, ValuationRun
from backend.app.db.repository import get_or_create_company
from backend.app.schemas.analysis import Basis


def _manual(value, note="Synthetic D2 test"):
    return Input(
        value=value,
        source="manual",
        status="user_supplied",
        methodology=note,
    )


def _synthetic_bundle():
    basis = Basis(
        company="Synthetic D2 Corp",
        scope="consolidated",
        standard="IND AS",
        currency="INR",
    )
    history = HistoricalInputs(
        basis=basis,
        end=date(2025, 3, 31),
        opening={},
        suggestions={},
        unavailable={},
    )
    opening = {
        k: _manual(v)
        for k, v in {
            "revenue": "100.123456789",
            "cash": 20,
            "receivables": 0,
            "inventory": 0,
            "fixed_assets": 100,
            "payables": 0,
            "debt": 40,
            "retained_earnings": 20,
            "total_assets": "120",
            "total_liabilities": 40,
            "total_equity": 80,
        }.items()
    }
    annual_row = {
        k: _manual(v)
        for k, v in {
            "revenue_growth": "0.05",
            "operating_margin_before_depreciation": ".30",
            "cost_of_sales_share": ".40",
            "tax_rate": ".25",
            "capex_share": ".10",
            "depreciation_rate": ".10",
            "receivable_days": 0,
            "inventory_days": 0,
            "payable_days": 0,
            "closing_debt": 40,
            "interest_rate": ".05",
            "dividend_payout": 0,
        }.items()
    }
    annual = (annual_row, annual_row, annual_row)
    base_scenario = Scenario(name="Base", kind="base", annual=annual)
    scenarios = tuple(s for s in illustrative_scenarios(base_scenario) if s.kind != "custom")
    results = compare_scenarios(
        history, scenarios, opening_overrides=opening, minimum_cash=[5, 5, 5]
    )
    sens = sensitivity(
        history,
        base_scenario,
        [SensitivityAxis(assumption="revenue_growth", start=0, stop=".1", step=".05", year=1)],
        "closing_cash",
        year=1,
        opening_overrides=opening,
    )
    wacc = WaccInputs(
        equity_weight=_manual(".8"),
        debt_weight=_manual(".2"),
        cost_of_equity=_manual(".11"),
        cost_of_debt=_manual(".08"),
        tax_rate=_manual(".25"),
    )
    terminal = TerminalInputs(method="perpetual_growth", terminal_growth=_manual(".02"))
    dcf = dcf_valuation(results[0].forecast, wacc, terminal)
    dcf_sens = dcf_sensitivity(
        results[0].forecast,
        ValuationAxis(start=".08", stop=".10", step=".02"),
        ValuationAxis(start=".02", stop=".04", step=".02"),
        base_enterprise_value=dcf.enterprise_value,
    )
    val_ready = valuation_readiness(
        history, results[0].forecast, wacc=wacc, terminal=terminal
    )
    return history, opening, annual, scenarios, results, sens, wacc, terminal, dcf, dcf_sens, val_ready


def test_forecast_and_valuation_persistence_parity_and_immutability():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    (
        history,
        opening,
        annual,
        scenarios,
        results,
        sens,
        wacc,
        terminal,
        dcf,
        dcf_sens,
        val_ready,
    ) = _synthetic_bundle()

    with Session(engine) as session:
        company, _ = get_or_create_company(session, "Synthetic D2 Corp")
        cfg, v1 = create_forecast_config(
            session,
            company_id=company.id,
            name="FY2025 Base Model",
            history=history,
            opening_overrides=opening,
            annual_assumptions=annual,
            scenarios=scenarios,
            minimum_cash=[Decimal(5), Decimal(5), Decimal(5)],
            change_reason="Initial synthetic config",
        )
        run1, created = persist_forecast_run(
            session,
            config_version=v1,
            scenario_results=results,
            sensitivities={"Base": sens},
            idempotency_key="retry-1",
        )
        assert created is True
        # Deduplication via idempotency key and canonical SHA
        run_dup_key, created_key = persist_forecast_run(
            session,
            config_version=v1,
            scenario_results=results,
            sensitivities={"Base": sens},
            idempotency_key="retry-1",
        )
        run_dup_sha, created_sha = persist_forecast_run(
            session,
            config_version=v1,
            scenario_results=results,
            sensitivities={"Base": sens},
        )
        assert run_dup_key.id == run1.id and created_key is False
        assert run_dup_sha.id == run1.id and created_sha is False

        # Append v2 without altering v1 or run1
        annual_v2 = (
            annual[0] | {"revenue_growth": _manual("0.08")},
            annual[1],
            annual[2],
        )
        v2 = append_forecast_config_version(
            session,
            config_id=cfg.id,
            history=history,
            opening_overrides=opening,
            annual_assumptions=annual_v2,
            scenarios=scenarios,
            change_reason="Updated growth assumption",
        )
        session.commit()

        assert v2.version == 2 and v2.supersedes_id == v1.id
        _, versions = get_forecast_config(session, cfg.id)
        assert [v.version for v in versions] == [1, 2]
        assert versions[0].config_sha256 != versions[1].config_sha256

        # Direct-engine vs persisted-result parity + exact Decimal round-trip
        fetched_run, scen_rows = get_forecast_run(session, run1.id)
        assert fetched_run.id == run1.id
        assert {r.scenario_kind for r in scen_rows} == {"base", "optimistic", "pessimistic"}
        base_row = next(r for r in scen_rows if r.scenario_kind == "base")
        assert Forecast.model_validate(base_row.forecast_json) == results[0].forecast
        assert base_row.sensitivity_json is not None

        # Persist valuation run preserving NULL equity/per-share values
        val_run, v_created = persist_valuation_run(
            session,
            company_id=company.id,
            currency="INR",
            valuation_nature="illustrative_scenario_based",
            assumptions={"wacc": wacc.model_dump(mode="json"), "terminal": terminal.model_dump(mode="json")},
            readiness=val_ready,
            dcf=dcf,
            sensitivity=dcf_sens,
            forecast_run_id=run1.id,
            scenario_result_id=base_row.id,
            idempotency_key="val-1",
        )
        assert v_created is True
        assert val_run.enterprise_value == dcf.enterprise_value
        assert val_run.equity_value is None
        assert val_run.implied_value_per_share is None
        val_dup, v_dup_created = persist_valuation_run(
            session,
            company_id=company.id,
            currency="INR",
            valuation_nature="illustrative_scenario_based",
            assumptions={"wacc": wacc.model_dump(mode="json"), "terminal": terminal.model_dump(mode="json")},
            readiness=val_ready,
            dcf=dcf,
            forecast_run_id=run1.id,
            scenario_result_id=base_row.id,
            idempotency_key="val-1",
        )
        assert val_dup.id == val_run.id and v_dup_created is False
        assert len(list_forecast_runs(session, config_id=cfg.id)) == 1
        assert len(list_valuation_runs(session, company_id=company.id)) == 1
        assert session.query(AuditEvent).count() == 4
        session.commit()

        # ORM immutability guards
        v1.change_reason = "tampered"
        with pytest.raises(ValueError, match="append-only"):
            session.flush()
        session.rollback()

        with pytest.raises(ValueError, match="append-only"):
            session.delete(session.get(ValuationRun, val_run.id))
            session.flush()
        session.rollback()


def test_atomic_rollback_leaves_no_orphan_records():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    history, opening, annual, scenarios, _, _, *_ = _synthetic_bundle()
    with Session(engine) as session:
        company, _ = get_or_create_company(session, "Rollback Co")
        session.commit()
        try:
            create_forecast_config(
                session,
                company_id=company.id,
                name="Bad Config",
                history=history,
                opening_overrides=opening,
                annual_assumptions=annual,
                scenarios=scenarios,
                change_reason="Test rollback",
            )
            raise RuntimeError("Simulated mid-transaction failure")
        except RuntimeError:
            session.rollback()
        assert session.query(ForecastConfigVersion).count() == 0
        assert session.query(AuditEvent).count() == 0


def test_live_postgresql_d2_migration_and_triggers():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0003_processing_worker")
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    (
        history,
        opening,
        annual,
        scenarios,
        results,
        sens,
        wacc,
        terminal,
        dcf,
        dcf_sens,
        val_ready,
    ) = _synthetic_bundle()

    with Session(engine) as session:
        company, _ = get_or_create_company(session, "PG D2 Test Corp")
        _fc_cfg, v1 = create_forecast_config(
            session,
            company_id=company.id,
            name="PG D2 Base",
            history=history,
            opening_overrides=opening,
            annual_assumptions=annual,
            scenarios=scenarios,
            monetary_quantum=Decimal("0.0000000001"),
            change_reason="PG D2 live test",
        )
        run, created = persist_forecast_run(
            session,
            config_version=v1,
            scenario_results=results,
            sensitivities={"Base": sens},
            idempotency_key="pg-fc-key",
        )
        base_row = next(
            r for r in get_forecast_run(session, run.id)[1] if r.scenario_kind == "base"
        )
        val_run, v_created = persist_valuation_run(
            session,
            company_id=company.id,
            currency="INR",
            valuation_nature="illustrative_scenario_based",
            assumptions={"wacc": wacc.model_dump(mode="json"), "terminal": terminal.model_dump(mode="json")},
            readiness=val_ready,
            dcf=dcf,
            sensitivity=dcf_sens,
            forecast_run_id=run.id,
            scenario_result_id=base_row.id,
        )
        session.commit()
        assert created is True and v_created is True

        # Exact Decimal round-trip from PostgreSQL unconstrained NUMERIC
        fetched_v1 = session.get(ForecastConfigVersion, v1.id)
        assert fetched_v1.monetary_quantum == Decimal("0.0000000001")
        assert session.get(ValuationRun, val_run.id).enterprise_value == dcf.enterprise_value
        assert session.get(ValuationRun, val_run.id).equity_value is None

        # PostgreSQL triggers reject raw SQL UPDATE and DELETE on all 4 immutable tables
        for table, row_id, update_sql in (
            (
                "forecast_config_versions",
                v1.id,
                "UPDATE forecast_config_versions SET change_reason = 'tampered' WHERE id = :id",
            ),
            (
                "forecast_runs",
                run.id,
                "UPDATE forecast_runs SET engine_version = 'tampered' WHERE id = :id",
            ),
            (
                "forecast_scenario_results",
                base_row.id,
                "UPDATE forecast_scenario_results SET scenario_name = 'tampered' WHERE id = :id",
            ),
            (
                "valuation_runs",
                val_run.id,
                "UPDATE valuation_runs SET valuation_nature = 'tampered' WHERE id = :id",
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

        # Idempotency key reuse with different inputs must fail loudly
        with pytest.raises(ValueError, match="different forecast inputs"):
            persist_forecast_run(
                session,
                config_version=v1,
                scenario_results=results,
                idempotency_key="pg-fc-key",
                engine_version="other-engine",
            )
        # Verify exact Decimal in serialized JSON matches indexed column
        reloaded_val = session.get(ValuationRun, val_run.id)
        assert Decimal(reloaded_val.dcf_json["enterprise_value"]) == reloaded_val.enterprise_value
        assert Decimal(reloaded_val.dcf_json["wacc"]) == reloaded_val.wacc

        # Concurrent run persistence and config versioning on separate sessions
        from concurrent.futures import ThreadPoolExecutor

        def _append_concurrent(_idx):
            with Session(engine) as s:
                ver = append_forecast_config_version(
                    s,
                    config_id=_fc_cfg.id,
                    history=history,
                    opening_overrides=opening,
                    annual_assumptions=annual,
                    scenarios=scenarios,
                    change_reason=f"Concurrent update {_idx}",
                )
                s.commit()
                return ver.version

        with ThreadPoolExecutor(max_workers=2) as pool:
            versions = sorted(pool.map(_append_concurrent, (1, 2)))
        assert versions == [2, 3]

        def _persist_concurrent(_idx):
            with Session(engine) as s:
                v_ref = s.get(ForecastConfigVersion, v1.id)
                r, was_created = persist_forecast_run(
                    s,
                    config_version=v_ref,
                    scenario_results=results,
                    sensitivities={"Base": sens},
                )
                s.commit()
                return r.id, was_created

        with ThreadPoolExecutor(max_workers=2) as pool:
            concurrent_runs = list(pool.map(_persist_concurrent, (1, 2)))
        assert concurrent_runs[0][0] == concurrent_runs[1][0] == run.id
        assert all(not c for _, c in concurrent_runs)
