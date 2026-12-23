"""Phase 3H-1 database foundation tests (Alembic, exact Decimal, append-only, importer)."""

import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError

from alembic import command
from backend.app.db.models import (
    AnalysisRun,
    AuditEvent,
    Company,
    Document,
    ExtractionSnapshot,
    MetricResultRow,
    Observation,
    ProcessingJob,
    Statement,
    ValidationResultRow,
)
from backend.app.db.repository import (
    get_or_create_company,
    get_or_create_statement,
    record_correction,
    register_document,
)
from backend.app.db.session import make_engine, make_session_factory
from scripts.import_local_corpus import import_directory

EXPECTED_TABLES = {
    "users",
    "companies",
    "documents",
    "processing_jobs",
    "statements",
    "observations",
    "manual_flags",
    "presentation_contexts",
    "analysis_runs",
    "validation_results",
    "metric_results",
    "trend_results",
    "warning_signals",
    "peer_comparisons",
    "audit_events",
    "extraction_snapshots",
}


def _alembic_cfg(url: str, stdout=None) -> Config:
    cfg = Config("alembic.ini", stdout=stdout)
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _migrated_engine(tmp_path: Path):
    db_file = tmp_path / "test_bankrisk.sqlite"
    url = f"sqlite:///{db_file.as_posix()}"
    engine = create_engine(url)
    with engine.begin() as conn:
        cfg = _alembic_cfg(url)
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    return engine, url


def test_alembic_upgrade_downgrade_roundtrip(tmp_path: Path):
    db_file = tmp_path / "roundtrip.sqlite"
    url = f"sqlite:///{db_file.as_posix()}"
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            cfg = _alembic_cfg(url)
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            tables = set(inspect(conn).get_table_names())
            assert EXPECTED_TABLES.issubset(tables)
            command.downgrade(cfg, "base")
            assert not (EXPECTED_TABLES & set(inspect(conn).get_table_names()))
            command.upgrade(cfg, "head")
            assert EXPECTED_TABLES.issubset(set(inspect(conn).get_table_names()))
    finally:
        engine.dispose()


def test_alembic_offline_postgresql_ddl_contains_numeric_jsonb_and_triggers(capsys):
    cfg = _alembic_cfg("postgresql+psycopg://user:pass@localhost:5432/bankrisk")
    command.upgrade(cfg, "head", sql=True)
    sql = capsys.readouterr().out
    assert "NUMERIC" in sql
    assert "JSONB" in sql
    assert "UUID" in sql
    assert "trg_observations_append_only" in sql
    assert "trg_audit_events_append_only" in sql
    assert "bankrisk_forbid_mutation" in sql


