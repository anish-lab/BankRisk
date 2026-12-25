"""Unified advisory persistence and PostgreSQL concurrency benchmarks."""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Numeric, create_engine, func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_corporate_financing import allocation, financing
from test_counterfactual_credit import grid, terms
from test_deal_structuring import ORIGIN, assumption
from test_deal_structuring import request as deal_request

from alembic import command
from backend.app.analysis.corporate_financing import compare_financing
from backend.app.analysis.counterfactual_credit import AdvisorRequest, advise_credit
from backend.app.analysis.deal_structuring import GridRange, search_deals
from backend.app.analysis.forecast import HistoricalInputs
from backend.app.db.advisory_repository import (
    AdvisorySources,
    append_advisory_version,
    create_advisory_config,
    get_advisory_alternative,
    get_advisory_candidate,
    get_advisory_run,
    get_advisory_version,
    list_advisory_configs,
    list_advisory_runs,
    list_advisory_versions,
    load_advisory_inputs,
    load_advisory_result,
    persist_advisory_run,
)
from backend.app.db.credit_repository import create_credit_config
from backend.app.db.forecast_repository import (
    create_forecast_config,
    persist_forecast_run,
)
from backend.app.db.models import (
    AdvisoryConfig,
    AdvisoryRun,
    AdvisoryRunKey,
    AnalysisRun,
    AuditEvent,
    Company,
    CreditAssessmentRun,
    User,
)

D = Decimal


def alembic(connection):
    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = connection
    return cfg


@pytest.fixture
def sqlite(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'advisory.sqlite').as_posix()}")
    with engine.begin() as conn:
        command.upgrade(alembic(conn), "head")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def postgres():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start isolated PostgreSQL")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            command.upgrade(alembic(conn), "head")
        yield engine
    finally:
        engine.dispose()


def company_actor(session, name="Synthetic"):
    company = session.scalar(select(Company).where(Company.legal_name == name))
    if company is None:
        company = Company(legal_name=name, reporting_currency="INR")
        session.add(company)
    actor = User(
        email=f"{uuid4()}@example.test", password_hash="test-fixture", role="analyst"
    )
    session.add(actor)
    session.flush()
    return company.id, actor.id


def config(session, company_id, mode, inputs, **kwargs):
    return create_advisory_config(
        session,
        company_id=company_id,
        advisory_type=mode,
        inputs=inputs,
        **(
            {
                "name": mode,
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "amount_unit": "synthetic units",
                "period_end": ORIGIN,
            }
            | kwargs
        ),
    )


def benchmark(mode):
    if mode == "deal_structuring":
        inputs = deal_request()
        return inputs, search_deals(inputs)
    if mode == "counterfactual_credit":
        inputs = AdvisorRequest(
            assessment=deal_request(),
            original_terms=terms(),
            permitted=grid(months=GridRange(start=12, stop=24, step=12)),
        )
        return inputs, advise_credit(inputs)
    inputs = financing(allocation(loan=".5", equity=".5"))
    return inputs, compare_financing(inputs)


@pytest.mark.parametrize(
    "mode", ("deal_structuring", "counterfactual_credit", "corporate_financing")
)
def test_typed_roundtrip_lookup_and_feasibility_filter(sqlite, mode):
    inputs, direct = benchmark(mode)
    with Session(sqlite) as s:
        company, actor = company_actor(s)
        header, version = config(s, company, mode, inputs, actor_id=actor)
        run, created = persist_advisory_run(
            s, config_version_id=version.id, result=direct, actor_id=actor
        )
        header_id, run_id = header.id, run.id
        s.commit()
        assert created
    with Session(sqlite) as s:
        run = get_advisory_run(s, run_id)
        restored = load_advisory_result(s, run_id)
        assert restored == direct
        assert run.max_feasible_net_funding == D(120)
        assert (
            run.evaluated == direct.evaluated
            and run.total_search_space >= run.evaluated
        )
        assert "request" not in run.result_json and "inputs" not in run.result_json
        assert (
            list_advisory_configs(s, company_id=company, advisory_type=mode)[0].id
            == header_id
        )
        assert (
            list_advisory_runs(
                s, company_id=company, advisory_type=mode, feasibility="feasible"
            )[0].id
            == run_id
        )
        assert not list_advisory_runs(s, feasibility="invalid")
        if mode == "counterfactual_credit":
            assert get_advisory_candidate(
                s, run_id, 1, group="original"
            ) == direct.original.model_dump(mode="json")
            assert get_advisory_alternative(s, run_id, 1)["resolved"] == list(
                direct.deal_alternatives[0].resolved
            )
            assert restored.deal_alternatives[0].changes[0].revised == D(24)
        else:
            assert get_advisory_candidate(s, run_id, 1) == direct.candidates[
                0
            ].model_dump(mode="json")
            assert get_advisory_alternative(s, run_id, 1) == direct.alternatives[
                0
            ].model_dump(mode="json")


