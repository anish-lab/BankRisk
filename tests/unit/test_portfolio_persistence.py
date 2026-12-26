"""Portfolio history, exact engine parity and integrity on PostgreSQL."""

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_advisory_persistence import _source_credit, alembic, company_actor
from test_advisory_persistence import postgres as shared_postgres
from test_advisory_persistence import sqlite as shared_sqlite
from test_deal_structuring import request as advisory_fixture
from test_forecast import inputs as shared_forecast
from test_portfolio_optimization import (
    benchmark_policies,
    candidate_at,
    offer,
    optimization,
    selection,
)
from test_portfolio_risk import (
    AS_OF,
    USD,
    YEAR_END,
    assumption,
    credit,
    limit,
    loan,
    priced,
    request,
)
from test_portfolio_stress import custom, point

from alembic import command
from backend.app.analysis.credit import ExistingDebtSchedule
from backend.app.analysis.deal_structuring import search_deals
from backend.app.analysis.forecast_scenarios import Scenario, compare_scenarios
from backend.app.analysis.portfolio_optimization import ScopedPolicy, optimize_portfolio
from backend.app.analysis.portfolio_risk import MonetaryBasis, analyze_portfolio
from backend.app.analysis.portfolio_stress import (
    BorrowerForecastInput,
    Covenants,
    SensitivityAxis,
    StressRequest,
    compare_stress,
    stress_sensitivity,
)
from backend.app.db import portfolio_repository as repo
from backend.app.db.advisory_repository import (
    create_advisory_config,
    persist_advisory_run,
)
from backend.app.db.forecast_repository import (
    create_forecast_config,
    persist_forecast_run,
)
from backend.app.db.models import (
    AdvisoryRun,
    AuditEvent,
    CreditAssessmentRun,
    ForecastRun,
    Observation,
    PortfolioRun,
    PortfolioRunKey,
    User,
)
from backend.app.db.repository import get_or_create_statement, register_document

D = Decimal
INR = MonetaryBasis(currency="INR", scale="units")
postgres = shared_postgres
sqlite = shared_sqlite
inputs = shared_forecast


def create(
    session,
    base,
    money=USD,
    *,
    actor_id=None,
    borrowers=None,
    reason="Independent persistence fixture",
):
    actor = actor_id or company_actor(session)[1]
    return repo.create_portfolio_config(
        session,
        name=f"Portfolio {uuid4()}",
        reporting_basis=money,
        request=base,
        actor_id=actor,
        borrowers=borrowers,
        reason=reason,
    )


def publish(session, version, execution=None, **kwargs):
    return repo.persist_portfolio_run(
        session,
        config_id=version.config_id,
        version_id=version.id,
        actor_id=kwargs.pop("actor_id", version.created_by),
        execution=execution or repo.AssessmentExecution(),
        **kwargs,
    )


def risk_portfolio():
    assumptions = (
        (400, ".01", ".5"),
        (300, ".02", ".4"),
        (200, ".03", ".3"),
        (100, ".04", ".2"),
    )
    return request(
        *(
            loan(f"borrower-{index}", ead, risk=credit([pd], [lgd]))
            for index, (ead, pd, lgd) in enumerate(assumptions, 1)
        )
    )