def test_exact_decimal_roundtrip_and_missing_null_handling(tmp_path: Path):
    engine, _ = _migrated_engine(tmp_path)
    SessionLocal = make_session_factory(engine)
    try:
        with SessionLocal() as s:
            co, _ = get_or_create_company(s, "Synthetic Corp", reporting_currency="INR")
            doc, _ = register_document(
                s,
                company_id=co.id,
                sha256="a" * 64,
                filename="fy25.pdf",
                fmt="pdf",
                storage_path="data/raw/Synthetic/FY2025.pdf",
            )
            stmt, _ = get_or_create_statement(
                s,
                company_id=co.id,
                document_id=doc.id,
                statement_type="income_statement",
                scope="consolidated",
                period_start=date(2024, 4, 1),
                period_end=date(2025, 3, 31),
                fiscal_year="FY2025",
                currency="INR",
                reporting_unit="crores",
                accounting_standard="IND AS",
            )
            precise = Decimal("0.1641204981899999999999999999")
            obs_big = Observation(
                statement_id=stmt.id,
                source_row_id="r1",
                code="revenue_operations",
                original_label="Revenue from operations",
                raw_text="1,62,990",
                reported_value=Decimal(162990),
                normalized_value=Decimal(1629900000000),
                unit="crores",
                origin="extracted",
                source_json={"format": "pdf", "page": 1},
            )
            obs_neg = Observation(
                statement_id=stmt.id,
                source_row_id="r2",
                code="deferred_tax",
                reported_value=Decimal(-1272),
                normalized_value=Decimal(-12720000000),
                unit="crores",
                origin="extracted",
            )
            obs_zero = Observation(
                statement_id=stmt.id,
                source_row_id="r3",
                code="exceptional_items",
                reported_value=Decimal(0),
                normalized_value=Decimal(0),
                unit="crores",
                origin="extracted",
            )
            obs_missing = Observation(
                statement_id=stmt.id,
                source_row_id="r4",
                code="tax_expense",
                reported_value=None,
                normalized_value=None,
                unit="crores",
                origin="extracted",
                missing_reason="unreported_subtotal",
                verification_status="review_required",
            )
            run = AnalysisRun(run_type="3C", status="completed", input_hashes_json={})
            s.add_all([obs_big, obs_neg, obs_zero, obs_missing, run])
            s.flush()
            s.add(
                MetricResultRow(
                    run_id=run.id,
                    stage="3C",
                    metric_id="m" * 64,
                    metric_code="net_profit_margin",
                    category_or_group="profitability",
                    company_id=co.id,
                    scope="consolidated",
                    standard="IND AS",
                    currency="INR",
                    period_start=date(2024, 4, 1),
                    period_end=date(2025, 3, 31),
                    value=precise,
                    unit="percent",
                    is_proxy=False,
                    status="COMPUTED",
                    data_quality="validated",
                    payload_json={},
                )
            )
            s.commit()

        with SessionLocal() as s:
            r1 = s.scalar(select(Observation).where(Observation.source_row_id == "r1"))
            r2 = s.scalar(select(Observation).where(Observation.source_row_id == "r2"))
            r3 = s.scalar(select(Observation).where(Observation.source_row_id == "r3"))
            r4 = s.scalar(select(Observation).where(Observation.source_row_id == "r4"))
            m = s.scalar(select(MetricResultRow))
            assert r1.normalized_value == Decimal(1629900000000)
            assert r2.normalized_value == Decimal(-12720000000)
            assert r3.reported_value == Decimal(0)
            assert (
                r4.reported_value is None and r4.missing_reason == "unreported_subtotal"
            )
            assert m.value == precise
            assert isinstance(m.value, Decimal)

        # Check non-finite Decimal rejected
        with SessionLocal() as s:
            stmt = s.scalar(select(Statement))
            s.add(
                Observation(
                    statement_id=stmt.id,
                    source_row_id="bad_nan",
                    code="revenue_operations",
                    reported_value=Decimal("NaN"),
                    unit="units",
                    origin="extracted",
                )
            )
            with pytest.raises(Exception, match="Non-finite"):
                s.flush()
    finally:
        engine.dispose()