def _forecast_run(session, company_id, inputs, analysis_run_id=None):
    item = inputs.scenarios[0]
    model = item.forecast
    history = HistoricalInputs(
        basis=model.basis, end=ORIGIN, opening={}, suggestions={}, unavailable={}
    )
    _, version = create_forecast_config(
        session,
        company_id=company_id,
        name="Pinned forecast",
        history=history,
        opening_overrides=model.opening,
        annual_assumptions=item.scenario.annual,
        scenarios=(item.scenario,),
        analysis_run_id=analysis_run_id,
    )
    run, _ = persist_forecast_run(
        session, config_version=version, scenario_results=(item,)
    )
    return run.id


def _source_credit(session, company_id, *, scale, forecast_run_id, raroc=None):
    _, version = create_credit_config(
        session,
        company_id=company_id,
        name=f"Referenced credit {scale}",
        scope="consolidated",
        standard="IND AS",
        currency="INR",
        period_end=ORIGIN,
        thresholds={},
        existing_debt_schedule={"_amount_unit": scale},
        forecast_run_id=forecast_run_id,
    )
    run = CreditAssessmentRun(
        company_id=company_id,
        config_version_id=version.id,
        input_sha256="b" * 64,
        engine_version="source-fixture",
        currency="INR",
        period_end=ORIGIN,
        aggregate_status="incomplete",
        credit_assessment_json={},
        disclosures_json=[],
        raroc=raroc,
    )
    session.add(run)
    session.flush()
    return run.id