def test_exact_assessment_summary_and_pricing_round_trip(postgres):
    base = risk_portfolio()
    pricing = request(
        priced("A", 100, ".10", 2, ".02", 1, ".02", ".5", ".1"),
        priced("B", 300, ".08", 0, ".03", 2, ".04", ".25", ".2"),
    )
    with Session(postgres) as s:
        config, version = create(s, base)
        run, created = publish(s, version)
        second, second_version = create(s, pricing)
        second_run, _ = publish(s, second_version)
        keys = config.id, version.id, run.id, second.id, second_run.id
        assert created and run.exposure_at_default == 1000 and run.expected_loss == 7
        s.commit()
    config_id, version_id, run_id, pricing_config, pricing_run = keys
    with Session(postgres) as s:
        saved = repo.get_portfolio_version(s, config_id, version_id)
        assert repo.load_portfolio_inputs(saved) == base
        result = repo.load_portfolio_result(s, config_id, run_id)
        assert result == analyze_portfolio(base)
        assert result.native[0].concentration.hhi_0_to_1 == D(".30")
        assert result.native[0].risk.expected_loss == 7
        assert (
            repo.get_portfolio_facility_result(
                s, config_id, run_id, "borrower-1"
            ).expected_loss
            == 2
        )
        assert (
            repo.list_portfolio_runs(
                s, config_id, kind="assessment", status="complete"
            )[0].id
            == run_id
        )
        assert repo.list_portfolio_configs(s, saved.created_by) == (
            repo.get_portfolio_config(s, config_id),
        )
        stored_pricing = repo.load_portfolio_result(s, pricing_config, pricing_run)
        assert stored_pricing == analyze_portfolio(pricing)
        assert stored_pricing.native[0].profitability.raroc.quantize(D(".0001")) == D(
            ".2571"
        )


def _borrower_scenario(inputs):
    history, opening, annual = inputs
    case = Scenario(
        name="Independent borrower forecast", kind="base", annual=(annual,) * 3
    )
    source = BorrowerForecastInput(
        history=history,
        opening_overrides=opening,
        annual=case.annual,
        source_ref="Test linked plan",
        covenants=Covenants(min_dscr="1.25"),
        existing_debt=ExistingDebtSchedule(
            principal_repayments={
                YEAR_END.replace(year=year): assumption(100)
                for year in (2026, 2027, 2028)
            },
            leases_already_in_principal_or_interest=True,
        ),
    )
    return case, source


def _forecast_rows(session, company_id, case, source):
    header, version = create_forecast_config(
        session,
        company_id=company_id,
        name=f"Pinned baseline {uuid4()}",
        history=source.history,
        opening_overrides=source.opening_overrides,
        annual_assumptions=source.annual,
        scenarios=(case,),
    )
    direct = compare_scenarios(
        source.history, (case,), opening_overrides=source.opening_overrides
    )
    run, _ = persist_forecast_run(
        session, config_version=version, scenario_results=direct
    )
    return header, version, run


def test_exact_stress_forecast_and_sensitivity_round_trip(postgres, inputs):
    case, forecast = _borrower_scenario(inputs)
    borrower = "A"
    base = request(loan(borrower, 1000, money=INR, risk=credit([".01"], [".40"])))
    stress_request = StressRequest(
        portfolio=base, borrower_forecasts={borrower: forecast}
    )
    adverse = custom(
        shocks=(
            point("pd", ".02"),
            point("lgd", ".2"),
            point("revenue_growth", "-.1"),
            point("operating_margin_before_depreciation", "-.2"),
        )
    )
    axis = SensitivityAxis(
        parameter="pd", operation="percentage_points", start=0, stop=".02", step=".02"
    )
    with Session(postgres) as s:
        company, actor = company_actor(s)
        _, forecast_version, _ = _forecast_rows(s, company, case, forecast)
        bindings = {
            borrower: repo.BorrowerBinding(
                company_id=company, scope="consolidated", standard="IND AS"
            )
        }
        config, version = create(s, base, INR, actor_id=actor, borrowers=bindings)
        execution = repo.StressExecution(
            request=stress_request,
            scenarios=(adverse,),
            forecast_versions={borrower: forecast_version.id},
        )
        tested, _ = publish(s, version, execution)
        sensitivity = repo.SensitivityExecution(
            request=stress_request, template=adverse, axes=(axis,)
        )
        sweep, _ = publish(s, version, sensitivity)
        incompatible = forecast.model_copy(update={"annual": ({},) * 3})
        bad = execution.model_copy(
            update={
                "request": stress_request.model_copy(
                    update={"borrower_forecasts": {borrower: incompatible}}
                )
            }
        )
        with pytest.raises(ValueError, match="differ from the immutable forecast"):
            publish(s, version, bad)
        ids = config.id, version.id, tested.id, sweep.id, forecast_version.id
        s.commit()
    cid, vid, rid, sid, fvid = ids
    with Session(postgres) as s:
        result = repo.load_portfolio_result(s, cid, rid)
        assert result == compare_stress(stress_request, (adverse,))
        assert repo.load_portfolio_execution(s, cid, rid) == execution
        assert result.baseline.portfolio.native[0].risk.expected_loss == 4
        assert result.scenarios[0].portfolio.native[0].risk.expected_loss == 18
        assert result.baseline.borrowers[0].years[0].dscr == 2
        assert result.scenarios[0].borrowers[0].years[0].dscr.quantize(D(".01")) == D(
            ".77"
        )
        assert all(
            set(year.reconciliation.values()) == {0}
            for year in result.scenarios[0].borrowers[0].forecast.years
        )
        assert (
            repo.get_portfolio_scenario(s, cid, rid, adverse.name)
            == result.scenarios[0]
        )
        assert (
            repo.get_portfolio_facility_result(
                s, cid, rid, borrower, scenario=adverse.name
            ).expected_loss
            == 18
        )
        assert repo.load_portfolio_result(s, cid, sid) == stress_sensitivity(
            stress_request, adverse, (axis,)
        )
        evidence = repo.get_portfolio_evidence(s, cid, vid, run_id=rid)
        assert evidence["run"]["execution"]["sources"]["forecasts"][borrower][
            "config_version_id"
        ] == str(fvid)