def test_append_only_observations_audit_and_corrections(tmp_path: Path):
    engine, _ = _migrated_engine(tmp_path)
    SessionLocal = make_session_factory(engine)
    try:
        with SessionLocal() as s:
            co, _ = get_or_create_company(s, "Immutable Corp")
            doc, _ = register_document(
                s,
                company_id=co.id,
                sha256="b" * 64,
                filename="doc.pdf",
                fmt="pdf",
                storage_path="data/raw/doc.pdf",
            )
            stmt, _ = get_or_create_statement(
                s,
                company_id=co.id,
                document_id=doc.id,
                statement_type="balance_sheet",
                scope="consolidated",
                period_start=None,
                period_end=date(2025, 3, 31),
                fiscal_year="FY2025",
                currency="INR",
                reporting_unit="crores",
            )
            orig = Observation(
                statement_id=stmt.id,
                source_row_id="orig_1",
                code="total_assets",
                original_label="Total assets",
                raw_text="100",
                reported_value=Decimal(100),
                normalized_value=Decimal(1000000000),
                unit="crores",
                origin="extracted",
                source_json={"format": "pdf", "page": 2},
            )
            s.add(orig)
            s.commit()

            corrected = record_correction(
                s,
                original=orig,
                reported_value=Decimal(101),
                normalized_value=Decimal(1010000000),
                correction_reason="Verified against original PDF page 2",
                source_row_id="corr_1",
            )
            s.commit()
            assert corrected.supersedes_id == orig.id
            assert corrected.origin == "manually_corrected"
            assert (
                record_correction(
                    s,
                    original=orig,
                    reported_value=Decimal(101),
                    normalized_value=Decimal(1010000000),
                    correction_reason="Verified against original PDF page 2",
                    source_row_id="corr_1",
                ).id
                == corrected.id
            )
            with pytest.raises(ValueError, match="already superseded"):
                record_correction(
                    s,
                    original=orig,
                    reported_value=Decimal(102),
                    normalized_value=Decimal(1020000000),
                    correction_reason="Conflicting correction",
                    source_row_id="corr_2",
                )
            with pytest.raises(ValueError, match="normalization"):
                record_correction(
                    s,
                    original=corrected,
                    reported_value=Decimal(102),
                    normalized_value=Decimal(102),
                    correction_reason="Bad units",
                    source_row_id="corr_3",
                )

        # Verify original preserved & audit event written
        with SessionLocal() as s:
            obs_all = s.scalars(select(Observation)).all()
            assert len(obs_all) == 2
            orig_db = s.scalar(
                select(Observation).where(Observation.source_row_id == "orig_1")
            )
            assert orig_db.reported_value == Decimal(100)
            audit = s.scalar(
                select(AuditEvent).where(AuditEvent.action == "observation_corrected")
            )
            assert audit is not None and audit.before_json["reported_value"] == "100"

            # Attempt in-place UPDATE on Observation -> blocked!
            orig_db.reported_value = Decimal(999)
            with pytest.raises(ValueError, match="append-only"):
                s.flush()
            s.rollback()

        with SessionLocal() as s:
            orig_db = s.scalar(
                select(Observation).where(Observation.source_row_id == "orig_1")
            )
            s.delete(orig_db)
            with pytest.raises(ValueError, match="append-only"):
                s.flush()
            s.rollback()

        with SessionLocal() as s:
            audit_db = s.scalar(select(AuditEvent))
            audit_db.action = "tampered"
            with pytest.raises(ValueError, match="append-only"):
                s.flush()
            s.rollback()
    finally:
        engine.dispose()


def test_sha256_dedup_and_persistent_job_and_validation_row(tmp_path: Path):
    engine, _ = _migrated_engine(tmp_path)
    SessionLocal = make_session_factory(engine)
    try:
        with SessionLocal() as s:
            co, created1 = get_or_create_company(s, "Dedup Corp")
            co2, created2 = get_or_create_company(s, "Dedup Corp")
            assert created1 is True and created2 is False and co.id == co2.id

            d1, dc1 = register_document(
                s,
                company_id=co.id,
                sha256="c" * 64,
                filename="a.pdf",
                fmt="pdf",
                storage_path="data/raw/a.pdf",
            )
            d2, dc2 = register_document(
                s,
                company_id=co.id,
                sha256="c" * 64,
                filename="a_copy.pdf",
                fmt="pdf",
                storage_path="data/raw/a_copy.pdf",
            )
            assert dc1 is True and dc2 is False and d1.id == d2.id

            job = ProcessingJob(
                document_id=d1.id, job_type="extract", status="pending", progress=0
            )
            run = AnalysisRun(run_type="3B", status="completed", input_hashes_json={})
            s.add_all([job, run])
            s.flush()
            s.add(
                ValidationResultRow(
                    run_id=run.id,
                    validation_id="v" * 64,
                    rule_id="BS-001",
                    basis_json={},
                    period_end=date(2025, 3, 31),
                    status="PASS",
                    source_data_status="reference_matched",
                    actual=Decimal(100),
                    expected=Decimal(100),
                    difference=Decimal(0),
                    tolerance=Decimal("1.5"),
                    rounding_outcome="exact",
                    payload_json={},
                )
            )
            s.commit()

        # Verify job survives fresh session (simulating restart)
        with SessionLocal() as s:
            assert s.scalar(select(ProcessingJob)).status == "pending"
            assert len(s.scalars(select(Document)).all()) == 1
            vr = s.scalar(select(ValidationResultRow))
            assert vr.difference == Decimal(0) and vr.tolerance == Decimal("1.5")

        # Duplicate SHA-256 rejected by DB constraint
        with SessionLocal() as s:
            s.add(
                Document(
                    company_id=co.id,
                    sha256="c" * 64,
                    filename="dup.pdf",
                    format="pdf",
                    storage_path="data/raw/dup.pdf",
                )
            )
            with pytest.raises(IntegrityError):
                s.flush()
            s.rollback()
    finally:
        engine.dispose()