def test_pin_sources_without_duplicating_linked_forecasts_and_reject_mismatch(sqlite):
    inputs = deal_request().model_copy(update={"amount_unit": "units"})
    with Session(sqlite) as s:
        company, _ = company_actor(s)
        other, _ = company_actor(s, "Other Company")
        prepared_basis = inputs.scenarios[0].forecast.basis.model_dump(mode="json")
        linked_analysis = AnalysisRun(
            run_type="3A",
            status="completed",
            input_hashes_json={
                "snapshot": {
                    "fields": [
                        {
                            "key": {
                                "basis": prepared_basis,
                                "end": ORIGIN.isoformat(),
                            }
                        }
                    ]
                }
            },
        )
        s.add(linked_analysis)
        s.flush()
        forecast_id = _forecast_run(s, company, inputs, linked_analysis.id)
        other_credit = _source_credit(s, other, scale="units", forecast_run_id=None)
        wrong_scale = _source_credit(
            s, company, scale="millions", forecast_run_id=forecast_id
        )
        credit_id = _source_credit(
            s, company, scale="units", forecast_run_id=forecast_id
        )
        sources = AdvisorySources(
            analysis_run_id=linked_analysis.id,
            forecast_run_id=forecast_id,
            credit_run_id=credit_id,
        )
        header, version = config(
            s, company, "deal_structuring", inputs, amount_unit="units", sources=sources
        )
        assert version.inputs_json["scenarios"] == []
        assert version.source_snapshot_json["forecast"]["scenario_ids"]
        assert "scenarios_sha256" in version.source_snapshot_json["forecast"]
        assert version.source_snapshot_json["credit"]["id"] == str(credit_id)
        assert load_advisory_inputs(s, version) == inputs
        assert (
            config(
                s,
                company,
                "deal_structuring",
                inputs.model_copy(update={"scenarios": ()}),
                amount_unit="units",
                sources=sources,
                name="Automatic forecast selection",
            )[1].config_sha256
            == version.config_sha256
        )
        run, _ = persist_advisory_run(
            s, config_version_id=version.id, result=search_deals(inputs)
        )
        assert load_advisory_result(s, run.id) == search_deals(inputs)
        newer = append_advisory_version(
            s,
            config_id=header.id,
            inputs=inputs.model_copy(update={"evaluation_limit": 2}),
            change_reason="Smaller search",
        )
        assert (
            newer.supersedes_id == version.id
            and newer.config_sha256 != version.config_sha256
        )
        assert get_advisory_version(s, header.id).id == newer.id
        assert [row.version for row in list_advisory_versions(s, header.id)] == [2, 1]
        with pytest.raises(ValueError, match="scale"):
            config(
                s,
                company,
                "deal_structuring",
                inputs,
                amount_unit="units",
                sources=AdvisorySources(credit_run_id=wrong_scale),
            )
        with pytest.raises(ValueError, match="different company"):
            config(
                s,
                company,
                "deal_structuring",
                inputs,
                amount_unit="units",
                sources=AdvisorySources(credit_run_id=other_credit),
            )
        with pytest.raises(ValueError, match="normalized currency units"):
            config(
                s,
                company,
                "deal_structuring",
                deal_request(),
                sources=AdvisorySources(forecast_run_id=forecast_id),
            )
        with pytest.raises(ValueError, match="different company"):
            config(
                s,
                other,
                "deal_structuring",
                inputs.model_copy(update={"scenarios": ()}),
                amount_unit="units",
                sources=AdvisorySources(forecast_run_id=forecast_id),
            )
        with pytest.raises(ValueError, match="basis"):
            config(
                s,
                company,
                "deal_structuring",
                inputs.model_copy(update={"scenarios": ()}),
                scope="standalone",
                amount_unit="units",
                sources=sources,
            )
        with pytest.raises(ValueError, match="currency"):
            config(
                s,
                company,
                "deal_structuring",
                inputs,
                currency="USD",
                amount_unit="units",
                sources=sources,
            )
        with pytest.raises(ValueError, match="configuration"):
            persist_advisory_run(
                s, config_version_id=newer.id, result=search_deals(inputs)
            )
        with pytest.raises(ValueError, match="more|differ"):
            wrong = inputs.scenarios[0].model_copy(
                update={
                    "funding": inputs.scenarios[0].funding.model_copy(
                        update={"peak_requirement": D(999)},
                    ),
                }
            )
            append_advisory_version(
                s,
                config_id=header.id,
                inputs=inputs.model_copy(update={"scenarios": (wrong,)}),
                change_reason="Substitute forecast data",
            )


def test_postgresql_migration_roundtrip_preserves_prior_data(postgres):
    sentinel = uuid4()
    exact = D("0.164120498189999999999999999912345678901")
    with postgres.begin() as conn:
        cfg = alembic(conn)
        command.downgrade(cfg, "0005_credit_assessment")
        conn.execute(
            text("""
            INSERT INTO companies (id, legal_name, created_at, updated_at)
            VALUES (:id, :name, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """),
            {"id": sentinel, "name": f"D1 preservation {sentinel}"},
        )
        with Session(bind=conn) as session:
            credit_id = _source_credit(
                session, sentinel, scale="units", forecast_run_id=None, raroc=exact
            )
        command.upgrade(cfg, "head")
        command.check(cfg)
        assert isinstance(
            next(
                col["type"]
                for col in inspect(conn).get_columns("advisory_runs")
                if col["name"] == "max_feasible_net_funding"
            ),
            Numeric,
        )
        command.downgrade(cfg, "0005_credit_assessment")
        assert not inspect(conn).has_table("advisory_runs")
        assert (
            conn.scalar(
                text("SELECT id FROM companies WHERE id = :id"), {"id": sentinel}
            )
            is not None
        )
        command.upgrade(cfg, "head")
        assert (
            conn.scalar(
                text("SELECT id FROM companies WHERE id = :id"), {"id": sentinel}
            )
            is not None
        )
        assert (
            conn.scalar(
                text("SELECT raroc FROM credit_assessment_runs WHERE id = :id"),
                {"id": credit_id},
            )
            == exact
        )
        command.check(cfg)