def _unlinked_offer(*args, **kwargs):
    item = offer(*args, **kwargs)
    return item.model_copy(
        update={"facility": item.facility.model_copy(update={"advisory_ref": None})}
    )


def test_optimization_parity_candidate_ordering_and_stress_constraints(postgres):
    opportunities = (_unlinked_offer("IT"), _unlinked_offer("MFG", it=False))
    config = optimization(*opportunities, policies=benchmark_policies())
    adverse = custom("Required", sectors={"IT": (point("pd", ".002"),)})
    adverse_limit = ScopedPolicy(
        limit=limit("stress-cap", "expected_loss", 7, measure="amount", money=USD),
        scenario=adverse.name,
    )
    stressed = config.model_copy(
        update={
            "stresses": (adverse,),
            "required_stresses": (adverse.name,),
            "policies": (*benchmark_policies(), adverse_limit),
            "objectives": ("risk_adjusted_profit", "stressed_expected_loss"),
        }
    )
    with Session(postgres) as s:
        header, version = create(s, config.portfolio)
        plain, _ = publish(s, version, repo.OptimizationExecution(request=config))
        required, _ = publish(s, version, repo.OptimizationExecution(request=stressed))
        ids = header.id, plain.id, required.id
        s.commit()
    cid, plain, required = ids
    with Session(postgres) as s:
        result = repo.load_portfolio_result(s, cid, plain)
        assert result == optimize_portfolio(config)
        assert result.search.grid_size == 121
        assert result.search.evaluated == 11 and result.search.safely_pruned == 110
        winner = selection(result, "profit_focused")
        assert winner == candidate_at(result, 500, 500)
        assert (
            winner.objectives["risk_adjusted_profit"] == 20
            and winner.total.risk.expected_loss == 7
        )
        assert repo.get_selected_allocations(s, cid, plain) == result.frontiers
        rejected = repo.list_portfolio_candidates(
            s, cid, plain, feasibility="infeasible", offset=1, limit=2
        )
        assert (
            rejected.items
            == tuple(item for item in result.candidates if item.status == "infeasible")[
                1:3
            ]
        )
        assert rejected.total == 9
        alternate = repo.load_portfolio_result(s, cid, required)
        assert alternate == optimize_portfolio(stressed)
        winner = selection(alternate, "profit_focused")
        assert winner == candidate_at(alternate, 400, 600)
        assert winner.objectives["risk_adjusted_profit"] == 19
        assert repo.get_portfolio_scenario(
            s, cid, required, "Required", ordinal=winner.ordinal
        ).portfolio.pro_forma.risk.expected_loss == D("6.8")
        assert repo.get_portfolio_candidate(s, cid, required, winner.ordinal) == winner
        assert (
            repo.get_portfolio_facility_result(
                s, cid, required, "IT", ordinal=winner.ordinal
            ).facility.ead
            == 400
        )


