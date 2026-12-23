"""Synchronous atomic orchestration of the established Stage 3A–3G engines."""

import hashlib
import json
from collections import Counter
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from threading import Lock
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.app.analysis.peers import compare_peers
from backend.app.analysis.preparation import digest
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.trends import analyze_trends
from backend.app.analysis.validation import validate
from backend.app.analysis.warnings import detect_warnings
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.db.models import (
    AnalysisRun,
    AuditEvent,
    MetricResultRow,
    PeerComparisonRow,
    TrendResultRow,
    ValidationResultRow,
    WarningSignalRow,
)
from backend.app.schemas.analysis import PreparedField
from backend.app.schemas.warnings import load_thresholds
from backend.app.services.analysis_inputs import AnalysisInputError, load_inputs

__all__ = (
    "AnalysisConflictError",
    "AnalysisFailedError",
    "AnalysisInputError",
    "get_snapshot_fields",
    "run_analysis",
)


class AnalysisConflictError(ValueError):
    """An idempotency key was already bound to different parameters."""


class AnalysisFailedError(RuntimeError):
    """An analysis attempt failed without exposing inputs or database details."""

    def __init__(self, run_id=None):
        self.run_id = run_id
        super().__init__("Financial analysis could not complete")


_LOCAL_LOCK = Lock()
ROOT = Path(__file__).resolve().parents[3]


