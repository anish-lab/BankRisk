"""Repository operations for immutable corporate credit & pricing persistence (Phase 4 D1)."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.analysis.credit import CREDIT_DISCLAIMER, CreditAssessment
from backend.app.analysis.credit_recommendation import (
    RECOMMENDATION_DISCLAIMER,
    CreditRecommendation,
)
from backend.app.analysis.credit_risk import ECL_DISCLAIMER
from backend.app.analysis.loan_pricing import PRICING_DISCLAIMER, LoanPricingResult
from backend.app.analysis.loan_structuring import (
    LOAN_DISCLAIMER,
    AffordabilityResult,
    LoanSchedule,
)

from .models import (
    AuditEvent,
    CreditAssessmentRun,
    CreditConfig,
    CreditConfigVersion,
)

CREDIT_ENGINE_VERSION = "phase4-abc-v1"
DEFAULT_DISCLOSURES = [
    CREDIT_DISCLAIMER,
    LOAN_DISCLAIMER,
    ECL_DISCLAIMER,
    PRICING_DISCLAIMER,
    RECOMMENDATION_DISCLAIMER,
]


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_json(payload: Any) -> Any:
    return json.loads(json.dumps(payload, default=str))


def create_credit_config(
    session: Session,
    *,
    company_id: UUID,
    name: str,
    scope: str,
    standard: str | None,
    currency: str,
    period_end: date,
    thresholds: Mapping[str, Any],
    existing_debt_schedule: Mapping[str, Any] | None = None,
    proposed_loan: Mapping[str, Any] | None = None,
    covenants: Mapping[str, Any] | None = None,
    risk_and_collateral: Mapping[str, Any] | None = None,
    economics: Mapping[str, Any] | None = None,
    scenarios: Sequence[Mapping[str, Any]] = (),
    analysis_run_id: UUID | None = None,
    forecast_run_id: UUID | None = None,
    change_reason: str = "Initial credit configuration",
    actor_id: UUID | None = None,
) -> tuple[CreditConfig, CreditConfigVersion]:
    """Create a corporate credit configuration header and immutable version 1 snapshot."""
    if not name or not name.strip():
        raise ValueError("Credit configuration name must be non-empty")
    if not change_reason or not change_reason.strip():
        raise ValueError("Change reason must be non-empty")

    snap = {
        "thresholds": _normalize_json(thresholds),
        "existing_debt_schedule": _normalize_json(existing_debt_schedule or {}),
        "proposed_loan": _normalize_json(proposed_loan) if proposed_loan else None,
        "covenants": _normalize_json(covenants or {}),
        "risk_and_collateral": _normalize_json(risk_and_collateral or {}),
        "economics": _normalize_json(economics or {}),
        "scenarios": _normalize_json(list(scenarios)),
    }
    sha = _canonical_sha256(snap)

    config = CreditConfig(
        company_id=company_id,
        name=name.strip(),
        scope=scope,
        standard=standard,
        currency=currency.upper(),
        period_end=period_end,
        current_version=1,
        created_by=actor_id,
    )
    session.add(config)
    session.flush()

    version = CreditConfigVersion(
        config_id=config.id,
        version=1,
        supersedes_id=None,
        config_sha256=sha,
        analysis_run_id=analysis_run_id,
        forecast_run_id=forecast_run_id,
        thresholds_json=snap["thresholds"],
        existing_debt_schedule_json=snap["existing_debt_schedule"],
        proposed_loan_json=snap["proposed_loan"],
        covenants_json=snap["covenants"],
        risk_and_collateral_json=snap["risk_and_collateral"],
        economics_json=snap["economics"],
        scenarios_json=snap["scenarios"],
        change_reason=change_reason.strip(),
        created_by=actor_id,
    )
    session.add(version)
    session.flush()
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="credit_config_created",
            entity_type="credit_config",
            entity_id=str(config.id),
            after_json={"version": 1, "config_sha256": sha, "name": config.name},
        )
    )
    session.flush()
    return config, version


def append_credit_config_version(
    session: Session,
    *,
    config_id: UUID,
    thresholds: Mapping[str, Any],
    existing_debt_schedule: Mapping[str, Any] | None = None,
    proposed_loan: Mapping[str, Any] | None = None,
    covenants: Mapping[str, Any] | None = None,
    risk_and_collateral: Mapping[str, Any] | None = None,
    economics: Mapping[str, Any] | None = None,
    scenarios: Sequence[Mapping[str, Any]] = (),
    analysis_run_id: UUID | None = None,
    forecast_run_id: UUID | None = None,
    change_reason: str,
    actor_id: UUID | None = None,
) -> CreditConfigVersion:
    """Append a new immutable version under row lock; never modifies prior versions."""
    if not change_reason or not change_reason.strip():
        raise ValueError("Change reason must be non-empty")
    config = session.scalar(
        select(CreditConfig).where(CreditConfig.id == config_id).with_for_update()
    )
    if config is None:
        raise LookupError(f"CreditConfig {config_id} not found")
    prev = session.scalar(
        select(CreditConfigVersion).where(
            CreditConfigVersion.config_id == config_id,
            CreditConfigVersion.version == config.current_version,
        )
    )
    snap = {
        "thresholds": _normalize_json(thresholds),
        "existing_debt_schedule": _normalize_json(existing_debt_schedule or {}),
        "proposed_loan": _normalize_json(proposed_loan) if proposed_loan else None,
        "covenants": _normalize_json(covenants or {}),
        "risk_and_collateral": _normalize_json(risk_and_collateral or {}),
        "economics": _normalize_json(economics or {}),
        "scenarios": _normalize_json(list(scenarios)),
    }
    sha = _canonical_sha256(snap)
    next_version = config.current_version + 1
    version = CreditConfigVersion(
        config_id=config_id,
        version=next_version,
        supersedes_id=prev.id if prev else None,
        config_sha256=sha,
        analysis_run_id=analysis_run_id,
        forecast_run_id=forecast_run_id,
        thresholds_json=snap["thresholds"],
        existing_debt_schedule_json=snap["existing_debt_schedule"],
        proposed_loan_json=snap["proposed_loan"],
        covenants_json=snap["covenants"],
        risk_and_collateral_json=snap["risk_and_collateral"],
        economics_json=snap["economics"],
        scenarios_json=snap["scenarios"],
        change_reason=change_reason.strip(),
        created_by=actor_id,
    )
    session.add(version)
    config.current_version = next_version
    session.flush()
    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="credit_config_versioned",
            entity_type="credit_config_version",
            entity_id=str(version.id),
            before_json={"version": prev.version, "config_sha256": prev.config_sha256}
            if prev
            else None,
            after_json={
                "version": next_version,
                "config_sha256": sha,
                "reason": change_reason.strip(),
            },
        )
    )
    session.flush()
    return version


def get_credit_config(
    session: Session, config_id: UUID
) -> tuple[CreditConfig, list[CreditConfigVersion]]:
    config = session.get(CreditConfig, config_id)
    if config is None:
        raise LookupError(f"CreditConfig {config_id} not found")
    versions = list(
        session.scalars(
            select(CreditConfigVersion)
            .where(CreditConfigVersion.config_id == config_id)
            .order_by(CreditConfigVersion.version.asc())
        )
    )
    return config, versions


def persist_credit_assessment_run(
    session: Session,
    *,
    company_id: UUID,
    config_version: CreditConfigVersion,
    credit_assessment: CreditAssessment,
    loan_schedule: LoanSchedule | None = None,
    affordability: AffordabilityResult | None = None,
    credit_risk: Mapping[str, Any] | None = None,
    pricing: LoanPricingResult | None = None,
    sensitivity: Mapping[str, Any] | None = None,
    recommendation: CreditRecommendation | None = None,
    disclosures: Sequence[str] | None = None,
    idempotency_key: str | None = None,
    engine_version: str = CREDIT_ENGINE_VERSION,
    actor_id: UUID | None = None,
) -> tuple[CreditAssessmentRun, bool]:
    """Atomically persist an immutable credit assessment run with concurrency-safe dedup."""
    credit_payload = credit_assessment.model_dump(mode="json")
    sched_payload = loan_schedule.model_dump(mode="json") if loan_schedule else None
    aff_payload = affordability.model_dump(mode="json") if affordability else None
    risk_payload = _normalize_json(credit_risk) if credit_risk is not None else None
    price_payload = pricing.model_dump(mode="json") if pricing else None
    sens_payload = _normalize_json(sensitivity) if sensitivity is not None else None
    rec_payload = recommendation.model_dump(mode="json") if recommendation else None
    disc_list = list(disclosures) if disclosures is not None else list(DEFAULT_DISCLOSURES)

    input_sha = _canonical_sha256(
        {
            "config_sha256": config_version.config_sha256,
            "engine_version": engine_version,
            "credit": credit_payload,
            "schedule": sched_payload,
            "affordability": aff_payload,
            "risk": risk_payload,
            "pricing": price_payload,
            "sensitivity": sens_payload,
            "recommendation": rec_payload,
        }
    )

    def _lookup_existing():
        if idempotency_key is not None:
            by_key = session.scalar(
                select(CreditAssessmentRun).where(
                    CreditAssessmentRun.created_by == actor_id,
                    CreditAssessmentRun.idempotency_key == idempotency_key,
                )
            )
            if by_key is not None:
                if (
                    by_key.input_sha256 != input_sha
                    or by_key.config_version_id != config_version.id
                ):
                    raise ValueError(
                        "Idempotency key was already used with different credit assessment inputs"
                    )
                return by_key
        return session.scalar(
            select(CreditAssessmentRun).where(
                CreditAssessmentRun.config_version_id == config_version.id,
                CreditAssessmentRun.input_sha256 == input_sha,
            )
        )

    existing = _lookup_existing()
    if existing is not None:
        return existing, False

    cap = credit_assessment.borrowing_capacity
    prof = pricing.proposed_profitability if pricing else None
    run = CreditAssessmentRun(
        config_version_id=config_version.id,
        company_id=company_id,
        input_sha256=input_sha,
        idempotency_key=idempotency_key,
        engine_version=engine_version,
        currency=credit_assessment.basis.currency.upper(),
        period_end=credit_assessment.period_end,
        aggregate_status=credit_assessment.aggregate_status,
        aggregate_score=credit_assessment.aggregate_score,
        illustrative_tier=credit_assessment.illustrative_tier,
        borrowing_capacity_status=cap.status if cap else None,
        max_affordable_borrowing=cap.max_affordable_borrowing if cap else None,
        total_expected_credit_loss=prof.total_expected_credit_loss if prof else None,
        raroc=prof.raroc if prof else None,
        break_even_rate=pricing.break_even_rate if pricing else None,
        target_raroc_rate=pricing.target_raroc_rate if pricing else None,
        recommendation_status=recommendation.status if recommendation else None,
        credit_assessment_json=credit_payload,
        loan_schedule_json=sched_payload,
        affordability_json=aff_payload,
        credit_risk_json=risk_payload,
        pricing_json=price_payload,
        sensitivity_json=sens_payload,
        recommendation_json=rec_payload,
        disclosures_json=disc_list,
        created_by=actor_id,
    )
    try:
        with session.begin_nested():
            session.add(run)
            session.flush()
    except IntegrityError:
        recovered = _lookup_existing()
        if recovered is not None:
            return recovered, False
        raise

    session.add(
        AuditEvent(
            actor_id=actor_id,
            action="credit_assessment_run_persisted",
            entity_type="credit_assessment_run",
            entity_id=str(run.id),
            after_json={
                "config_version_id": str(config_version.id),
                "input_sha256": input_sha,
                "engine_version": engine_version,
                "aggregate_status": run.aggregate_status,
                "recommendation_status": run.recommendation_status,
            },
        )
    )
    session.flush()
    return run, True


def get_credit_assessment_run(session: Session, run_id: UUID) -> CreditAssessmentRun:
    run = session.get(CreditAssessmentRun, run_id)
    if run is None:
        raise LookupError(f"CreditAssessmentRun {run_id} not found")
    return run


def list_credit_assessment_runs(
    session: Session,
    *,
    company_id: UUID | None = None,
    config_id: UUID | None = None,
    limit: int = 50,
) -> list[CreditAssessmentRun]:
    stmt = select(CreditAssessmentRun)
    if company_id is not None:
        stmt = stmt.where(CreditAssessmentRun.company_id == company_id)
    if config_id is not None:
        stmt = stmt.join(
            CreditConfigVersion,
            CreditAssessmentRun.config_version_id == CreditConfigVersion.id,
        ).where(CreditConfigVersion.config_id == config_id)
    return list(
        session.scalars(
            stmt.order_by(CreditAssessmentRun.created_at.desc()).limit(limit)
        )
    )