def test_partial_loss_missing_ead_negative_profit_and_exact_decimals(postgres):
    base = request(
        loan("A", 400, risk=credit([".01"], [".45"])),
        loan("B", 300, risk=credit([".015"], [".4"])),
        loan("C", 200, risk=credit([".02"], [".5"])),
        loan("D", 100),
    )
    # Underwriting expense > income, an exact fractional EAD and a true zero PD.
    precision = D("100.123456789123456789123456789123")
    loss = priced("exact", 100, ".01", 0, ".04", 1, 0, ".5", ".1").model_copy(
        update={"ead": precision}
    )
    with Session(postgres) as s:
        _, version = create(s, base)
        partial, _ = publish(
            s,
            version,
            repo.StressExecution(
                request=StressRequest(portfolio=base),
                scenarios=(custom(shocks=(point("pd", ".01"),)),),
            ),
        )
        _, exact = create(s, request(loss))
        negative, _ = publish(s, exact)
        ids = (version.config_id, partial.id, exact.config_id, negative.id)
        s.commit()
    with Session(postgres) as s:
        result = repo.load_portfolio_result(s, *ids[:2])
        baseline = result.baseline.portfolio.native[0].risk
        assert baseline.coverage == D(".9") and baseline.known_loss == D("5.6")
        assert baseline.expected_loss is None
        assert repo.get_portfolio_run(s, *ids[:2]).expected_loss is None
        restored = repo.load_portfolio_result(s, *ids[2:]).native[0]
        assert (
            restored.exposure.ead
            == precision
            == repo.get_portfolio_run(s, *ids[2:]).exposure_at_default
        )
        assert restored.risk.expected_loss == 0
        assert restored.profitability.risk_adjusted_profit == -4
        assert restored.profitability.raroc == D("-.4")


def test_pinned_company_sources_ownership_and_redacted_evidence(postgres, inputs):
    case, forecast = _borrower_scenario(inputs)
    with Session(postgres) as s:
        company, actor = company_actor(s)
        _, stranger = company_actor(s, "Unrelated issuer")
        _, _, forecast_run = _forecast_rows(s, company, case, forecast)
        credit_run_id = _source_credit(
            s, company, scale="units", forecast_run_id=forecast_run.id
        )
        adv_input = advisory_fixture().model_copy(update={"amount_unit": "units"})
        _, av = create_advisory_config(
            s,
            company_id=company,
            advisory_type="deal_structuring",
            name=f"source-{uuid4()}",
            scope="consolidated",
            standard="IND AS",
            currency="INR",
            amount_unit="units",
            period_end=AS_OF,
            inputs=adv_input,
        )
        advisory, _ = persist_advisory_run(
            s, config_version_id=av.id, result=search_deals(adv_input)
        )
        facility = loan(
            "A",
            100,
            money=INR,
            assessment_ref=str(credit_run_id),
            advisory_ref=str(advisory.id),
            provenance="private input from data/raw/restricted.pdf",
        )
        base = request(facility)
        context = repo.BorrowerBinding(
            company_id=company, scope="consolidated", standard="IND AS"
        )
        config, version = create(
            s,
            base,
            INR,
            actor_id=actor,
            borrowers={"A": context},
            reason="api_key=PRIVATE_FIXTURE",
        )
        run, _ = publish(s, version)
        evidence = repo.get_portfolio_evidence(s, config.id, version.id, run_id=run.id)
        assert evidence["sources"]["facilities"]["A"]["assessment_ref"][
            "run_id"
        ] == str(credit_run_id)
        assert (
            evidence["sources"]["facilities"]["A"]["advisory_ref"]["result_sha256"]
            == advisory.result_sha256
        )
        serialized = json.dumps(evidence)
        assert (
            "PRIVATE_FIXTURE" not in serialized and "restricted.pdf" not in serialized
        )
        assert (
            repo.load_portfolio_inputs(version).facilities[0].provenance
            == facility.provenance
        )
        with pytest.raises(ValueError, match="company binding"):
            create(s, base, INR, actor_id=actor)
        with pytest.raises(ValueError, match="incompatible"):
            create(
                s,
                base,
                INR,
                actor_id=actor,
                borrowers={"A": context.model_copy(update={"scope": "standalone"})},
            )
        with pytest.raises(ValueError, match="monetary scale"):
            wrong_scale = MonetaryBasis(currency="INR", scale="millions")
            create(
                s,
                request(facility.model_copy(update={"money": wrong_scale})),
                wrong_scale,
                actor_id=actor,
                borrowers={"A": context},
            )
        with pytest.raises(PermissionError, match="owner"):
            publish(s, version, actor_id=stranger)
        with pytest.raises(LookupError, match="source run not found"):
            create(
                s,
                request(facility.model_copy(update={"assessment_ref": str(uuid4())})),
                INR,
                actor_id=actor,
                borrowers={"A": context},
            )
        s.rollback()