def _hash(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _artifact_hashes():
    files = [
        *sorted((ROOT / "backend/app/analysis").glob("*.py")),
        *sorted((ROOT / "backend/app/schemas").glob("*.py")),
        *sorted((ROOT / "backend/app/services").glob("*.py")),
        ROOT / "backend/app/extraction.py",
        ROOT / "config/financial_fields.yaml",
        ROOT / "config/warning_thresholds.yaml",
    ]
    return {str(p.relative_to(ROOT)).replace("\\", "/"): digest(p) for p in files}


def get_snapshot_fields(run: AnalysisRun):
    """Read the exact historical run inputs without resolving today's observations."""
    try:
        rows = run.input_hashes_json["snapshot"]["fields"]
    except (KeyError, TypeError) as exc:
        raise AnalysisInputError(
            "Analysis run has no reproducible input snapshot"
        ) from exc
    fields = [PreparedField.model_validate(row) for row in rows]
    return {field.key: field for field in fields}


def _actor_lock(db, actor_id):
    # PostgreSQL transaction lock serializes runs initiated by the same actor.
    # Other actors may freely run different analyses. In-process lock is only
    # used by isolated SQLite tests.
    if db.get_bind().dialect.name == "postgresql":
        key = int.from_bytes(
            hashlib.sha256(f"bankrisk-analysis:{actor_id}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        return nullcontext()
    return _LOCAL_LOCK


def _previous(db, actor_id, property_name, value):
    return db.scalars(
        select(AnalysisRun)
        .where(
            AnalysisRun.created_by == actor_id,
            AnalysisRun.run_type == "pipeline",
            AnalysisRun.input_hashes_json[property_name].as_string() == value,
        )
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
    ).all()


def _persist(db, run_id, outputs, company_ids, allow_unconfirmed_standard):
    validations, ratios, working, trends, warnings, peers = outputs

    def company_id(name):
        return UUID(company_ids[name])

    for r in validations:
        db.add(
            ValidationResultRow(
                run_id=run_id,
                validation_id=r.validation_id,
                rule_id=r.rule_id,
                basis_json=r.target.basis.model_dump(mode="json"),
                period_start=r.target.start,
                period_end=r.target.end,
                status=r.status,
                source_data_status=r.source_data_status,
                actual=r.actual,
                expected=r.expected,
                difference=r.difference,
                tolerance=r.tolerance,
                rounding_outcome=r.rounding_outcome,
                payload_json=r.model_dump(mode="json"),
            )
        )
    for stage, metrics in (("3C", ratios), ("3D", working)):
        for m in metrics:
            db.add(
                MetricResultRow(
                    run_id=run_id,
                    stage=stage,
                    metric_id=m.ratio_id if stage == "3C" else m.metric_id,
                    metric_code=m.metric_code,
                    category_or_group=m.category if stage == "3C" else m.group,
                    company_id=company_id(m.basis.company),
                    scope=m.basis.scope,
                    standard=m.basis.standard,
                    currency=m.basis.currency,
                    period_start=m.start,
                    period_end=m.end,
                    value=m.value,
                    numerator=m.numerator,
                    denominator=m.denominator,
                    pattern_label=getattr(m, "pattern_label", None),
                    unit=m.unit,
                    is_proxy=m.is_proxy,
                    status=m.status,
                    data_quality=m.data_quality,
                    payload_json=m.model_dump(mode="json"),
                )
            )
    for kind, values in (
        ("series", trends.series),
        ("yoy", trends.yoy_changes),
        ("cagr", trends.cagrs),
        ("profit_vs_cash", trends.profit_vs_cash),
        ("consistency", trends.consistency_issues),
    ):
        for t in values:
            b = t.basis
            start = getattr(t, "start_end", getattr(t, "prior_end", None))
            end = getattr(t, "end_end", getattr(t, "current_end", None))
            if kind == "series" and t.points:
                start, end = t.points[0].end, t.points[-1].end
            db.add(
                TrendResultRow(
                    run_id=run_id,
                    kind=kind,
                    company_id=company_id(b.company if b else t.company),
                    scope=b.scope if b else None,
                    standard=b.standard if b else None,
                    currency=b.currency if b else None,
                    metric_code=getattr(t, "metric_code", None),
                    start_end=start,
                    end_end=end,
                    status=getattr(t, "status", None),
                    data_quality=getattr(t, "data_quality", None),
                    payload_json=t.model_dump(mode="json"),
                )
            )
    for w in warnings.warnings:
        db.add(
            WarningSignalRow(
                run_id=run_id,
                warning_id=w.warning_id,
                dedup_key=w.dedup_key,
                company_id=company_id(w.basis.company),
                rule_id=w.rule_id,
                category=w.category,
                signal_kind=w.signal_kind,
                severity=w.severity,
                persistence=w.persistence,
                status=w.status,
                period_end=w.period_end,
                observed_value=w.observed_value,
                threshold_value=w.threshold_value,
                explanation=w.explanation,
                payload_json=w.model_dump(mode="json"),
            )
        )
    for p in peers.comparisons:
        db.add(
            PeerComparisonRow(
                run_id=run_id,
                comparison_id=p.comparison_id,
                target_company_id=company_id(p.target_company)
                if p.target_company
                else None,
                metric_code=p.metric_code,
                scope=p.scope,
                reference_standard=p.reference_standard,
                currency=p.currency,
                period_end=p.period_end,
                allow_unconfirmed_standard=allow_unconfirmed_standard,
                eligible_count=p.eligible_count,
                excluded_count=p.excluded_count,
                median_value=p.median_value,
                q1_value=p.q1_value,
                q3_value=p.q3_value,
                target_rank=p.target_rank,
                target_percentile=p.target_percentile,
                position=p.position,
                comparison_quality=p.comparison_quality,
                payload_json=p.model_dump(mode="json"),
            )
        )


def _calculate(fields, presentations, thresholds, parameters, company_ids):
    validations = validate(fields, presentations["3B"])
    ratios = compute_ratios(
        fields, validations, presentations["3C"], parameters["balance_mode"]
    )
    working = analyze_working_capital(
        fields, validations, presentations["3D"], parameters["balance_mode"]
    )
    trends = analyze_trends(fields, ratios, working)
    warnings = detect_warnings(
        validations=validations,
        ratios=ratios,
        wc_results=working,
        trends=trends,
        thresholds=thresholds,
    )
    target = next(
        (
            name
            for name, id_ in company_ids.items()
            if id_ == parameters["peer_target_id"]
        ),
        None,
    )
    # Preserve explicit peer definition. Prefer requested reporting scope and
    # currency when deriving an omitted reporting date.
    peer_scope = parameters["scope"] or "consolidated"
    ends = [
        key.end
        for key in fields
        if key.basis.scope == peer_scope
        and key.basis.currency == parameters["peer_currency"]
    ]
    peer_end = (
        date.fromisoformat(parameters["peer_period_end"])
        if parameters["peer_period_end"]
        else max(ends or [k.end for k in fields])
    )
    peers = compare_peers(
        companies=tuple(sorted(company_ids)),
        scope=peer_scope,
        currency=parameters["peer_currency"],
        reference_standard=parameters["peer_standard"],
        period_end=peer_end,
        ratios=ratios,
        wc_results=working,
        trends=trends,
        target_company=target,
        allow_unconfirmed_standard=parameters["allow_unconfirmed_standard"],
    )
    return validations, ratios, working, trends, warnings, peers


def _summary(fields, outputs):
    validations, ratios, working, trends, warnings, peers = outputs
    counts = {
        "3A": len(fields),
        "3B": len(validations),
        "3C": len(ratios),
        "3D": len(working),
        "3E": sum(
            map(
                len,
                (
                    trends.series,
                    trends.yoy_changes,
                    trends.cagrs,
                    trends.profit_vs_cash,
                    trends.consistency_issues,
                ),
            )
        ),
        "3F": len(warnings.warnings),
        "3G": len(peers.comparisons),
    }
    return {
        "stage_counts": counts,
        "statuses": {
            "3A": dict(Counter(f.status for f in fields.values())),
            "3B": dict(Counter(r.status for r in validations)),
            "3C": dict(Counter(r.status for r in ratios)),
            "3D": dict(Counter(r.status for r in working)),
            "3F": dict(Counter(r.status for r in warnings.warnings)),
        },
        "trend_formula_version": trends.formula_version,
        "warning_report": {
            "threshold_version": warnings.threshold_version,
            "disclaimer": warnings.disclaimer,
            "suppressed_duplicates": warnings.suppressed_duplicates,
        },
        "peer_report": {
            "formula_version": peers.formula_version,
            "statistical_methodology": peers.statistical_methodology,
            "company_summaries": [
                s.model_dump(mode="json") for s in peers.company_summaries
            ],
        },
    }


def run_analysis(
    db: Session,
    *,
    actor_id: UUID | None,
    company_ids: tuple[UUID, ...] | None = None,
    scope=None,
    balance_mode="average_balance",
    peer_period_end=None,
    peer_currency="INR",
    peer_standard="IND AS",
    peer_target_id=None,
    allow_unconfirmed_standard=False,
    idempotency_key=None,
    before_commit=None,
):
    """Execute one atomic synchronous analysis and commit its persistent run record."""
    if company_ids is not None and not company_ids:
        raise AnalysisInputError("Select at least one company")
    if balance_mode not in ("average_balance", "ending_balance") or scope not in (
        None,
        "consolidated",
        "standalone",
    ):
        raise AnalysisInputError("Unsupported analysis parameters")
    if idempotency_key is not None and not (1 <= len(idempotency_key) <= 128):
        raise AnalysisInputError("Invalid idempotency key")
    parameters = {
        "company_ids": sorted({str(id_) for id_ in company_ids})
        if company_ids is not None
        else None,
        "scope": scope,
        "balance_mode": balance_mode,
        "peer_period_end": str(peer_period_end) if peer_period_end else None,
        "peer_currency": peer_currency,
        "peer_standard": peer_standard,
        "peer_target_id": str(peer_target_id) if peer_target_id else None,
        "allow_unconfirmed_standard": allow_unconfirmed_standard,
    }
    request_fingerprint = _hash(parameters)
    try:
        with _actor_lock(db, actor_id):
            if idempotency_key:
                previous = _previous(db, actor_id, "idempotency_key", idempotency_key)
                if any(
                    r.input_hashes_json.get("request_fingerprint")
                    != request_fingerprint
                    for r in previous
                ):
                    raise AnalysisConflictError(
                        "Idempotency key already used for different analysis parameters"
                    )
                for r in previous:
                    if r.status == "completed":
                        if before_commit:
                            before_commit(db, r)
                        db.commit()
                        return r
            fields, presentations, metadata = load_inputs(db, company_ids, scope)
            company_lookup = metadata["company_ids"]
            if (
                peer_target_id is not None
                and str(peer_target_id) not in company_lookup.values()
            ):
                raise AnalysisInputError(
                    "Peer target must belong to the selected companies"
                )
            thresholds = load_thresholds()
            artifacts = _artifact_hashes()
            snapshot = {
                "fields": [
                    f.model_dump(mode="json")
                    for f in sorted(
                        fields.values(), key=lambda f: f.key.model_dump_json()
                    )
                ],
                "presentations": {
                    stage: [p.model_dump(mode="json") for p in contexts]
                    for stage, contexts in presentations.items()
                },
                "thresholds": thresholds.model_dump(mode="json"),
                "formula_hashes": artifacts,
                **metadata,
            }
            fingerprint = _hash({"request": request_fingerprint, "snapshot": snapshot})
            if not idempotency_key:
                for r in _previous(db, actor_id, "fingerprint", fingerprint):
                    if r.status == "completed":
                        if before_commit:
                            before_commit(db, r)
                        db.commit()
                        return r

            run = AnalysisRun(
                run_type="pipeline",
                status="running",
                created_by=actor_id,
                input_hashes_json={
                    "fingerprint": fingerprint,
                    "request_fingerprint": request_fingerprint,
                    "idempotency_key": idempotency_key,
                    "artifact_hashes": artifacts,
                    "snapshot": snapshot,
                },
                parameters_json=parameters,
                threshold_version=thresholds.version,
            )
            db.add(run)
            db.flush()
            run_id = run.id
            try:
                with db.begin_nested():
                    outputs = _calculate(
                        fields, presentations, thresholds, parameters, company_lookup
                    )
                    _persist(db, run_id, outputs, company_lookup, allow_unconfirmed_standard)
                    run.summary_json = _summary(fields, outputs)
                    run.status = "completed"
                    db.flush()
            except Exception as exc:
                run.status = "failed"
                run.summary_json = {"failure_code": "analysis_failed"}
                db.add(
                    AuditEvent(
                        actor_id=actor_id,
                        action="analysis_failed",
                        entity_type="analysis_run",
                        entity_id=str(run_id),
                        after_json={"status": "failed"},
                    )
                )
                db.commit()
                raise AnalysisFailedError(run_id) from exc
            db.add(
                AuditEvent(
                    actor_id=actor_id,
                    action="analysis_completed",
                    entity_type="analysis_run",
                    entity_id=str(run_id),
                    after_json={"status": "completed", "fingerprint": fingerprint},
                )
            )
            if before_commit:
                before_commit(db, run)
            db.commit()
            return run
    except (AnalysisInputError, AnalysisConflictError, AnalysisFailedError):
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise AnalysisFailedError() from exc