def test_postgresql_exact_results_truncation_and_immutability(postgres):
    inputs = deal_request()
    huge_grid = inputs.grid.model_copy(
        update={
            "principal": GridRange(start=1, stop="100000000000000000", step=".01"),
        }
    )
    truncated = inputs.model_copy(
        update={"grid": huge_grid, "evaluation_limit": 2, "existing_debt": None}
    )
    direct = search_deals(truncated)
    tiny = D("-.0000000000000000000000000000000000000000000000123")
    benchmark_deal = inputs.model_copy(
        update={
            "economics": inputs.economics.model_copy(
                update={"discount_rate": assumption(-tiny)}
            ),
        }
    )
    # Exact configured negative CFADS must survive independently of a missing value.
    benchmark_deal = benchmark_deal.model_copy(
        update={
            "explicit_cfads": {
                "Base": {inputs.scenarios[0].forecast.years[0].end: assumption(tiny)}
            },
        }
    )
    with Session(postgres) as s:
        company, actor = company_actor(s)
        _, v1 = config(s, company, "deal_structuring", truncated, actor_id=actor)
        run, _ = persist_advisory_run(
            s,
            config_version_id=v1.id,
            result=direct,
            actor_id=actor,
            idempotency_key="immutable-key",
        )
        other_ids = []
        for mode in (
            "deal_structuring",
            "counterfactual_credit",
            "corporate_financing",
        ):
            case, expected = (
                benchmark(mode)
                if mode != "deal_structuring"
                else (benchmark_deal, search_deals(benchmark_deal))
            )
            _, version = config(s, company, mode, case, name=f"{mode} parity")
            saved, _ = persist_advisory_run(
                s, config_version_id=version.id, result=expected
            )
            other_ids.append((saved.id, expected))
        run_id, version_id = run.id, v1.id
        s.commit()
    with Session(postgres) as s:
        restored = load_advisory_result(s, run_id)
        row = get_advisory_run(s, run_id)
        assert row.total_search_space == Decimal(direct.total_search_space) > D(2**63)
        assert row.max_feasible_net_funding is None and row.truncated
        assert restored == direct and not restored.frontier
        assert restored.candidates[0].affordability[0].years[0].dscr is None
        assert restored.candidates[0].schedule.terms.upfront_fee == 0
        for key, expected in other_ids:
            assert load_advisory_result(s, key) == expected
        negative = load_advisory_result(s, other_ids[0][0])
        assert next(iter(negative.inputs.explicit_cfads["Base"].values())).value == tiny
        feasible_run = get_advisory_run(s, other_ids[-1][0])
        assert feasible_run.max_feasible_net_funding == D(120)
        assert feasible_run.result_json["candidates"][0]["bank_evaluation"][
            "profitability"
        ]["raroc"] == str(
            other_ids[-1][1].candidates[0].bank_evaluation.profitability.raroc
        )
        for sql, identifier in (
            (
                "UPDATE advisory_config_versions SET change_reason = 'changed' WHERE id=:id",
                version_id,
            ),
            ("DELETE FROM advisory_config_versions WHERE id=:id", version_id),
            ("UPDATE advisory_runs SET evaluated = evaluated WHERE id=:id", run_id),
            ("DELETE FROM advisory_runs WHERE id=:id", run_id),
            ("DELETE FROM advisory_run_keys WHERE run_id=:id", run_id),
            ("TRUNCATE advisory_run_keys", None),
        ):
            with pytest.raises(DBAPIError, match="append-only"):
                s.execute(text(sql), {"id": identifier})
            s.rollback()


