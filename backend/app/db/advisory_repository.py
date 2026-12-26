"""Immutable financial advisory configuration, result and request-key persistence."""

import hashlib
import json
from collections import Counter
from copy import deepcopy
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from backend.app.analysis.corporate_financing import FinancingRequest, FinancingResult
from backend.app.analysis.counterfactual_credit import AdvisorRequest, AdvisorResult
from backend.app.analysis.deal_structuring import (
    MAX_EVALUATIONS,
    DealSearch,
    DealSearchResult,
)
from backend.app.analysis.forecast_scenarios import ScenarioResult
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import Contract

from .forecast_repository import get_forecast_run
from .models import (
    AdvisoryConfig,
    AdvisoryConfigVersion,
    AdvisoryRun,
    AdvisoryRunKey,
    AnalysisRun,
    AuditEvent,
    Company,
    CreditAssessmentRun,
    CreditConfig,
    CreditConfigVersion,
    ForecastScenarioResultRow,
    MetricResultRow,
)

AdvisoryType = Literal[
    "deal_structuring", "counterfactual_credit", "corporate_financing"
]
AdvisoryInput = DealSearch | AdvisorRequest | FinancingRequest
AdvisoryResult = DealSearchResult | AdvisorResult | FinancingResult
MAX_INPUT_BYTES = 8 * 1024**2
MAX_RESULT_BYTES = 64 * 1024**2
STATUSES = ("feasible", "infeasible", "incomplete", "invalid")
_CONTRACTS = {
    "deal_structuring": (DealSearch, DealSearchResult, "inputs", "phase5-a-v1"),
    "counterfactual_credit": (AdvisorRequest, AdvisorResult, "request", "phase5-b-v1"),
    "corporate_financing": (FinancingRequest, FinancingResult, "inputs", "phase5-c-v1"),
}


class AdvisorySources(Contract):
    analysis_run_id: UUID | None = None
    forecast_run_id: UUID | None = None
    credit_run_id: UUID | None = None


def _canonical_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def _digest(payload: Any, byte_limit: int | None = None, *, label: str = "Advisory") -> str:
    data = _canonical_bytes(payload)
    if byte_limit is not None and len(data) > byte_limit:
        raise ValueError(f"{label} payload exceeds the {byte_limit}-byte limit")
    return hashlib.sha256(data).hexdigest()


def _contracts(kind: str):
    if kind not in _CONTRACTS:
        raise ValueError("Unknown financial advisory type")
    return _CONTRACTS[kind]


def advisory_engine_version(kind: AdvisoryType) -> str:
    return _contracts(kind)[3]


def _deal_payload(kind: str, payload: dict) -> dict:
    return payload if kind == "deal_structuring" else payload["assessment"]


def _context(config: AdvisoryConfig) -> tuple:
    return config.scope, config.standard, config.currency, config.period_end


def _basis(company: Company, config: AdvisoryConfig) -> Basis:
    return Basis(
        company=company.legal_name,
        scope=config.scope,
        standard=config.standard,
        currency=config.currency,
    )


def _check_basis(config, company_id, scope, standard, currency, period_end):
    if company_id != config.company_id or (
        scope,
        standard,
        currency,
        period_end,
    ) != _context(config):
        raise ValueError(
            "Source snapshot uses a different company, reporting basis, currency or period"
        )


def _check_embedded_evidence(value, expected: Basis, period_end: date):
    if isinstance(value, dict):
        key = value.get("key")
        if isinstance(key, dict) and "basis" in key:
            if key["basis"] != expected.model_dump(mode="json"):
                raise ValueError(
                    "Embedded evidence uses a different company, reporting basis or currency"
                )
            if key.get("end") and key["end"] > period_end.isoformat():
                raise ValueError(
                    "Embedded evidence is newer than the advisory opening period"
                )
        for item in value.values():
            _check_embedded_evidence(item, expected, period_end)
    elif isinstance(value, list):
        for item in value:
            _check_embedded_evidence(item, expected, period_end)