def test_cross_portfolio_version_guards_and_raw_append_only(postgres):
    base = risk_portfolio()
    with Session(postgres) as s:
        first, v1 = create(s, base)
        other, v2 = create(s, base, actor_id=v1.created_by)
        run, _ = publish(s, v1, idempotency_key=f"immutable-{uuid4()}")
        with pytest.raises(LookupError, match="this portfolio"):
            repo.get_portfolio_version(s, first.id, v2.id)
        with pytest.raises(LookupError, match="this portfolio"):
            repo.get_portfolio_run(s, other.id, run.id)
        with pytest.raises(ValueError, match="differs"):
            publish(
                s,
                v1,
                repo.StressExecution(
                    request=StressRequest(
                        portfolio=base.model_copy(update={"top_n": 1}),
                    )
                ),
            )
        for sql, value in (
            ("UPDATE portfolio_config_versions SET version = 5 WHERE id = :id", v1.id),
            ("DELETE FROM portfolio_runs WHERE id = :id", run.id),
            ("DELETE FROM portfolio_run_keys WHERE run_id = :id", run.id),
            ("TRUNCATE portfolio_runs CASCADE", run.id),
        ):
            with pytest.raises(DBAPIError, match="append.only"), s.begin_nested():
                s.execute(text(sql), {"id": value})
        with (
            pytest.raises(DBAPIError, match="fk_portfolio_same_config_predecessor"),
            s.begin_nested(),
        ):
            s.execute(
                text(
                    "INSERT INTO portfolio_config_versions "
                    "(id, config_id, version, supersedes_id, valuation_date, currency, amount_unit, config_sha256, "
                    "portfolio_json, source_snapshot_json, change_reason, created_by, created_at) "
                    "SELECT :id, config_id, 2, :previous, valuation_date, currency, amount_unit, config_sha256, "
                    "portfolio_json, source_snapshot_json, change_reason, created_by, created_at "
                    "FROM portfolio_config_versions WHERE id = :source"
                ),
                {"id": uuid4(), "previous": v2.id, "source": v1.id},
            )
        assert repo.load_portfolio_result(s, first.id, run.id) == analyze_portfolio(
            base
        )
        s.rollback()


def test_revision_can_change_exposures_without_mutating_older_inputs_or_runs(postgres):
    initial = request(loan("A", 100, risk=credit([".02"], [".5"])))
    revised = request(loan("A", 200, risk=credit([".02"], [".5"])))
    with Session(postgres) as s:
        config, first = create(s, initial)
        old, _ = publish(s, first)
        second = repo.append_portfolio_version(
            s,
            config_id=config.id,
            request=revised,
            reason="Documented exposure update",
            actor_id=first.created_by,
        )
        new, _ = publish(s, second)
        assert second.supersedes_id == first.id
        assert new.input_sha256 != old.input_sha256
        assert repo.load_portfolio_inputs(first) == initial
        assert repo.load_portfolio_inputs(second) == revised
        assert (
            repo.load_portfolio_result(s, config.id, old.id)
            .native[0]
            .risk.expected_loss
            == 1
        )
        assert (
            repo.load_portfolio_result(s, config.id, new.id)
            .native[0]
            .risk.expected_loss
            == 2
        )
        s.rollback()