def test_idempotent_corpus_importer(tmp_path: Path):
    engine, url = _migrated_engine(tmp_path)
    engine.dispose()

    exports_root = tmp_path / "processed" / "Synth" / "FY2025" / "deadbeef"
    exports_root.mkdir(parents=True)
    from backend.app.analysis.preparation import digest

    source = tmp_path / "FY2025.pdf"
    source.write_bytes(b"synthetic PDF test bytes")
    payload = {
        "path": str(source),
        "sha256": digest(source),
        "observations": [
            {
                "id": "obs_1",
                "code": "total_assets",
                "company": "Synth Ltd",
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "statement": "balance_sheet",
                "start": None,
                "end": "2025-03-31",
                "unit": "crores",
                "label": "Total assets",
                "raw": "1,000",
                "value": "1000",
                "normalized": "10000000000",
                "origin": "extracted",
                "status": "unreviewed",
                "source": {"format": "pdf", "document_name": "FY2025.pdf", "page": 10},
            },
            {
                "id": "obs_2",
                "code": "tax_expense",
                "company": "Synth Ltd",
                "scope": "consolidated",
                "standard": "IND AS",
                "currency": "INR",
                "statement": "income_statement",
                "start": "2024-04-01",
                "end": "2025-03-31",
                "unit": "crores",
                "label": "Total tax",
                "raw": "",
                "value": None,
                "normalized": None,
                "origin": "extracted",
                "status": "review_required",
                "issues": ["missing_subtotal"],
                "source": {"format": "pdf", "document_name": "FY2025.pdf", "page": 11},
            },
            {
                "id": "obs_unmapped",
                "code": "unknown_non_catalog",
                "company": "Synth Ltd",
                "end": "2025-03-31",
            },
        ],
    }
    (exports_root / "statements.json").write_text(json.dumps(payload), encoding="utf8")

    r1 = import_directory(tmp_path / "processed", url)
    assert r1["inputs_unchanged"] is True
    assert r1["counts"]["documents_created"] == 1
    assert r1["counts"]["observations_created"] == 2
    assert r1["counts"]["observations_skipped_unmapped"] == 1

    # Second run must be completely idempotent
    r2 = import_directory(tmp_path / "processed", url)
    assert r2["inputs_unchanged"] is True
    assert r2["counts"]["documents_skipped"] == 1
    assert r2["counts"].get("observations_created", 0) == 0

    eng = create_engine(url)
    try:
        with make_session_factory(eng)() as s:
            assert len(s.scalars(select(Company)).all()) == 1
            assert len(s.scalars(select(Document)).all()) == 1
            assert len(s.scalars(select(Observation)).all()) == 2
            snapshot = s.scalar(select(ExtractionSnapshot))
            assert snapshot.document_json == payload
            assert snapshot.export_sha256 == digest(exports_root / "statements.json")
            assert len(s.scalars(select(ExtractionSnapshot)).all()) == 1
            snapshot.export_path = "tampered"
            with pytest.raises(ValueError, match="append-only"):
                s.flush()
            s.rollback()
    finally:
        eng.dispose()