def _scenario_payload(row: ForecastScenarioResultRow) -> dict:
    return {
        "scenario": row.scenario_json,
        "forecast": row.forecast_json,
        "readiness": row.readiness_json,
        "funding": row.funding_json,
        "comparison": row.comparison_json,
    }


def _pin_forecast(session, config, expected, run_id, given):
    run, rows = get_forecast_run(session, run_id)
    version, header = run.config_version, run.config_version.config
    _check_basis(
        config,
        header.company_id,
        header.scope,
        header.standard,
        header.currency,
        header.opening_end,
    )
    if run.status != "completed" or config.amount_unit != "units":
        raise ValueError(
            "Persisted forecasts must be completed and use normalized currency units"
        )
    named = {row.scenario_name: row for row in rows}
    names = [item["scenario"]["name"] for item in given] if given else list(named)
    if (
        not names
        or len(set(names)) != len(names)
        or any(name not in named for name in names)
    ):
        raise ValueError(
            "Advisory scenarios are absent from the selected forecast snapshot"
        )
    pinned = [named[name] for name in names]
    exact = [
        ScenarioResult.model_validate(_scenario_payload(row)).model_dump(mode="json")
        for row in pinned
    ]
    if given and exact != given:
        raise ValueError(
            "Advisory scenarios differ from the selected forecast snapshot"
        )
    for scenario in exact:
        model = scenario["forecast"]
        if (
            model["basis"] != expected.model_dump(mode="json")
            or model["opening_end"] != config.period_end.isoformat()
        ):
            raise ValueError(
                "Forecast scenario basis or opening period mismatches its advisory context"
            )
    return {
        "id": str(run.id),
        "input_sha256": run.input_sha256,
        "config_version_id": str(version.id),
        "config_sha256": version.config_sha256,
        "scenario_ids": [str(row.id) for row in pinned],
        "scenarios_sha256": _digest(exact),
    }, version.analysis_run_id


def _pin_analysis(session, config, expected, run_id):
    run = session.get(AnalysisRun, run_id)
    if run is None:
        raise LookupError("Referenced analysis run not found")
    if run.status != "completed" or config.amount_unit != "units":
        raise ValueError(
            "Referenced analysis must be completed and use normalized currency units"
        )
    metric = session.scalar(
        select(MetricResultRow.id)
        .where(
            MetricResultRow.run_id == run.id,
            MetricResultRow.company_id == config.company_id,
            MetricResultRow.scope == config.scope,
            MetricResultRow.standard == config.standard,
            MetricResultRow.currency == config.currency,
            MetricResultRow.period_end == config.period_end,
        )
        .limit(1)
    )
    snapshot = run.input_hashes_json.get("snapshot") or {}
    has_basis = any(
        item.get("key", {}).get("basis") == expected.model_dump(mode="json")
        and item.get("key", {}).get("end") == config.period_end.isoformat()
        for item in snapshot.get("fields", ())
    )
    if metric is None and not has_basis:
        raise ValueError(
            "Referenced analysis has no matching company, reporting basis, currency and period"
        )
    return {"id": str(run.id), "input_sha256": _digest(run.input_hashes_json)}


def _pin_credit(session, config, sources):
    run = session.get(CreditAssessmentRun, sources.credit_run_id)
    if run is None:
        raise LookupError("Referenced credit assessment run not found")
    version = session.get(CreditConfigVersion, run.config_version_id)
    header = session.get(CreditConfig, version.config_id)
    _check_basis(
        config,
        header.company_id,
        header.scope,
        header.standard,
        header.currency,
        header.period_end,
    )
    _check_basis(
        config,
        run.company_id,
        header.scope,
        header.standard,
        run.currency,
        run.period_end,
    )
    if version.existing_debt_schedule_json.get("_amount_unit") != config.amount_unit:
        raise ValueError(
            "Referenced credit assessment has missing or incompatible monetary scale"
        )
    for link in ("analysis_run_id", "forecast_run_id"):
        incoming, upstream = getattr(sources, link), getattr(version, link)
        if incoming is not None and upstream is not None and incoming != upstream:
            raise ValueError(
                "Referenced credit assessment uses a different upstream snapshot"
            )
    return {
        "id": str(run.id),
        "input_sha256": run.input_sha256,
        "config_version_id": str(version.id),
        "config_sha256": version.config_sha256,
    }