def test_concurrent_versions_runs_and_actor_scoped_reuse(postgres):
    base = risk_portfolio()
    with Session(postgres) as s:
        config, original = create(s, base)
        admin = User(
            email=f"{uuid4()}@example.test", password_hash="test-fixture", role="admin"
        )
        s.add(admin)
        s.flush()
        config_id, version_id, actor_id, admin_id = (
            config.id,
            original.id,
            original.created_by,
            admin.id,
        )
        s.commit()

    ready = Barrier(2, timeout=20)

    def append(index):
        with Session(postgres) as s:
            ready.wait()
            version = repo.append_portfolio_version(
                s,
                config_id=config_id,
                request=base,
                actor_id=actor_id,
                reason=f"Concurrent revision {index}",
            )
            ids = version.version, version.id, version.supersedes_id
            s.commit()
            return ids

    with ThreadPoolExecutor(max_workers=2) as pool:
        second, third = sorted(pool.map(append, [1, 2]))
    assert second[0] == 2 and second[2] == version_id
    assert third[0] == 3 and third[2] == second[1]
    key = f"shared-{uuid4()}"
    ready = Barrier(2, timeout=20)

    def execute(actor):
        with Session(postgres) as s:
            ready.wait()
            run, created = repo.persist_portfolio_run(
                s,
                config_id=config_id,
                version_id=version_id,
                execution=repo.AssessmentExecution(),
                idempotency_key=key,
                actor_id=actor,
            )
            result = run.id, created
            s.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = list(pool.map(execute, (actor_id, admin_id)))
    assert one[0] == two[0] and sorted((one[1], two[1])) == [False, True]
    with Session(postgres) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(PortfolioRunKey)
                .where(PortfolioRunKey.run_id == one[0])
            )
            == 2
        )
        assert (
            s.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(
                    AuditEvent.entity_id == str(one[0]),
                    AuditEvent.action == "portfolio_run_persisted",
                )
            )
            == 1
        )
        original = repo.get_portfolio_version(s, config_id, version_id)
        run, created = publish(s, original, idempotency_key=key)
        assert run.id == one[0] and not created
        assert [
            item.version for item in repo.list_portfolio_versions(s, config_id)
        ] == [3, 2, 1]
        latest = repo.get_portfolio_version(s, config_id)
        with pytest.raises(ValueError, match="different portfolio inputs"):
            publish(s, latest, idempotency_key=key)
        with pytest.raises(LookupError, match="another version"):
            repo.get_portfolio_evidence(s, config_id, latest.id, run_id=run.id)

    # Same actor and same key, but different immutable versions, under a race.
    conflict_key = f"conflict-{uuid4()}"
    ready = Barrier(2, timeout=20)

    def conflict(vid):
        with Session(postgres) as s:
            ready.wait()
            try:
                run, _ = repo.persist_portfolio_run(
                    s,
                    config_id=config_id,
                    version_id=vid,
                    execution=repo.AssessmentExecution(),
                    idempotency_key=conflict_key,
                    actor_id=actor_id,
                )
            except ValueError as exc:
                assert "different portfolio inputs" in str(exc)
                s.rollback()
                return None
            s.commit()
            return run.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = list(pool.map(conflict, (second[1], third[1])))
    assert sum(item is not None for item in accepted) == 1
    with Session(postgres) as s:
        assert len(repo.list_portfolio_runs(s, config_id)) == 2