def test_reject_float_at_db_bind_and_enforce_sqlite_fk(tmp_path):
    url = f"sqlite:///{(tmp_path / 'constraints.sqlite').as_posix()}"
    engine = make_engine(url)
    try:
        cfg = _alembic_cfg(url)
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        from uuid import uuid4

        with make_session_factory(engine)() as session:
            session.add(
                Observation(
                    statement_id=uuid4(),
                    source_row_id="float",
                    code="total_assets",
                    reported_value=0.1,
                    origin="extracted",
                    unit="units",
                )
            )
            with pytest.raises(Exception, match="Financial amounts require"):
                session.flush()
            session.rollback()
            session.add(
                Observation(
                    statement_id=uuid4(),
                    source_row_id="fk",
                    code="total_assets",
                    reported_value=Decimal("0.1"),
                    origin="extracted",
                    unit="units",
                )
            )
            with pytest.raises(IntegrityError, match="FOREIGN KEY"):
                session.flush()
            session.rollback()
    finally:
        engine.dispose()


def test_import_backfills_existing_registered_document_and_rejects_rewrites(tmp_path):
    from backend.app.analysis.preparation import digest

    engine, url = _migrated_engine(tmp_path)
    source = tmp_path / "FY2025.pdf"
    source.write_bytes(b"synthetic source for backfill")
    root = tmp_path / "processed"
    root.mkdir()
    payload = {
        "path": str(source),
        "sha256": digest(source),
        "observations": [
            {
                "id": "original",
                "company": "Backfill Corp",
                "code": "total_assets",
                "statement": "balance_sheet",
                "scope": "consolidated",
                "currency": "INR",
                "unit": "crores",
                "standard": None,
                "start": None,
                "end": "2025-03-31",
                "label": "Total assets",
                "word_label": "Total as sets",
                "raw": "25",
                "value": "25",
                "normalized": "250000000",
                "origin": "extracted",
                "status": "unreviewed",
                "issues": [],
                "source": {"format": "pdf", "document_name": source.name, "page": 1},
            }
        ],
    }
    export = root / "statements.json"
    export.write_text(json.dumps(payload), encoding="utf8")
    (root / "flags.txt").write_text("original", encoding="utf8")
    review_root = tmp_path / "analysis"
    stage3a = review_root / "stage3a"
    stage3a.mkdir(parents=True)
    (stage3a / "primary_periods.json").write_text(
        json.dumps({digest(source): {"end": "2025-03-31", "page": 1}}), encoding="utf8"
    )

    try:
        with make_session_factory(engine)() as session:
            company, _ = get_or_create_company(session, "Backfill Corp")
            document, _ = register_document(
                session,
                company_id=company.id,
                sha256=digest(source),
                filename=source.name,
                fmt="pdf",
                storage_path=str(source),
            )
            document_id = document.id
            session.commit()
        result = import_directory(root, url, analysis_root=review_root)
        assert (
            result["counts"]["documents_skipped"]
            == result["counts"]["snapshots_created"]
            == 1
        )
        assert result["counts"]["observations_created"] == 1
        with make_session_factory(engine)() as session:
            snapshot = session.scalar(select(ExtractionSnapshot))
            assert snapshot.document_id == document_id
            assert snapshot.primary_period_json == {"end": "2025-03-31", "page": 1}
            assert snapshot.flag_ids_json == ["original"]
            assert snapshot.document_json == payload
        # A different value under the same row ID cannot overwrite history.
        payload["observations"][0].update(value="26", raw="26", normalized="260000000")
        export.write_text(json.dumps(payload), encoding="utf8")
        with pytest.raises(ValueError, match="immutable observation"):
            import_directory(root, url, analysis_root=review_root)
        with make_session_factory(engine)() as session:
            assert len(session.scalars(select(ExtractionSnapshot)).all()) == 1
            assert session.scalar(select(Observation)).reported_value == Decimal(25)
    finally:
        engine.dispose()