def _config_hash(config, payload, pins):
    return _digest(
        {
            "company_id": str(config.company_id),
            "advisory_type": config.advisory_type,
            "scope": config.scope,
            "standard": config.standard,
            "currency": config.currency,
            "amount_unit": config.amount_unit,
            "period_end": config.period_end.isoformat(),
            "inputs": payload,
            "sources": pins,
        },
        MAX_INPUT_BYTES,
    )


def _prepare_version(session, config, company, inputs, sources):
    input_type, _, _, _ = _contracts(config.advisory_type)
    if not isinstance(inputs, input_type):
        raise TypeError("Inputs do not match the advisory type")
    payload = input_type.model_validate(inputs.model_dump(mode="json")).model_dump(
        mode="json"
    )
    _digest(payload, MAX_INPUT_BYTES)
    deal = _deal_payload(config.advisory_type, payload)
    if (
        deal["amount_unit"] != config.amount_unit
        or deal["origination_date"] != config.period_end.isoformat()
    ):
        raise ValueError(
            "Advisory inputs must match the declared monetary scale and opening period"
        )
    if (
        config.advisory_type == "corporate_financing"
        and payload["requirement"]["currency"] != config.currency
    ):
        raise ValueError("Financing currency does not match the advisory configuration")
    if config.advisory_type == "counterfactual_credit":
        terms = payload["original_terms"]
        if terms["origination_date"] != deal["origination_date"] or Decimal(
            terms["monetary_quantum"]
        ) != Decimal(deal["monetary_quantum"]):
            raise ValueError(
                "Original loan date and monetary quantum must match the advisory context"
            )
    expected = _basis(company, config)
    for scenario in deal["scenarios"]:
        forecast = scenario["forecast"]
        if (
            forecast["basis"] != expected.model_dump(mode="json")
            or forecast["opening_end"] != deal["origination_date"]
        ):
            raise ValueError(
                "Embedded forecast uses a different company, reporting basis, currency or period"
            )
    _check_embedded_evidence(payload, expected, config.period_end)
    pins = {}
    if sources.forecast_run_id is not None:
        pins["forecast"], upstream = _pin_forecast(
            session, config, expected, sources.forecast_run_id, deal["scenarios"]
        )
        if (
            upstream is not None
            and sources.analysis_run_id is not None
            and upstream != sources.analysis_run_id
        ):
            raise ValueError("Referenced forecast uses a different analysis run")
        deal["scenarios"] = []
    if sources.analysis_run_id is not None:
        pins["analysis"] = _pin_analysis(
            session, config, expected, sources.analysis_run_id
        )
    if sources.credit_run_id is not None:
        pins["credit"] = _pin_credit(session, config, sources)
    return payload, pins, _config_hash(config, payload, pins)


def _audit(session, actor_id, action, entity, entity_id, *, after, before=None):
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action=action,
            entity_type=entity,
            entity_id=str(entity_id),
            before_json=before,
            after_json=after,
        )
    )
    session.flush()


def _write_savepoint(session: Session):
    # Python's SQLite legacy transaction mode does not start a transaction
    # for a SELECT or SAVEPOINT. An outer transaction keeps rollback real.
    connection = session.connection()
    if (
        connection.dialect.name == "sqlite"
        and not connection.connection.driver_connection.in_transaction
    ):
        connection.exec_driver_sql("BEGIN")
    return session.begin_nested()


def _insert_version(
    session, config, previous, prepared, sources, change_reason, actor_id
):
    payload, pins, sha = prepared
    number = previous.version + 1 if previous else 1
    version = AdvisoryConfigVersion(
        config_id=config.id,
        version=number,
        supersedes_id=previous.id if previous else None,
        config_sha256=sha,
        source_snapshot_json=pins,
        inputs_json=payload,
        change_reason=change_reason,
        created_by=actor_id,
        **sources.model_dump(),
    )
    session.add(version)
    config.current_version = number
    session.flush()
    _audit(
        session,
        actor_id,
        "advisory_config_versioned" if previous else "advisory_config_created",
        "advisory_config_version",
        version.id,
        before={"version": previous.version, "config_sha256": previous.config_sha256}
        if previous
        else None,
        after={
            "config_id": str(config.id),
            "advisory_type": config.advisory_type,
            "version": number,
            "config_sha256": sha,
        },
    )
    return version