def test_postgresql_concurrent_versions_runs_and_key_binding(postgres):
    case, direct = benchmark("deal_structuring")
    with Session(postgres) as s:
        company, actor = company_actor(s)
        header, first = config(
            s, company, "deal_structuring", case, actor_id=actor, name="Concurrency"
        )
        config_id, original = header.id, first.id
        s.commit()
    ready = Barrier(2, timeout=20)

    def append(index):
        with Session(postgres) as s:
            ready.wait()
            version = append_advisory_version(
                s, config_id=config_id, inputs=case, change_reason=f"Review {index}"
            )
            result = version.version, version.id, version.supersedes_id
            s.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        next_, latest = sorted(pool.map(append, range(2)))
    assert next_[0] == 2 and next_[2] == original
    assert latest[0] == 3 and latest[2] == next_[1]
    ready = Barrier(2, timeout=20)

    def concurrent(index):
        with Session(postgres) as s:
            ready.wait()
            run, created = persist_advisory_run(
                s,
                config_version_id=original,
                result=direct,
                actor_id=actor,
                idempotency_key=f"alias-{index}",
            )
            outcome = run.id, created
            s.commit()
            return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = list(pool.map(concurrent, range(2)))
    assert one[0] == two[0] and sorted((one[1], two[1])) == [False, True]
    with Session(postgres) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(AdvisoryRunKey)
                .where(AdvisoryRunKey.run_id == one[0])
            )
            == 2
        )
        assert (
            s.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(
                    AuditEvent.entity_id == str(one[0]),
                    AuditEvent.action == "advisory_run_persisted",
                )
            )
            == 1
        )
        for key in ("alias-0", "alias-1"):
            with pytest.raises(ValueError, match="different advisory inputs"):
                persist_advisory_run(
                    s,
                    config_version_id=latest[1],
                    result=direct,
                    actor_id=actor,
                    idempotency_key=key,
                )
        with pytest.raises(ValueError, match="different result"):
            changed = direct.model_copy(update={"scope": "Changed submitted result"})
            persist_advisory_run(s, config_version_id=original, result=changed)

    ready = Barrier(2, timeout=20)

    def conflicting_key(version_id):
        with Session(postgres) as s:
            ready.wait()
            try:
                run, _ = persist_advisory_run(
                    s,
                    config_version_id=version_id,
                    result=direct,
                    actor_id=actor,
                    idempotency_key="cross-version-race",
                )
            except ValueError as exc:
                assert "different advisory inputs" in str(exc)
                # Commit intentionally: the losing attempt must have rolled back its savepoint.
                s.commit()
                return None
            result = run.id
            s.commit()
            return result

    competing_versions = (next_[1], latest[1])
    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [
            run_id for run_id in pool.map(conflicting_key, competing_versions) if run_id
        ]
    assert len(winners) == 1
    with Session(postgres) as s:
        assert (
            list(
                s.scalars(
                    select(AdvisoryRun.id).where(
                        AdvisoryRun.config_version_id.in_(competing_versions)
                    )
                )
            )
            == winners
        )


def test_postgresql_run_and_audit_rollback(postgres, monkeypatch):
    case, direct = benchmark("deal_structuring")
    with Session(postgres) as s:
        company, actor = company_actor(s)
        header, version = config(s, company, "deal_structuring", case, name="Rollback")
        version_id, config_id = version.id, header.id
        s.commit()
    from backend.app.db import advisory_repository

    def fail_audit(*args, **kwargs):
        raise RuntimeError("Audit writer failed")

    with Session(postgres) as s, monkeypatch.context() as patch:
        patch.setattr(advisory_repository, "_audit", fail_audit)
        with pytest.raises(RuntimeError, match="Audit writer failed"):
            persist_advisory_run(
                s,
                config_version_id=version_id,
                result=direct,
                actor_id=actor,
                idempotency_key="rollback",
            )
        assert not list(
            s.scalars(
                select(AdvisoryRun).where(AdvisoryRun.config_version_id == version_id)
            )
        )
        assert s.get(AdvisoryRunKey, (actor, "rollback")) is None
        s.commit()
    with Session(postgres) as s:
        run, created = persist_advisory_run(
            s,
            config_version_id=version_id,
            result=direct,
            actor_id=actor,
            idempotency_key="rollback",
        )
        run_id = run.id
        assert created and s.get(AdvisoryRunKey, (actor, "rollback")) is not None
        s.rollback()
    with Session(postgres) as s:
        assert (
            s.get(AdvisoryRun, run_id) is None
            and s.get(AdvisoryRunKey, (actor, "rollback")) is None
        )
        assert not s.scalar(
            select(AuditEvent).where(AuditEvent.entity_id == str(run_id))
        )
        with pytest.raises(IntegrityError):
            persist_advisory_run(
                s,
                config_version_id=version_id,
                result=direct,
                actor_id=uuid4(),
                idempotency_key="invalid-actor",
            )
        assert s.get(AdvisoryConfig, config_id) is not None


def test_sqlite_savepoint_does_not_commit_the_callers_transaction(sqlite):
    case, result = benchmark("deal_structuring")
    with Session(sqlite) as session:
        company, _ = company_actor(session)
        _, version = config(session, company, "deal_structuring", case)
        version_id = version.id
        session.commit()
    with Session(sqlite) as session:
        row, _ = persist_advisory_run(
            session, config_version_id=version_id, result=result
        )
        run_id = row.id
        session.rollback()
    with Session(sqlite) as session:
        assert session.get(AdvisoryRun, run_id) is None