@pytest.mark.postgres
def test_live_postgresql_migrations_and_triggers():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")
    engine = create_engine(url)
    try:
        # 1. Clean migration round-trip: upgrade -> downgrade -> upgrade
        cfg = _alembic_cfg(url)
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            assert EXPECTED_TABLES.issubset(set(inspect(conn).get_table_names()))
            command.downgrade(cfg, "base")
            assert not (EXPECTED_TABLES & set(inspect(conn).get_table_names()))
            command.upgrade(cfg, "head")
            assert EXPECTED_TABLES.issubset(set(inspect(conn).get_table_names()))

        SessionLocal = make_session_factory(engine)
        ultra = Decimal("123456789012345678901234567890.000000000001")
        ratio_hp = Decimal("0.1641204981899999999999999999")

        # 2. Exact Decimal round-trip + SHA-256 dedup + correction + audit
        with SessionLocal() as s:
            co, c1 = get_or_create_company(s, "PG Test Corp", reporting_currency="INR")
            assert c1 is True
            d1, dc1 = register_document(
                s,
                company_id=co.id,
                sha256="1" * 64,
                filename="pg_test.pdf",
                fmt="pdf",
                storage_path="data/raw/pg_test.pdf",
            )
            d2, dc2 = register_document(
                s,
                company_id=co.id,
                sha256="1" * 64,
                filename="pg_test_dup.pdf",
                fmt="pdf",
                storage_path="data/raw/pg_test_dup.pdf",
            )
            assert dc1 is True and dc2 is False and d1.id == d2.id
            stmt, _ = get_or_create_statement(
                s,
                company_id=co.id,
                document_id=d1.id,
                statement_type="income_statement",
                scope="consolidated",
                period_start=date(2024, 4, 1),
                period_end=date(2025, 3, 31),
                fiscal_year="FY2025",
                currency="INR",
                reporting_unit="crores",
                accounting_standard="IND AS",
            )
            orig = Observation(
                statement_id=stmt.id,
                source_row_id="pg_r1",
                code="revenue_operations",
                original_label="Revenue",
                raw_text="123456789012345678901234567890.000000000001",
                reported_value=ultra,
                normalized_value=ultra,
                unit="units",
                origin="extracted",
                source_json={"format": "pdf", "page": 1},
            )
            s.add(orig)
            s.flush()
            corr = record_correction(
                s,
                original=orig,
                reported_value=ratio_hp,
                normalized_value=ratio_hp,
                correction_reason="PG trigger test correction",
                source_row_id="pg_r1_corr",
            )
            s.commit()
            orig_id, corr_id = orig.id, corr.id

        with SessionLocal() as s:
            o_db = s.get(Observation, orig_id)
            c_db = s.get(Observation, corr_id)
            assert o_db.reported_value == ultra
            assert c_db.reported_value == ratio_hp
            assert c_db.supersedes_id == orig_id
            assert c_db.origin == "manually_corrected"
            audit = s.scalar(
                select(AuditEvent).where(AuditEvent.action == "observation_corrected")
            )
            assert audit is not None and audit.after_json["supersedes_id"] == str(
                orig_id
            )

        # 3. Raw SQL UPDATE/DELETE blocked by PostgreSQL triggers (bypasses ORM events!)
        for sql_stmt in (
            text("UPDATE observations SET reported_value = 999 WHERE id = :oid"),
            text("DELETE FROM observations WHERE id = :oid"),
        ):
            with (
                pytest.raises(DBAPIError, match="append-only"),
                engine.begin() as conn,
            ):
                conn.execute(sql_stmt, {"oid": orig_id})

        for sql_stmt in (
            text("UPDATE audit_events SET action = 'tampered'"),
            text("DELETE FROM audit_events"),
        ):
            with (
                pytest.raises(DBAPIError, match="append-only"),
                engine.begin() as conn,
            ):
                conn.execute(sql_stmt)

        # 4. Transaction rollback leaves zero partial records
        with SessionLocal() as s:
            rb_co, _ = get_or_create_company(s, "Rollback Test Corp")
            register_document(
                s,
                company_id=rb_co.id,
                sha256="2" * 64,
                filename="rb.pdf",
                fmt="pdf",
                storage_path="data/raw/rb.pdf",
            )
            s.rollback()
        with SessionLocal() as s:
            assert (
                s.scalar(
                    select(Company).where(Company.legal_name == "Rollback Test Corp")
                )
                is None
            )
            assert s.scalar(select(Document).where(Document.sha256 == "2" * 64)) is None

        # 5. Clean schema reset after isolated PG test
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "base")
            command.upgrade(cfg, "head")
    finally:
        engine.dispose()
