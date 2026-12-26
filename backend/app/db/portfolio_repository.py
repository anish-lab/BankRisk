"""Versioned exact portfolio storage. Callers own transaction commit and delivery."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from backend.app.analysis.portfolio_optimization import (
    Candidate,
    OptimizationRequest,
    OptimizationResult,
    optimize_portfolio,
)
from backend.app.analysis.portfolio_risk import (
    MonetaryBasis,
    PortfolioRequest,
    PortfolioResult,
    analyze_portfolio,
)
from backend.app.analysis.portfolio_stress import (
    RankMetric,
    SensitivityAxis,
    StressComparison,
    StressRequest,
    StressScenario,
    StressSensitivity,
    compare_stress,
    stress_sensitivity,
)
from backend.app.db.advisory_repository import (
    MAX_INPUT_BYTES,
    MAX_RESULT_BYTES,
    _audit,
    _check_embedded_evidence,
    _digest,
    _scenario_payload,
    _write_savepoint,
)
from backend.app.db.models import (
    AdvisoryRun,
    Company,
    CreditAssessmentRun,
    CreditConfigVersion,
    ForecastConfigVersion,
    ForecastRun,
    PortfolioConfig,
    PortfolioRun,
    PortfolioRunKey,
    PortfolioVersion,
    User,
)
from backend.app.schemas.analysis import Basis
from backend.app.schemas.catalog import Contract, Text
from backend.app.services.advisory import public_advisory

RunKind = Literal["assessment", "stress", "sensitivity", "optimization"]
RunStatus = Literal["complete", "incomplete", "invalid"]
PortfolioExecutionResult = (
    PortfolioResult | StressComparison | StressSensitivity | OptimizationResult
)
_ENGINES = {
    "assessment": ("phase6-a-v1", PortfolioResult),
    "stress": ("phase6-b-v1", StressComparison),
    "sensitivity": ("phase6-b-v1", StressSensitivity),
    "optimization": ("phase6-c-v1", OptimizationResult),
}
_CANDIDATE_STATES = frozenset(("feasible", "infeasible", "incomplete", "invalid"))


class BorrowerBinding(Contract):
    company_id: UUID
    scope: Literal["consolidated", "standalone"]
    standard: str | None = None


class AssessmentExecution(Contract):
    kind: Literal["assessment"] = "assessment"


class StressExecution(Contract):
    kind: Literal["stress"] = "stress"
    request: StressRequest
    scenarios: tuple[StressScenario, ...] = ()
    forecast_versions: dict[Text, UUID] = Field(default_factory=dict)
    metric: RankMetric = "expected_loss"


class SensitivityExecution(Contract):
    kind: Literal["sensitivity"] = "sensitivity"
    request: StressRequest
    template: StressScenario
    axes: tuple[SensitivityAxis, ...] = Field(min_length=1, max_length=2)
    forecast_versions: dict[Text, UUID] = Field(default_factory=dict)
    metric: RankMetric = "expected_loss"


class OptimizationExecution(Contract):
    kind: Literal["optimization"] = "optimization"
    request: OptimizationRequest
    opportunity_borrowers: dict[Text, BorrowerBinding] = Field(default_factory=dict)
    forecast_versions: dict[Text, UUID] = Field(default_factory=dict)
    affordability_runs: dict[Text, UUID] = Field(default_factory=dict)


PortfolioExecution = (
    AssessmentExecution | StressExecution | SensitivityExecution | OptimizationExecution
)
_EXECUTION = TypeAdapter(Annotated[PortfolioExecution, Field(discriminator="kind")])


def _sha(payload, limit=None):
    return _digest(payload, limit, label="Portfolio")


def _writer(session, actor_id, owner_id=None):
    actor = session.get(User, actor_id)
    if not actor or not actor.is_active or actor.role not in {"analyst", "admin"}:
        raise PermissionError(
            "Portfolio writes require an active analyst or administrator"
        )
    if owner_id is not None and actor.id != owner_id and actor.role != "admin":
        raise PermissionError("Portfolio writes require the owner or an administrator")


def _reporting_context(request, basis):
    if (
        len(basis.scale) > 64
        or request.conversion
        and request.conversion.target != basis
    ):
        raise ValueError("Invalid portfolio reporting scale or conversion target")
    if request.pro_forma_basis is not None and request.pro_forma_basis != basis:
        raise ValueError("Portfolio reporting unit differs from its pro forma basis")
    if (
        request.facilities
        and request.conversion is None
        and all(row.money != basis for row in request.facilities)
    ):
        raise ValueError(
            "Reporting basis must match a native slice or the explicit conversion target"
        )


def _bindings(session, facilities, bindings):
    ids = {item.borrower_id for item in facilities}
    if set(bindings) - ids or len(
        {item.company_id for item in bindings.values()}
    ) != len(bindings):
        raise ValueError("Company bindings must identify distinct portfolio borrowers")
    pins = {}
    for borrower, binding in sorted(bindings.items()):
        company = session.get(Company, binding.company_id)
        if company is None:
            raise LookupError("Bound borrower company not found")
        pins[borrower] = binding.model_dump(mode="json") | {
            "legal_name": company.legal_name
        }
    return pins


def _evidence(value, borrower, currency, period_end):
    if borrower:
        _check_embedded_evidence(
            value,
            Basis(
                company=borrower["legal_name"],
                scope=borrower["scope"],
                standard=borrower["standard"],
                currency=currency,
            ),
            period_end,
        )
    elif isinstance(value, dict):
        if isinstance(value.get("key"), dict) and "basis" in value["key"]:
            raise ValueError("Embedded borrower evidence requires a company binding")
        for item in value.values():
            _evidence(item, None, currency, period_end)
    elif isinstance(value, list):
        for item in value:
            _evidence(item, None, currency, period_end)


def _upstream_context(header, borrower, currency, valuation, period, *, exact=False):
    if (
        not borrower
        or str(header.company_id) != borrower["company_id"]
        or (header.scope, header.standard, header.currency)
        != (borrower["scope"], borrower["standard"], currency)
        or (period != valuation if exact else period > valuation)
    ):
        raise ValueError(
            "Source company, reporting basis, currency or period is incompatible"
        )


def _same_unit(unit, money):
    return (
        isinstance(unit, str)
        and unit.casefold().removeprefix(money.currency.casefold() + " ").strip()
        == money.scale.casefold()
    )


def _facilities(session, facilities, bindings, valuation):
    pins = {}
    for item in facilities:
        borrower = bindings.get(item.borrower_id)
        _evidence(
            item.model_dump(mode="json"), borrower, item.money.currency, valuation
        )
        source = {}
        for field, model in (
            ("assessment_ref", CreditAssessmentRun),
            ("advisory_ref", AdvisoryRun),
        ):
            reference = getattr(item, field)
            if reference is None:
                continue
            if not borrower:
                raise ValueError(
                    "An upstream facility reference requires a borrower company binding"
                )
            try:
                key = UUID(reference)
            except ValueError as exc:
                raise ValueError(
                    "Facility source references must identify persisted runs by UUID"
                ) from exc
            run = session.get(
                model,
                key,
                options=(defer(model.result_json),) if model is AdvisoryRun else (),
            )
            if run is None:
                raise LookupError("Referenced facility source run not found")
            version = (
                session.get(CreditConfigVersion, run.config_version_id)
                if model is CreditAssessmentRun
                else run.config_version
            )
            header = version.config
            period = (
                run.period_end if model is CreditAssessmentRun else header.period_end
            )
            _upstream_context(header, borrower, item.money.currency, valuation, period)
            if model is CreditAssessmentRun and (
                run.company_id != header.company_id
                or run.currency != header.currency
                or period != header.period_end
            ):
                raise ValueError(
                    "Credit run context differs from its pinned configuration"
                )
            unit = (
                version.existing_debt_schedule_json.get("_amount_unit")
                if model is CreditAssessmentRun
                else header.amount_unit
            )
            if not _same_unit(unit, item.money):
                raise ValueError(
                    "Facility source has missing or incompatible monetary scale"
                )
            source[field] = {
                "run_id": str(run.id),
                "config_version_id": str(version.id),
                "config_sha256": version.config_sha256,
                "input_sha256": run.input_sha256,
                **(
                    {"result_sha256": run.result_sha256} if model is AdvisoryRun else {}
                ),
            }
        if source:
            pins[item.facility_id] = source
    return pins


def _version_hash(config_id, portfolio, sources, basis):
    return _sha(
        {
            "config_id": str(config_id),
            "inputs": portfolio,
            "sources": sources,
            "valuation_date": portfolio["valuation_date"],
            "reporting_basis": basis.model_dump(mode="json"),
        },
        MAX_INPUT_BYTES,
    )


def _prepare_version(session, config_id, request, basis, borrowers):
    payload = request.model_dump(mode="json")
    _sha(payload, MAX_INPUT_BYTES)
    request = PortfolioRequest.model_validate(payload)
    _reporting_context(request, basis)
    bound = _bindings(session, request.facilities, borrowers)
    sources = {
        "borrowers": bound,
        "facilities": _facilities(
            session, request.facilities, bound, request.valuation_date
        ),
    }
    return payload, sources, _version_hash(config_id, payload, sources, basis)


def _reason(reason):
    value = reason.strip()
    if not value or len(value) > 2048:
        raise ValueError("Change reason requires 1–2048 characters")
    return value


def _insert_version(session, config, basis, prepared, previous, reason, actor_id):
    payload, sources, digest = prepared
    version = PortfolioVersion(
        config_id=config.id,
        version=previous.version + 1 if previous else 1,
        supersedes_id=previous.id if previous else None,
        currency=basis.currency,
        amount_unit=basis.scale,
        valuation_date=date.fromisoformat(payload["valuation_date"]),
        config_sha256=digest,
        portfolio_json=payload,
        source_snapshot_json=sources,
        change_reason=reason,
        created_by=actor_id,
    )
    session.add(version)
    config.current_version = version.version
    session.flush()
    _audit(
        session,
        actor_id,
        "portfolio_version_created",
        "portfolio_config_version",
        version.id,
        before={"id": str(previous.id), "config_sha256": previous.config_sha256}
        if previous
        else None,
        after={
            "config_id": str(config.id),
            "version": version.version,
            "config_sha256": digest,
        },
    )
    return version


def create_portfolio_config(
    session: Session,
    *,
    name: str,
    reporting_basis: MonetaryBasis,
    request: PortfolioRequest,
    actor_id: UUID,
    borrowers: dict[str, BorrowerBinding] | None = None,
    reason: str = "Initial portfolio configuration",
) -> tuple[PortfolioConfig, PortfolioVersion]:
    _writer(session, actor_id)
    name = name.strip()
    if not name or len(name) > 255:
        raise ValueError("Portfolio name requires 1–255 characters")
    reason = _reason(reason)
    config = PortfolioConfig(owner_id=actor_id, name=name, current_version=1)
    with _write_savepoint(session):
        session.add(config)
        session.flush()
        prepared = _prepare_version(
            session, config.id, request, reporting_basis, borrowers or {}
        )
        version = _insert_version(
            session, config, reporting_basis, prepared, None, reason, actor_id
        )
    return config, version


def get_portfolio_config(session: Session, config_id: UUID) -> PortfolioConfig:
    row = session.get(PortfolioConfig, config_id)
    if row is None:
        raise LookupError("Portfolio configuration not found")
    return row


def get_portfolio_version(
    session: Session, config_id: UUID, version: int | UUID | None = None
) -> PortfolioVersion:
    if version is None:
        version = get_portfolio_config(session, config_id).current_version
    column = (
        PortfolioVersion.id if isinstance(version, UUID) else PortfolioVersion.version
    )
    row = session.scalar(
        select(PortfolioVersion).where(
            PortfolioVersion.config_id == config_id, column == version
        )
    )
    if row is None:
        raise LookupError("Version is unavailable in this portfolio")
    return row


def append_portfolio_version(
    session: Session,
    *,
    config_id: UUID,
    request: PortfolioRequest,
    actor_id: UUID,
    reason: str,
    reporting_basis: MonetaryBasis | None = None,
    borrowers: dict[str, BorrowerBinding] | None = None,
) -> PortfolioVersion:
    reason = _reason(reason)
    with _write_savepoint(session):
        config = session.scalar(
            select(PortfolioConfig)
            .where(PortfolioConfig.id == config_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if config is None:
            raise LookupError("Portfolio configuration not found")
        _writer(session, actor_id, config.owner_id)
        previous = get_portfolio_version(session, config_id, config.current_version)
        load_portfolio_inputs(previous)
        if borrowers is None:
            borrowers = {
                key: BorrowerBinding.model_validate(
                    {name: value[name] for name in BorrowerBinding.model_fields}
                )
                for key, value in previous.source_snapshot_json["borrowers"].items()
            }
        basis = reporting_basis or MonetaryBasis(
            currency=previous.currency, scale=previous.amount_unit
        )
        prepared = _prepare_version(session, config_id, request, basis, borrowers)
        return _insert_version(
            session, config, basis, prepared, previous, reason, actor_id
        )


def load_portfolio_inputs(version: PortfolioVersion) -> PortfolioRequest:
    basis = MonetaryBasis(currency=version.currency, scale=version.amount_unit)
    if (
        version.portfolio_json.get("valuation_date")
        != version.valuation_date.isoformat()
        or _version_hash(
            version.config_id,
            version.portfolio_json,
            version.source_snapshot_json,
            basis,
        )
        != version.config_sha256
    ):
        raise ValueError("Portfolio configuration hash mismatch")
    return PortfolioRequest.model_validate(version.portfolio_json)


def _run_sources(session, version, execution):
    bound = dict(version.source_snapshot_json["borrowers"])
    if isinstance(execution, AssessmentExecution):
        return {}
    request = execution.request
    forecasts = (
        request.stress_forecasts
        if isinstance(execution, OptimizationExecution)
        else request.borrower_forecasts
    )
    pins = {}
    if isinstance(execution, OptimizationExecution):
        offers = tuple(item.facility for item in request.opportunities)
        if set(execution.opportunity_borrowers) & {
            item.borrower_id for item in request.portfolio.facilities
        }:
            raise ValueError("Run cannot rebind a borrower on the pinned portfolio")
        supplemental = _bindings(session, offers, execution.opportunity_borrowers)
        if {value["company_id"] for value in supplemental.values()} & {
            value["company_id"] for value in bound.values()
        }:
            raise ValueError("An opportunity cannot duplicate a bound borrower company")
        bound.update(supplemental)
        pins["opportunity_borrowers"] = supplemental
        pins["opportunity_sources"] = _facilities(
            session, offers, bound, version.valuation_date
        )
        pins["affordability"] = _affordability_sources(
            session, execution, bound, version.valuation_date
        )
    if execution.forecast_versions.keys() - forecasts.keys():
        raise ValueError("Forecast version pin has no corresponding borrower forecast")
    pins["forecasts"] = {}
    for key, forecast in forecasts.items():
        context = bound.get(key)
        currency = forecast.history.basis.currency
        snapshot = forecast.model_dump(mode="json")
        _evidence(snapshot, context, currency, version.valuation_date)
        if context and (
            snapshot["history"]["basis"] != _basis_dict(context, currency)
            or forecast.history.end != version.valuation_date
        ):
            raise ValueError("Borrower forecast uses an incompatible pinned context")
        if key not in execution.forecast_versions:
            continue
        source = session.get(ForecastConfigVersion, execution.forecast_versions[key])
        if source is None:
            raise LookupError("Referenced forecast configuration version not found")
        _upstream_context(
            source.config,
            context,
            currency,
            version.valuation_date,
            source.config.opening_end,
            exact=True,
        )
        if not any(
            facility.borrower_id == key
            and facility.money.currency == currency
            and facility.money.scale == "units"
            for facility in (
                *request.portfolio.facilities,
                *(
                    tuple(item.facility for item in request.opportunities)
                    if isinstance(execution, OptimizationExecution)
                    else ()
                ),
            )
        ):
            raise ValueError(
                "A linked forecast requires a compatible normalized-unit facility"
            )
        if any(
            (
                snapshot["history"] != source.historical_snapshot_json,
                snapshot["opening_overrides"] != source.opening_overrides_json,
                snapshot["annual"] != source.annual_assumptions_json,
                snapshot["minimum_cash"] != source.minimum_cash_json,
                forecast.monetary_quantum != source.monetary_quantum,
                forecast.use_suggestions != source.use_suggestions,
            )
        ):
            raise ValueError(
                "Borrower forecast inputs differ from the immutable forecast version"
            )
        pins["forecasts"][key] = {
            "config_version_id": str(source.id),
            "config_sha256": source.config_sha256,
        }
    return pins


def _basis_dict(binding, currency):
    return {
        "company": binding["legal_name"],
        "scope": binding["scope"],
        "standard": binding["standard"],
        "currency": currency,
    }


def _affordability_sources(session, execution, bindings, valuation):
    request = execution.request
    if execution.affordability_runs.keys() - request.affordability.keys():
        raise ValueError("Forecast run pin has no corresponding affordability input")
    pins = {}
    for key, inputs in request.affordability.items():
        context = bindings.get(key)
        currency = request.money.currency
        snapshot = inputs.model_dump(mode="json")
        _evidence(snapshot, context, currency, valuation)
        if context and any(
            item["forecast"]["basis"] != _basis_dict(context, currency)
            or item["forecast"]["opening_end"] != valuation.isoformat()
            for item in snapshot["forecasts"]
        ):
            raise ValueError(
                "Affordability forecast uses an incompatible borrower context"
            )
        if key not in execution.affordability_runs:
            continue
        run = session.get(ForecastRun, execution.affordability_runs[key])
        if run is None:
            raise LookupError("Referenced affordability forecast run not found")
        if run.status != "completed" or request.money.scale != "units":
            raise ValueError(
                "Affordability requires a completed normalized forecast run"
            )
        source = run.config_version
        _upstream_context(
            source.config,
            context,
            currency,
            valuation,
            source.config.opening_end,
            exact=True,
        )
        rows = {item.scenario_name: item for item in run.scenario_results}
        names = [item["scenario"]["name"] for item in snapshot["forecasts"]]
        if len(set(names)) != len(names) or any(
            name not in rows or item != _scenario_payload(rows[name])
            for name, item in zip(names, snapshot["forecasts"], strict=True)
        ):
            raise ValueError(
                "Affordability inputs differ from the immutable forecast run"
            )
        pins[key] = {
            "run_id": str(run.id),
            "input_sha256": run.input_sha256,
            "config_version_id": str(source.id),
            "config_sha256": source.config_sha256,
            "scenario_ids": [str(rows[name].id) for name in names],
        }
    return pins


def _input_hash(version, kind, engine, payload):
    return _sha(
        {
            "config_version_id": str(version.id),
            "config_sha256": version.config_sha256,
            "kind": kind,
            "engine_version": engine,
            "execution": payload,
        },
        MAX_INPUT_BYTES,
    )


def _run_inputs(session, version, execution):
    raw = execution.model_dump(mode="json")
    _sha(raw, MAX_INPUT_BYTES)
    execution = _EXECUTION.validate_python(raw)
    base = load_portfolio_inputs(version)
    if not isinstance(execution, AssessmentExecution):
        if raw["request"]["portfolio"] != version.portfolio_json:
            raise ValueError(
                "Execution portfolio differs from the pinned immutable version"
            )
        if isinstance(
            execution, OptimizationExecution
        ) and execution.request.money != MonetaryBasis(
            currency=version.currency, scale=version.amount_unit
        ):
            raise ValueError(
                "Optimization budget currency or scale differs from the pinned portfolio"
            )
        del raw["request"]["portfolio"]
    envelope = {"parameters": raw, "sources": _run_sources(session, version, execution)}
    return base, execution, envelope


def _evaluate(base, execution):
    if isinstance(execution, AssessmentExecution):
        return analyze_portfolio(base)
    if isinstance(execution, StressExecution):
        return compare_stress(
            execution.request, execution.scenarios, metric=execution.metric
        )
    if isinstance(execution, SensitivityExecution):
        return stress_sensitivity(
            execution.request,
            execution.template,
            execution.axes,
            metric=execution.metric,
        )
    return optimize_portfolio(execution.request)


def _headline(portfolio, version):
    if portfolio is None:
        return None
    basis = MonetaryBasis(currency=version.currency, scale=version.amount_unit)
    if portfolio.pro_forma and portfolio.pro_forma.money == basis:
        return portfolio.pro_forma
    for rows in (portfolio.converted, portfolio.native):
        if len(rows) == 1 and rows[0].money == basis:
            return rows[0]
    return None


def _summary(result, version):
    if isinstance(result, OptimizationResult):
        view = result.existing
        return {
            "status": "incomplete"
            if result.search.truncated or result.status_counts["incomplete"]
            else "invalid"
            if result.status_counts["invalid"] == result.search.evaluated
            and result.search.evaluated
            else "complete",
            "exposure_at_default": view.exposure.ead,
            "expected_loss": view.risk.expected_loss,
            "has_feasible": bool(result.status_counts["feasible"]),
            "truncated": result.search.truncated,
        }
    if isinstance(result, PortfolioResult):
        portfolio = result
        status = (
            "incomplete"
            if portfolio.conversion_unavailable
            or any(
                view.risk.expected_loss is None
                or any(rule.status == "incomplete" for rule in view.policies)
                for view in (
                    *portfolio.native,
                    *portfolio.converted,
                    portfolio.pro_forma,
                )
                if view
            )
            else "complete"
        )
    else:
        portfolio = result.baseline.portfolio
        cases = (
            result.scenarios
            if isinstance(result, StressComparison)
            else tuple(cell.result for cell in result.cells)
        )
        status = (
            "invalid"
            if result.baseline.status == "invalid"
            else (
                "incomplete"
                if any(item.status != "complete" for item in (result.baseline, *cases))
                else "complete"
            )
        )
    view = _headline(portfolio, version)
    return {
        "status": status,
        "exposure_at_default": view.exposure.ead if view else None,
        "expected_loss": view.risk.expected_loss if view else None,
        "has_feasible": None,
        "truncated": None,
    }


@dataclass(frozen=True)
class PreparedPortfolioExecution:
    config_id: UUID
    version_id: UUID
    version_number: int
    config_sha256: str
    kind: RunKind
    engine_version: str
    input_sha256: str
    execution_json: dict
    base: PortfolioRequest
    execution: PortfolioExecution
    result_type: type
    summary_basis: MonetaryBasis


def prepare_portfolio_execution(
    session: Session,
    *,
    config_id: UUID,
    version_id: UUID,
    execution: PortfolioExecution,
    actor_id: UUID,
) -> PreparedPortfolioExecution:
    """Validate ownership and resolve immutable inputs without evaluating engines."""
    config = get_portfolio_config(session, config_id)
    _writer(session, actor_id, config.owner_id)
    version = get_portfolio_version(session, config_id, version_id)
    base, validated_exec, envelope = _run_inputs(session, version, execution)
    engine, result_type = _ENGINES[validated_exec.kind]
    input_sha = _input_hash(version, validated_exec.kind, engine, envelope)
    return PreparedPortfolioExecution(
        config_id=config.id,
        version_id=version.id,
        version_number=version.version,
        config_sha256=version.config_sha256,
        kind=validated_exec.kind,
        engine_version=engine,
        input_sha256=input_sha,
        execution_json=envelope,
        base=base,
        execution=validated_exec,
        result_type=result_type,
        summary_basis=MonetaryBasis(
            currency=version.currency, scale=version.amount_unit
        ),
    )


def publish_portfolio_run(
    session: Session,
    *,
    config_id: UUID,
    version_id: UUID,
    kind: RunKind,
    engine_version: str,
    input_sha256: str,
    execution_json: dict,
    result: PortfolioExecutionResult,
    actor_id: UUID,
    idempotency_key: str | None = None,
) -> tuple[PortfolioRun, bool]:
    """Atomically publish a precomputed portfolio result, actor key and audit event."""
    config = get_portfolio_config(session, config_id)
    _writer(session, actor_id, config.owner_id)
    if idempotency_key is not None and (
        not idempotency_key.strip() or len(idempotency_key) > 128
    ):
        raise ValueError("Idempotency keys require 1–128 characters")
    version = get_portfolio_version(session, config_id, version_id)
    expected_engine, result_type = _ENGINES[kind]
    if engine_version != expected_engine or not isinstance(result, result_type):
        raise TypeError("Portfolio result differs from its pinned engine or kind")
    if _input_hash(version, kind, engine_version, execution_json) != input_sha256:
        raise ValueError("Portfolio execution hash differs from its pinned version")

    def by_key():
        if idempotency_key is None:
            return None
        found = session.scalar(
            select(PortfolioRun)
            .options(defer(PortfolioRun.result_json))
            .join(PortfolioRunKey, PortfolioRunKey.run_id == PortfolioRun.id)
            .where(
                PortfolioRunKey.actor_id == actor_id,
                PortfolioRunKey.idempotency_key == idempotency_key,
            )
        )
        if found is not None and (
            found.config_version_id != version.id or found.input_sha256 != input_sha256
        ):
            raise ValueError("Idempotency key was used with different portfolio inputs")
        return found

    def by_input():
        return session.scalar(
            select(PortfolioRun)
            .options(defer(PortfolioRun.result_json))
            .where(
                PortfolioRun.config_version_id == version.id,
                PortfolioRun.input_sha256 == input_sha256,
            )
        )

    acknowledged = by_key()
    if acknowledged is not None:
        return acknowledged, False
    existing = by_input()
    payload = result.model_dump(mode="json")
    result_sha = _sha(payload, MAX_RESULT_BYTES)
    pending = (
        None
        if existing is not None
        else PortfolioRun(
            config_id=config_id,
            config_version_id=version_id,
            kind=kind,
            engine_version=engine_version,
            input_sha256=input_sha256,
            result_sha256=result_sha,
            result_json=payload,
            execution_json=execution_json,
            created_by=actor_id,
            **_summary(result, version),
        )
    )
    try:
        with _write_savepoint(session):
            run = existing
            created = False
            if run is None:
                try:
                    with session.begin_nested():
                        session.add(pending)
                        session.flush()
                        run = pending
                    created = True
                except IntegrityError:
                    run = by_input()
                    if run is None:
                        raise
                    if run.result_sha256 != result_sha:
                        raise ValueError(
                            "Concurrent portfolio execution returned different results"
                        ) from None
            if idempotency_key is not None:
                session.add(
                    PortfolioRunKey(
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
                    "portfolio_run_persisted",
                    "portfolio_run",
                    run.id,
                    after={
                        "config_id": str(config_id),
                        "config_version_id": str(version_id),
                        "kind": run.kind,
                        "input_sha256": run.input_sha256,
                        "result_sha256": run.result_sha256,
                        "status": run.status,
                    },
                )
            return run, created
    except IntegrityError:
        acknowledged = by_key()
        if acknowledged is not None:
            return acknowledged, False
        raise


def persist_portfolio_run(
    session: Session,
    *,
    config_id: UUID,
    version_id: UUID,
    execution: PortfolioExecution,
    actor_id: UUID,
    idempotency_key: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> tuple[PortfolioRun, bool]:
    """Evaluate pinned inputs and publish the result, actor key and audit together."""
    prepared = prepare_portfolio_execution(
        session,
        config_id=config_id,
        version_id=version_id,
        execution=execution,
        actor_id=actor_id,
    )
    if idempotency_key is not None and (
        not idempotency_key.strip() or len(idempotency_key) > 128
    ):
        raise ValueError("Idempotency keys require 1–128 characters")
    if idempotency_key is not None:
        found = session.scalar(
            select(PortfolioRun)
            .options(defer(PortfolioRun.result_json))
            .join(PortfolioRunKey, PortfolioRunKey.run_id == PortfolioRun.id)
            .where(
                PortfolioRunKey.actor_id == actor_id,
                PortfolioRunKey.idempotency_key == idempotency_key,
            )
        )
        if found is not None:
            if (
                found.config_version_id != prepared.version_id
                or found.input_sha256 != prepared.input_sha256
            ):
                raise ValueError(
                    "Idempotency key was used with different portfolio inputs"
                )
            return found, False
    existing = session.scalar(
        select(PortfolioRun)
        .options(defer(PortfolioRun.result_json))
        .where(
            PortfolioRun.config_version_id == prepared.version_id,
            PortfolioRun.input_sha256 == prepared.input_sha256,
        )
    )
    if existing is not None:
        return publish_portfolio_run(
            session,
            config_id=config_id,
            version_id=version_id,
            kind=prepared.kind,
            engine_version=prepared.engine_version,
            input_sha256=prepared.input_sha256,
            execution_json=prepared.execution_json,
            result=prepared.result_type.model_validate(
                load_portfolio_result(session, config_id, existing.id).model_dump(
                    mode="json"
                )
            ),
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )
    result = _evaluate(prepared.base, prepared.execution)
    if on_progress is not None:
        on_progress(1, 1)
    return publish_portfolio_run(
        session,
        config_id=config_id,
        version_id=version_id,
        kind=prepared.kind,
        engine_version=prepared.engine_version,
        input_sha256=prepared.input_sha256,
        execution_json=prepared.execution_json,
        result=result,
        actor_id=actor_id,
        idempotency_key=idempotency_key,
    )


def _page(limit, offset):
    if not 1 <= limit <= 250 or offset < 0:
        raise ValueError(
            "Portfolio pagination requires limit in [1, 250] and nonnegative offset"
        )


def list_portfolio_configs(
    session: Session, owner_id: UUID, *, limit: int = 50, offset: int = 0
):
    _page(limit, offset)
    return tuple(
        session.scalars(
            select(PortfolioConfig)
            .where(PortfolioConfig.owner_id == owner_id)
            .order_by(PortfolioConfig.created_at.desc(), PortfolioConfig.id)
            .limit(limit)
            .offset(offset)
        )
    )


def list_portfolio_versions(
    session: Session, config_id: UUID, *, limit: int = 50, offset: int = 0
):
    _page(limit, offset)
    get_portfolio_config(session, config_id)
    return tuple(
        session.scalars(
            select(PortfolioVersion)
            .where(PortfolioVersion.config_id == config_id)
            .order_by(PortfolioVersion.version.desc())
            .limit(limit)
            .offset(offset)
        )
    )


def list_portfolio_runs(
    session: Session,
    config_id: UUID,
    *,
    version_id: UUID | None = None,
    kind: RunKind | None = None,
    status: RunStatus | None = None,
    truncated: bool | None = None,
    has_feasible: bool | None = None,
    limit: int = 50,
    offset: int = 0,
):
    _page(limit, offset)
    get_portfolio_config(session, config_id)
    stmt = (
        select(PortfolioRun)
        .options(defer(PortfolioRun.result_json), defer(PortfolioRun.execution_json))
        .where(PortfolioRun.config_id == config_id)
    )
    if version_id is not None:
        get_portfolio_version(session, config_id, version_id)
        stmt = stmt.where(PortfolioRun.config_version_id == version_id)
    for value, column in (
        (kind, PortfolioRun.kind),
        (status, PortfolioRun.status),
        (truncated, PortfolioRun.truncated),
        (has_feasible, PortfolioRun.has_feasible),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    return tuple(
        session.scalars(
            stmt.order_by(PortfolioRun.created_at.desc(), PortfolioRun.id)
            .limit(limit)
            .offset(offset)
        )
    )


def get_portfolio_run(session: Session, config_id: UUID, run_id: UUID) -> PortfolioRun:
    row = session.scalar(
        select(PortfolioRun).where(
            PortfolioRun.config_id == config_id, PortfolioRun.id == run_id
        )
    )
    if row is None:
        raise LookupError("Run is unavailable in this portfolio")
    return row


def _verified_run(session, config_id, run_id):
    run = get_portfolio_run(session, config_id, run_id)
    version = get_portfolio_version(session, config_id, run.config_version_id)
    base = load_portfolio_inputs(version)
    if (
        _input_hash(version, run.kind, run.engine_version, run.execution_json)
        != run.input_sha256
        or _sha(run.result_json, MAX_RESULT_BYTES) != run.result_sha256
    ):
        raise ValueError("Portfolio run hash mismatch")
    return run, version, base


def load_portfolio_result(
    session: Session, config_id: UUID, run_id: UUID
) -> PortfolioExecutionResult:
    run, _, _ = _verified_run(session, config_id, run_id)
    return _ENGINES[run.kind][1].model_validate(run.result_json)


def load_portfolio_execution(
    session: Session, config_id: UUID, run_id: UUID
) -> PortfolioExecution:
    run, _, base = _verified_run(session, config_id, run_id)
    parameters = run.execution_json["parameters"]
    if run.kind != "assessment":
        parameters = parameters | {
            "request": parameters["request"] | {"portfolio": base}
        }
    return _EXECUTION.validate_python(parameters)


def _optimization(session, config_id, run_id):
    result = load_portfolio_result(session, config_id, run_id)
    if not isinstance(result, OptimizationResult):
        raise TypeError("Candidate retrieval requires an optimization run")
    return result


def _candidate(result, ordinal):
    if not 1 <= ordinal <= len(result.candidates):
        raise LookupError("Allocation candidate not found")
    candidate = result.candidates[ordinal - 1]
    if candidate.ordinal != ordinal:
        raise ValueError("Stored portfolio candidate ordering is inconsistent")
    return candidate


class CandidatePage(Contract):
    items: tuple[Candidate, ...]
    total: int
    limit: int
    offset: int


def list_portfolio_candidates(
    session: Session,
    config_id: UUID,
    run_id: UUID,
    *,
    feasibility: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> CandidatePage:
    _page(limit, offset)
    if feasibility is not None and feasibility not in _CANDIDATE_STATES:
        raise ValueError("Unknown portfolio candidate feasibility")
    result = _optimization(session, config_id, run_id)
    candidates = tuple(
        row
        for row in result.candidates
        if feasibility is None or row.status == feasibility
    )
    return CandidatePage(
        items=candidates[offset : offset + limit],
        total=len(candidates),
        limit=limit,
        offset=offset,
    )


def get_portfolio_candidate(
    session: Session, config_id: UUID, run_id: UUID, ordinal: int
) -> Candidate:
    return _candidate(_optimization(session, config_id, run_id), ordinal)


def get_selected_allocations(session: Session, config_id: UUID, run_id: UUID):
    return _optimization(session, config_id, run_id).frontiers


def _cases(result, ordinal, scope):
    if scope not in ("total", "new"):
        raise ValueError("Unknown portfolio scope")
    if isinstance(result, StressComparison):
        return (result.baseline, *result.scenarios)
    if isinstance(result, StressSensitivity):
        return (result.baseline, *(cell.result for cell in result.cells))
    if isinstance(result, OptimizationResult) and ordinal is not None:
        candidate = _candidate(result, ordinal)
        return candidate.total_stresses if scope == "total" else candidate.new_stresses
    raise ValueError("Scenario lookup requires a stress run or a candidate ordinal")


def get_portfolio_scenario(
    session: Session,
    config_id: UUID,
    run_id: UUID,
    name: str,
    *,
    ordinal: int | None = None,
    scope: Literal["total", "new"] = "total",
):
    result = load_portfolio_result(session, config_id, run_id)
    case = next(
        (item for item in _cases(result, ordinal, scope) if item.scenario.name == name),
        None,
    )
    if case is None:
        raise LookupError("Portfolio scenario not found")
    return case


def get_portfolio_facility_result(
    session: Session,
    config_id: UUID,
    run_id: UUID,
    facility_id: str,
    *,
    scenario: str | None = None,
    ordinal: int | None = None,
    scope: Literal["total", "new"] = "total",
):
    result = load_portfolio_result(session, config_id, run_id)
    if scope not in ("total", "new"):
        raise ValueError("Unknown portfolio scope")
    views = ()
    if scenario is not None or isinstance(
        result, (StressComparison, StressSensitivity)
    ):
        name = scenario or result.baseline.scenario.name
        case = next(
            (
                item
                for item in _cases(result, ordinal, scope)
                if item.scenario.name == name
            ),
            None,
        )
        if case and case.portfolio:
            views = case.portfolio.native
    elif isinstance(result, OptimizationResult):
        if ordinal is None:
            views = (result.existing,)
        else:
            candidate = _candidate(result, ordinal)
            view = candidate.total if scope == "total" else candidate.new
            views = (view,) if view else ()
    else:
        views = result.native
    facility = next(
        (
            row
            for view in views
            for row in view.facilities
            if row.facility.facility_id == facility_id
        ),
        None,
    )
    if facility is None:
        raise LookupError(
            "Facility result is unavailable in the selected portfolio view"
        )
    return facility


_PRIVATE_TEXT = re.compile(
    r"(?i)\b(?:bearer\s+\S+|(?:pass(?:word|phrase)|secret|credential|token|api[-_ ]?key|database[-_ ]?url)\s*[:=]"
    r"|(?:sk-(?:proj-)?|gh[pousr]_|github_pat_)[\w-]{16,}|AKIA[A-Z0-9]{16}|BEGIN [A-Z ]*PRIVATE KEY)"
    r"|(?<![\w/])(?:\.\.?[\\/]|(?:data|reports|exports|backups)[\\/])\S+"
    r"|(?<![\w/])(?:[\w.-]+[\\/])+[\w .-]+\.(?:pdf|xlsx?|csv|json|ya?ml|txt|sql|zip)\b"
)
_PRIVATE_KEYS = frozenset(
    {
        "authorization",
        "credential",
        "credentials",
        "client_secret",
        "database_url",
        "connection_string",
        "dsn",
        "refresh_token",
        "cookie",
        "set_cookie",
    }
)


def _public_evidence(value):
    if isinstance(value, dict):
        return {
            _public_evidence(key): _public_evidence(item)
            for key, item in value.items()
            if key.lower().replace("-", "_") not in _PRIVATE_KEYS
        }
    if isinstance(value, (tuple, list)):
        return [_public_evidence(item) for item in value]
    if isinstance(value, str) and _PRIVATE_TEXT.search(value):
        return "[redacted private evidence]"
    return value


def get_portfolio_evidence(
    session: Session, config_id: UUID, version_id: UUID, *, run_id: UUID | None = None
):
    """Public-safe lineage projection. Typed repository round trips remain exact and private."""
    version = get_portfolio_version(session, config_id, version_id)
    load_portfolio_inputs(version)
    result = {
        "config_id": str(config_id),
        "version_id": str(version.id),
        "version": version.version,
        "supersedes_id": str(version.supersedes_id) if version.supersedes_id else None,
        "config_sha256": version.config_sha256,
        "valuation_date": version.valuation_date.isoformat(),
        "reporting_basis": {"currency": version.currency, "scale": version.amount_unit},
        "change_reason": version.change_reason,
        "sources": version.source_snapshot_json,
        "portfolio_inputs": version.portfolio_json,
    }
    if run_id is not None:
        run, _, _ = _verified_run(session, config_id, run_id)
        if run.config_version_id != version_id:
            raise LookupError("Run belongs to another version of this portfolio")
        result["run"] = {
            "id": str(run.id),
            "kind": run.kind,
            "engine_version": run.engine_version,
            "status": run.status,
            "input_sha256": run.input_sha256,
            "result_sha256": run.result_sha256,
            "execution": run.execution_json,
        }
    return public_advisory(_public_evidence(result))
