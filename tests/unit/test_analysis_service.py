"""Stage 3H-3 database/service contracts, using isolated synthetic records."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text

from backend.app.analysis.peers import compare_peers
from backend.app.analysis.preparation import digest, prepare
from backend.app.analysis.ratios import compute_ratios
from backend.app.analysis.trends import analyze_trends
from backend.app.analysis.validation import validate
from backend.app.analysis.warnings import detect_warnings
from backend.app.analysis.working_capital import analyze_working_capital
from backend.app.db.base import Base
from backend.app.db.models import (
    AnalysisRun,
    MetricResultRow,
    Observation,
    PeerComparisonRow,
    TrendResultRow,
    ValidationResultRow,
    WarningSignalRow,
)
from backend.app.db.repository import record_correction
from backend.app.db.session import make_session_factory
from backend.app.schemas.warnings import load_thresholds
from backend.app.services import analysis
from backend.app.services.analysis import (
    AnalysisConflictError,
    AnalysisFailedError,
    get_snapshot_fields,
    run_analysis,
)
from backend.app.services.analysis_inputs import load_inputs
from scripts.import_local_corpus import import_export_file


def seed(db, root: Path):
    raw = root / "synthetic.pdf"
    raw.write_bytes(b"%PDF-1.7 synthetic service fixture")
    sha = digest(raw)
    values = [
        ("total_assets", "100"),
        ("total_current_assets", "60"),
        ("total_non_current_assets", "40"),
        ("total_liabilities", "40"),
        ("total_current_liabilities", "30"),
        ("total_non_current_liabilities", "10"),
        ("total_equity", "60"),
        ("cash_cash_equivalents", "10"),
    ]
    rows = [
        {
            "id": code,
            "code": code,
            "company": "Synthetic Service Corp",
            "scope": "consolidated",
            "statement": "balance_sheet",
            "currency": "INR",
            "standard": "IND AS",
            "unit": "crores",
            "year": "2025",
            "end": "2025-03-31",
            "start": None,
            "label": code,
            "raw": value,
            "value": value,
            "origin": "extracted",
            "status": "unreviewed",
            "issues": [],
            "method": "native",
            "normalized": str(Decimal(value) * Decimal(10**7)),
            "source": {"format": "pdf", "document_name": raw.name, "page": 1},
            "sha256": sha,
            "filename": raw.name,
            "page": 1,
        }
        for code, value in values
    ]
    payload = {"path": str(raw), "sha256": sha, "observations": rows}
    export = root / "statements.json"
    export.write_text(json.dumps(payload), encoding="utf8")
    primary = {sha: {"end": "2025-03-31", "page": 1}}
    import_export_file(db, export, primary_periods=primary)
    db.commit()
    direct, _ = prepare([(payload, export, digest(export), set())], primary, ())
    return direct


@pytest.fixture
def local_db(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'analysis.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    try:
        with factory() as db:
            direct = seed(db, tmp_path)
            yield db, direct
    finally:
        engine.dispose()


def _rows(db, cls, run):
    return db.scalars(select(cls).where(cls.run_id == run.id)).all()


def _canonical(rows):
    return sorted(json.dumps(row, sort_keys=True) for row in rows)


def test_all_seven_stages_adapter_and_persistence(local_db):
    db, direct = local_db
    fields, _, _ = load_inputs(db)
    assert fields == direct
    run = run_analysis(db, actor_id=None, peer_period_end=date(2025, 3, 31))
    assert run.status == "completed"
    assert get_snapshot_fields(run) == direct
    assert set(run.summary_json["stage_counts"]) == {f"3{x}" for x in "ABCDEFG"}
    validations = validate(direct)
    ratios = compute_ratios(direct, validations)
    working = analyze_working_capital(direct, validations)
    trends = analyze_trends(direct, ratios, working)
    warnings = detect_warnings(
        validations=validations,
        ratios=ratios,
        wc_results=working,
        trends=trends,
        thresholds=load_thresholds(),
    )
    peers = compare_peers(
        companies=("Synthetic Service Corp",),
        period_end=date(2025, 3, 31),
        ratios=ratios,
        wc_results=working,
        trends=trends,
    )
    expected = [
        (ValidationResultRow, validations),
        (MetricResultRow, [*ratios, *working]),
        (
            TrendResultRow,
            [
                *trends.series,
                *trends.yoy_changes,
                *trends.cagrs,
                *trends.profit_vs_cash,
                *trends.consistency_issues,
            ],
        ),
        (WarningSignalRow, warnings.warnings),
        (PeerComparisonRow, peers.comparisons),
    ]
    for cls, outputs in expected:
        actual = _rows(db, cls, run)
        assert _canonical(r.payload_json for r in actual) == _canonical(
            r.model_dump(mode="json") for r in outputs
        )
    assert all(
        isinstance(r.value, Decimal)
        for r in _rows(db, MetricResultRow, run)
        if r.value is not None
    )


def test_idempotency_corrections_and_snapshot_reproducibility(local_db):
    db, direct = local_db
    run = run_analysis(db, actor_id=None, idempotency_key="original")
    assert run_analysis(db, actor_id=None, idempotency_key="original").id == run.id
    with pytest.raises(AnalysisConflictError):
        run_analysis(db, actor_id=None, idempotency_key="original", scope="standalone")
    old = db.scalar(select(Observation).where(Observation.code == "total_assets"))
    correction = record_correction(
        db,
        original=old,
        reported_value=Decimal(101),
        normalized_value=Decimal(1010000000),
        correction_reason="Reviewed source",
        source_row_id="test-correction",
    )
    db.commit()
    updated = run_analysis(db, actor_id=None, idempotency_key="new")
    original_key = next(k for k in direct if k.code == "total_assets")
    new_field = get_snapshot_fields(updated)[original_key]
    assert new_field.value == Decimal(1010000000) and new_field.status == "provisional"
    evidence = next(
        e for e in new_field.evidence if e.observation_id == new_field.selected_id
    )
    assert evidence.origin == "manually_corrected" and evidence.raw_text == "100"
    assert evidence.correction.observation_uuid == str(correction.id)
    assert get_snapshot_fields(run)[original_key].value == Decimal(1000000000)
    assert run_analysis(db, actor_id=None, idempotency_key="original").id == run.id
    assert db.get(Observation, old.id).reported_value == Decimal(100)


def test_retry_failed_run_and_rollback(local_db, monkeypatch):
    db, _ = local_db
    original_persist = analysis._persist

    def fail_after_persistence(*args):
        original_persist(*args)
        args[0].flush()
        raise RuntimeError("test failure after inserting rows")

    monkeypatch.setattr(analysis, "_persist", fail_after_persistence)
    with pytest.raises(AnalysisFailedError) as failure:
        run_analysis(db, actor_id=None, idempotency_key="retry")
    failed = db.get(AnalysisRun, failure.value.run_id)
    assert failed.status == "failed"
    for cls in (
        ValidationResultRow,
        MetricResultRow,
        TrendResultRow,
        WarningSignalRow,
        PeerComparisonRow,
    ):
        assert not _rows(db, cls, failed)
    monkeypatch.setattr(analysis, "_persist", original_persist)
    retried = run_analysis(db, actor_id=None, idempotency_key="retry")
    assert retried.status == "completed" and retried.id != failed.id
    assert run_analysis(db, actor_id=None, idempotency_key="retry").id == retried.id


@pytest.mark.postgres
def test_concurrent_duplicate_analysis_on_postgres(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    # Isolate this test from both the development database and other PG tests.
    schema = f"analysis_test_{uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(engine)
        factory = make_session_factory(engine)
        with factory() as db:
            seed(db, tmp_path)

        def request(_):
            with factory() as db:
                return run_analysis(db, actor_id=None, idempotency_key="concurrent").id

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(request, range(2)))
        assert ids[0] == ids[1]
        with factory() as db:
            assert len(db.scalars(select(AnalysisRun)).all()) == 1
    finally:
        engine.dispose()
        with admin.begin() as c:
            c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