def create_advisory_config(
    session: Session,
    *,
    company_id: UUID,
    advisory_type: AdvisoryType,
    name: str,
    scope: str,
    standard: str | None,
    currency: str,
    amount_unit: str,
    period_end: date,
    inputs: AdvisoryInput,
    sources: AdvisorySources | None = None,
    change_reason: str = "Initial advisory configuration",
    actor_id: UUID | None = None,
) -> tuple[AdvisoryConfig, AdvisoryConfigVersion]:
    """Create a configuration and its first immutable version in the caller's transaction."""
    _contracts(advisory_type)
    if (
        not name.strip()
        or len(name.strip()) > 255
        or not change_reason.strip()
        or not amount_unit.strip()
        or len(amount_unit.strip()) > 64
        or len(currency) != 3
        or not currency.isascii()
        or not currency.isalpha()
        or scope not in {"consolidated", "standalone"}
        or (standard and len(standard) > 32)
    ):
        raise ValueError("Invalid advisory configuration metadata")
    company = session.get(Company, company_id)
    if company is None:
        raise LookupError("Advisory company not found")
    config = AdvisoryConfig(
        company_id=company.id,
        advisory_type=advisory_type,
        name=name.strip(),
        scope=scope,
        standard=standard,
        currency=currency.upper(),
        amount_unit=amount_unit.strip(),
        period_end=period_end,
        current_version=1,
        created_by=actor_id,
    )
    sources = sources or AdvisorySources()
    prepared = _prepare_version(session, config, company, inputs, sources)
    with _write_savepoint(session):
        session.add(config)
        session.flush()
        version = _insert_version(
            session, config, None, prepared, sources, change_reason.strip(), actor_id
        )
    return config, version


def get_advisory_config(session: Session, config_id: UUID) -> AdvisoryConfig:
    config = session.get(AdvisoryConfig, config_id)
    if config is None:
        raise LookupError("Advisory configuration not found")
    return config


def get_advisory_version(
    session: Session, config_id: UUID, version: int | None = None
) -> AdvisoryConfigVersion:
    if version is None:
        version = get_advisory_config(session, config_id).current_version
    row = session.scalar(
        select(AdvisoryConfigVersion).where(
            AdvisoryConfigVersion.config_id == config_id,
            AdvisoryConfigVersion.version == version,
        )
    )
    if row is None:
        raise LookupError("Advisory configuration version not found")
    return row