def test_atomic_run_audit_key_rollback_and_result_limit(postgres, monkeypatch):
    with Session(postgres) as s:
        config, version = create(s, risk_portfolio())
        config_id, version_id = config.id, version.id
        s.commit()
    original_audit = repo._audit

    def fail_after_audit(*args, **kwargs):
        original_audit(*args, **kwargs)
        raise RuntimeError("Injected audit fault")

    key = f"rollback-{uuid4()}"
    with Session(postgres) as s:
        version = repo.get_portfolio_version(s, config_id, version_id)
        with monkeypatch.context() as patch:
            patch.setattr(repo, "MAX_RESULT_BYTES", 10)
            with pytest.raises(ValueError, match="exceeds"):
                publish(s, version, idempotency_key=key)
        with monkeypatch.context() as patch:
            patch.setattr(repo, "_audit", fail_after_audit)
            with pytest.raises(RuntimeError, match="audit fault"):
                publish(s, version, idempotency_key=key)
        s.commit()  # The savepoint must have undone all writes before the caller commits.
        assert not repo.list_portfolio_runs(s, config_id)
        assert s.get(PortfolioRunKey, (version.created_by, key)) is None
        assert not s.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "portfolio_run_persisted",
                AuditEvent.after_json["config_id"].as_string() == str(config_id),
            )
        )
        _, created = publish(s, version, idempotency_key=key)
        assert created
        s.rollback()


def test_sqlite_outer_rollback_remains_authoritative(sqlite):
    with Session(sqlite) as s:
        config, version = create(s, risk_portfolio())
        publish(s, version)
        config_id = config.id
        s.rollback()
    with Session(sqlite) as s, pytest.raises(LookupError, match="configuration"):
        repo.get_portfolio_config(s, config_id)


def test_migration_roundtrip_preserves_financial_forecast_credit_and_advisory_rows(
    postgres, inputs
):
    case, forecast = _borrower_scenario(inputs)
    exact = D("98765432109876543210.1234567890123456789")
    with Session(postgres) as s:
        company, actor = company_actor(s)
        token = uuid4()
        document, _ = register_document(
            s,
            company_id=company,
            sha256=sha256(str(token).encode()).hexdigest(),
            filename=f"{token}.pdf",
            fmt="pdf",
            storage_path=f"data/raw/{token}.pdf",
        )
        statement, _ = get_or_create_statement(
            s,
            company_id=company,
            document_id=document.id,
            statement_type="income_statement",
            scope="consolidated",
            period_start=AS_OF.replace(year=2024, month=4, day=1),
            period_end=AS_OF,
            fiscal_year="FY2025",
            currency="INR",
            reporting_unit="units",
            accounting_standard="IND AS",
        )
        observation = Observation(
            statement_id=statement.id,
            source_row_id="reference",
            code="revenue_operations",
            reported_value=exact,
            normalized_value=exact,
            unit="units",
            origin="extracted",
            source_json={"page": 1, "format": "pdf"},
        )
        s.add(observation)
        _, _, forecast_run = _forecast_rows(s, company, case, forecast)
        credit = _source_credit(
            s,
            company,
            scale=f"test-{token.hex}",
            forecast_run_id=forecast_run.id,
            raroc=exact,
        )
        terms = advisory_fixture()
        _, version = create_advisory_config(
            s,
            company_id=company,
            name=f"Migration {token}",
            advisory_type="deal_structuring",
            scope="consolidated",
            standard="IND AS",
            currency="INR",
            amount_unit=terms.amount_unit,
            period_end=AS_OF,
            inputs=terms,
            actor_id=actor,
        )
        advisory, _ = persist_advisory_run(
            s, config_version_id=version.id, result=search_deals(terms), actor_id=actor
        )
        ids = observation.id, forecast_run.id, credit, advisory.id
        advisory_hash = advisory.result_sha256
        s.commit()
    with postgres.begin() as connection:
        command.downgrade(alembic(connection), "0006_financial_advisory")
        assert (
            connection.execute(
                text("SELECT to_regclass('portfolio_runs')")
            ).scalar_one()
            is None
        )
        command.upgrade(alembic(connection), "head")
        command.check(alembic(connection))
    with Session(postgres) as s:
        assert s.get(Observation, ids[0]).normalized_value == exact
        assert s.get(ForecastRun, ids[1]).status == "completed"
        assert s.get(CreditAssessmentRun, ids[2]).raroc == exact
        assert s.get(AdvisoryRun, ids[3]).result_sha256 == advisory_hash
        assert s.scalar(select(func.count()).select_from(PortfolioRun)) == 0