def append_advisory_version(
    session: Session,
    *,
    config_id: UUID,
    inputs: AdvisoryInput,
    change_reason: str,
    sources: AdvisorySources | None = None,
    actor_id: UUID | None = None,
) -> AdvisoryConfigVersion:
    if not change_reason.strip():
        raise ValueError("Advisory change reason is required")
    config = session.scalar(
        select(AdvisoryConfig)
        .where(AdvisoryConfig.id == config_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if config is None:
        raise LookupError("Advisory configuration not found")
    previous = get_advisory_version(session, config.id, config.current_version)
    if sources is None:
        sources = AdvisorySources(
            analysis_run_id=previous.analysis_run_id,
            forecast_run_id=previous.forecast_run_id,
            credit_run_id=previous.credit_run_id,
        )
    company = session.get(Company, config.company_id)
    prepared = _prepare_version(session, config, company, inputs, sources)
    with _write_savepoint(session):
        return _insert_version(
            session,
            config,
            previous,
            prepared,
            sources,
            change_reason.strip(),
            actor_id,
        )


def _limit(limit: int) -> int:
    if not 1 <= limit <= 250:
        raise ValueError("Advisory list limit must be in [1, 250]")
    return limit


def list_advisory_configs(
    session: Session,
    *,
    company_id: UUID | None = None,
    advisory_type: AdvisoryType | None = None,
    limit: int = 50,
) -> list[AdvisoryConfig]:
    stmt = select(AdvisoryConfig)
    if company_id is not None:
        stmt = stmt.where(AdvisoryConfig.company_id == company_id)
    if advisory_type is not None:
        _contracts(advisory_type)
        stmt = stmt.where(AdvisoryConfig.advisory_type == advisory_type)
    return list(
        session.scalars(
            stmt.order_by(AdvisoryConfig.created_at.desc(), AdvisoryConfig.id).limit(
                _limit(limit)
            )
        )
    )


def list_advisory_versions(
    session: Session, config_id: UUID, *, limit: int = 50
) -> list[AdvisoryConfigVersion]:
    get_advisory_config(session, config_id)
    return list(
        session.scalars(
            select(AdvisoryConfigVersion)
            .where(
                AdvisoryConfigVersion.config_id == config_id,
            )
            .order_by(AdvisoryConfigVersion.version.desc())
            .limit(_limit(limit))
        )
    )


def load_advisory_inputs(
    session: Session, version: AdvisoryConfigVersion
) -> AdvisoryInput:
    """Reassemble linked scenario inputs from the exact immutable rows."""
    config = version.config
    input_type, _, _, _ = _contracts(config.advisory_type)
    if (
        _config_hash(config, version.inputs_json, version.source_snapshot_json)
        != version.config_sha256
    ):
        raise ValueError("Advisory configuration hash mismatch")
    payload = dict(version.inputs_json)
    if version.forecast_run_id is not None:
        pin = version.source_snapshot_json["forecast"]
        scenario_ids = [UUID(value) for value in pin["scenario_ids"]]
        indexed = {
            row.id: row
            for row in session.scalars(
                select(ForecastScenarioResultRow).where(
                    ForecastScenarioResultRow.forecast_run_id
                    == version.forecast_run_id,
                    ForecastScenarioResultRow.id.in_(scenario_ids),
                )
            )
        }
        if len(indexed) != len(scenario_ids):
            raise ValueError("Advisory forecast snapshot is missing")
        scenarios = [
            ScenarioResult.model_validate(
                _scenario_payload(indexed[row_id])
            ).model_dump(mode="json")
            for row_id in scenario_ids
        ]
        if _digest(scenarios) != pin["scenarios_sha256"]:
            raise ValueError("Advisory forecast snapshot hash mismatch")
        if config.advisory_type == "deal_structuring":
            payload["scenarios"] = scenarios
        else:
            payload["assessment"] = dict(payload["assessment"], scenarios=scenarios)
    return input_type.model_validate(payload)


def _summaries(result: AdvisoryResult) -> tuple[int, dict, bool, Decimal | None]:
    if isinstance(result, AdvisorResult):
        candidates = tuple(
            item.candidate
            for item in (*result.deal_alternatives, *result.operational_alternatives)
        )
        total = result.total_alternatives
        limit = result.request.evaluation_limit
        funding = (
            item.combined_net_funding
            for item in (*result.deal_alternatives, *result.operational_alternatives)
            if item.candidate.status == "feasible"
        )
        if any(
            index < 0
            or index >= len(result.deal_alternatives)
            or result.deal_alternatives[index].candidate.status != "feasible"
            for index in result.feasible_deal_order
        ):
            raise ValueError(
                "Counterfactual ranking must reference feasible deal alternatives"
            )
    else:
        candidates = result.candidates
        total = result.total_search_space
        limit = result.inputs.evaluation_limit
        funding = (
            item.net_funding
            if isinstance(result, DealSearchResult)
            else item.net_usable_proceeds
            for item in candidates
            if item.status == "feasible"
        )
        feasible = {item.ordinal for item in candidates if item.status == "feasible"}
        if (
            tuple(item.ordinal for item in candidates)
            != tuple(range(1, len(candidates) + 1))
            or len(set(result.frontier)) != len(result.frontier)
            or not set(result.frontier) <= feasible
            or any(
                choice.candidate_ordinal not in feasible
                for choice in result.alternatives
            )
        ):
            raise ValueError(
                "Invalid candidate ordering, frontier or selected alternative"
            )
    counts = Counter(item.status for item in candidates)
    by_status = {status: counts[status] for status in STATUSES}
    if (
        result.evaluated != len(candidates)
        or not 0 <= result.evaluated <= min(limit, total, MAX_EVALUATIONS)
        or result.truncated != (result.evaluated < total)
        or sum(by_status.values()) != result.evaluated
        or (not isinstance(result, AdvisorResult) and result.counts != by_status)
    ):
        raise ValueError("Inconsistent advisory search summary")
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        coverage = Decimal(result.evaluated) / total if total else Decimal(1)
    if coverage != result.coverage:
        raise ValueError("Inconsistent advisory coverage")
    maximum = max((value for value in funding if value is not None), default=None)
    return total, by_status, result.truncated, maximum


def persist_advisory_run(
    session: Session,
    *,
    config_version_id: UUID,
    result: AdvisoryResult,
    actor_id: UUID | None = None,
    idempotency_key: str | None = None,
    engine_version: str | None = None,
) -> tuple[AdvisoryRun, bool]:
    """Persist a completed result and audit atomically, without committing the caller's work."""
    if idempotency_key is not None and (
        actor_id is None or not idempotency_key.strip() or len(idempotency_key) > 128
    ):
        raise ValueError("An idempotency key requires an actor and 1–128 characters")
    version = session.get(AdvisoryConfigVersion, config_version_id)
    if version is None:
        raise LookupError("Advisory configuration version not found")
    _, result_type, input_key, engine_default = _contracts(version.config.advisory_type)
    if not isinstance(result, result_type):
        raise TypeError("Result does not match the advisory type")
    engine_version = engine_default if engine_version is None else engine_version
    if not engine_version.strip() or len(engine_version) > 32:
        raise ValueError("Invalid advisory engine version")
    expected = load_advisory_inputs(session, version).model_dump(mode="json")
    payload = result.model_dump(mode="json")
    if payload[input_key] != expected:
        raise ValueError("Result inputs differ from the immutable configuration")
    total, counts, truncated, maximum = _summaries(result)
    result_sha = _digest(payload, MAX_RESULT_BYTES)
    del payload[input_key]
    input_sha = _digest(
        {
            "config_version_id": str(version.id),
            "config_sha256": version.config_sha256,
            "engine_version": engine_version,
        }
    )

    def match(run: AdvisoryRun):
        if run.config_version_id != version.id or run.input_sha256 != input_sha:
            raise ValueError(
                "Idempotency key was already used with different advisory inputs"
            )
        if run.result_sha256 != result_sha:
            raise ValueError(
                "Existing advisory inputs already produced a different result"
            )
        return run

    def by_key():
        if idempotency_key is None:
            return None
        run = session.scalar(
            select(AdvisoryRun)
            .options(defer(AdvisoryRun.result_json))
            .join(AdvisoryRunKey, AdvisoryRunKey.run_id == AdvisoryRun.id)
            .where(
                AdvisoryRunKey.actor_id == actor_id,
                AdvisoryRunKey.idempotency_key == idempotency_key,
            )
        )
        return match(run) if run is not None else None

    def by_input():
        run = session.scalar(
            select(AdvisoryRun)
            .options(defer(AdvisoryRun.result_json))
            .where(
                AdvisoryRun.config_version_id == version.id,
                AdvisoryRun.input_sha256 == input_sha,
            )
        )
        return match(run) if run is not None else None

    existing = by_key()
    if existing is not None:
        return existing, False
    try:
        with _write_savepoint(session):
            run = by_input()
            created = False
            if run is None:
                try:
                    with session.begin_nested():
                        run = AdvisoryRun(
                            config_version_id=version.id,
                            engine_version=engine_version,
                            input_sha256=input_sha,
                            result_sha256=result_sha,
                            total_search_space=Decimal(total),
                            max_feasible_net_funding=maximum,
                            evaluated=result.evaluated,
                            truncated=truncated,
                            result_json=payload,
                            created_by=actor_id,
                            **counts,
                        )
                        session.add(run)
                        session.flush()
                    created = True
                except IntegrityError:
                    run = by_input()
                    if run is None:
                        raise
            if idempotency_key is not None:
                session.add(
                    AdvisoryRunKey(
                        actor_id=actor_id,
                        idempotency_key=idempotency_key,
                        run_id=run.id,
                    )
                )
                session.flush()
            if created:
                _audit(
                    session,
                    actor_id,
                    "advisory_run_persisted",
                    "advisory_run",
                    run.id,
                    after={
                        "config_version_id": str(version.id),
                        "engine_version": engine_version,
                        "input_sha256": input_sha,
                        "result_sha256": result_sha,
                        "evaluated": result.evaluated,
                    },
                )
            return run, created
    except IntegrityError:
        existing = by_key()
        if existing is not None:
            return existing, False
        raise


def get_advisory_run(session: Session, run_id: UUID) -> AdvisoryRun:
    run = session.get(AdvisoryRun, run_id)
    if run is None:
        raise LookupError("Advisory run not found")
    return run


def load_advisory_result(session: Session, run_id: UUID) -> AdvisoryResult:
    run = get_advisory_run(session, run_id)
    version = run.config_version
    _, result_type, input_key, _ = _contracts(version.config.advisory_type)
    payload = dict(run.result_json)
    payload[input_key] = load_advisory_inputs(session, version).model_dump(mode="json")
    if _digest(payload) != run.result_sha256:
        raise ValueError("Advisory result hash mismatch")
    return result_type.model_validate(payload)


def list_advisory_runs(
    session: Session,
    *,
    company_id: UUID | None = None,
    config_id: UUID | None = None,
    advisory_type: AdvisoryType | None = None,
    feasibility: str | None = None,
    limit: int = 50,
) -> list[AdvisoryRun]:
    stmt = (
        select(AdvisoryRun)
        .options(defer(AdvisoryRun.result_json))
        .join(AdvisoryRun.config_version)
        .join(AdvisoryConfigVersion.config)
    )
    if company_id is not None:
        stmt = stmt.where(AdvisoryConfig.company_id == company_id)
    if config_id is not None:
        stmt = stmt.where(AdvisoryConfig.id == config_id)
    if advisory_type is not None:
        _contracts(advisory_type)
        stmt = stmt.where(AdvisoryConfig.advisory_type == advisory_type)
    if feasibility is not None:
        if feasibility not in STATUSES:
            raise ValueError("Unknown advisory feasibility status")
        stmt = stmt.where(getattr(AdvisoryRun, feasibility) > 0)
    return list(
        session.scalars(
            stmt.order_by(AdvisoryRun.created_at.desc(), AdvisoryRun.id).limit(
                _limit(limit)
            )
        )
    )


def _position(values, ordinal):
    if not 1 <= ordinal <= len(values):
        raise LookupError("Advisory candidate or alternative not found")
    return deepcopy(values[ordinal - 1])


def get_advisory_candidate(
    session: Session, run_id: UUID, ordinal: int, *, group: str = "deal"
) -> dict:
    run = get_advisory_run(session, run_id)
    payload = run.result_json
    if run.config_version.config.advisory_type == "counterfactual_credit":
        if group == "original" and ordinal == 1:
            return deepcopy(payload["original"])
        if group in {"deal", "operational"}:
            return _position(payload[f"{group}_alternatives"], ordinal)["candidate"]
    elif group == "deal":
        return _position(payload["candidates"], ordinal)
    raise LookupError("Unknown advisory candidate group")


def get_advisory_alternative(
    session: Session, run_id: UUID, ordinal: int, *, group: str = "deal"
) -> dict:
    run = get_advisory_run(session, run_id)
    if run.config_version.config.advisory_type == "counterfactual_credit":
        if group in {"deal", "operational"}:
            return _position(run.result_json[f"{group}_alternatives"], ordinal)
    elif group == "deal":
        return _position(run.result_json["alternatives"], ordinal)
    raise LookupError("Unknown advisory alternative group")
