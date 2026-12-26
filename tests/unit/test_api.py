"""Phase 3H-2 FastAPI foundation tests (auth, Argon2, JWT cookie, RBAC, uploads, jobs)."""

import io
import json
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select

from alembic import command
from backend.app.core.config import Settings
from backend.app.core.logging import redact
from backend.app.db.models import AuditEvent
from backend.app.main import create_app
from backend.app.schemas.api import APIResponse, ExactDecimalStr

SECRET = "test-secret-key-for-bankrisk-api-unit-tests-only"


def _make_client(
    tmp_path: Path,
    *,
    max_upload_bytes: int = 1024 * 1024,
    login_attempts: int = 20,
    max_xlsx_uncompressed_bytes: int = 1024 * 1024,
):
    db_file = tmp_path / "api_test.sqlite"
    url = f"sqlite:///{db_file.as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", url)
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    settings = Settings(
        database_url=url,
        jwt_secret_key=SECRET,
        upload_root=tmp_path / "uploads",
        max_upload_bytes=max_upload_bytes,
        max_xlsx_uncompressed_bytes=max_xlsx_uncompressed_bytes,
        login_rate_limit_attempts=login_attempts,
        cookie_secure=False,
    )
    app = create_app(settings=settings, engine=engine)
    return TestClient(app), app, engine


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("bankrisk_csrf")
    return {"X-CSRF-Token": token} if token else {}


def _make_xlsx_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _register_and_login(
    client: TestClient, email: str, password: str = "StrongPass!2026"
):
    reg = client.post(
        "/api/v1/auth/register", json={"email": email, "password": password}
    )
    assert reg.status_code == 201, reg.text
    user = reg.json()
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200, login.text
    return user, login


def test_health_security_headers_and_openapi(tmp_path: Path):
    client, _, engine = _make_client(tmp_path)
    try:
        r = client.get("/api/v1/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"
        assert r.json()["database"] == "connected"
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        assert r.headers["Referrer-Policy"] == "no-referrer"
        assert r.headers["X-Request-ID"]

        spec = client.get("/api/v1/openapi.json").json()
        paths = set(spec["paths"].keys())
        schemes = spec["components"]["securitySchemes"]
        assert schemes["SessionCookie"]["name"] == "bankrisk_session"
        assert schemes["CSRFHeader"]["name"] == "X-CSRF-Token"
        job_post = spec["paths"]["/api/v1/jobs"]["post"]
        assert job_post["security"] == [{"SessionCookie": [], "CSRFHeader": []}]
        assert spec["paths"]["/api/v1/jobs"]["get"]["security"] == [
            {"SessionCookie": []}
        ]
        assert "security" not in spec["paths"]["/api/v1/auth/login"]["post"]
        assert spec["paths"]["/api/v1/auth/logout"]["post"]["security"][-1] == {}
        for code in ("400", "401", "403", "409", "422"):
            assert job_post["responses"][code]["content"]["application/json"][
                "schema"
            ] == {"$ref": "#/components/schemas/ErrorEnvelope"}
        schemas = spec["components"]["schemas"]
        assert schemas["JobCreate"]["properties"]["payload_json"]["anyOf"][0] == {
            "$ref": "#/components/schemas/JobOptions"
        }
        assert "workbook_context" in schemas["JobOptions"]["properties"]
        assert "idempotency_key" not in schemas["JobOptions"]["properties"]
        assert {
            item["type"]
            for item in schemas["RatioResult"]["properties"]["value"]["anyOf"]
        } == {"string", "null"}
        for expected in (
            "/api/v1/health",
            "/api/v1/auth/register",
            "/api/v1/auth/login",
            "/api/v1/auth/logout",
            "/api/v1/auth/me",
            "/api/v1/companies",
            "/api/v1/companies/{company_id}/documents",
            "/api/v1/documents",
            "/api/v1/jobs",
            "/api/v1/jobs/{job_id}/cancel",
        ):
            assert expected in paths
    finally:
        engine.dispose()


def test_auth_cookie_argon2_rbac_and_validation_sanitization(tmp_path: Path):
    client, _, engine = _make_client(tmp_path)
    try:
        # Unauthenticated access rejected
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.get("/api/v1/companies").status_code == 401

        # Password too short -> 422 sanitized (must not echo raw secret password)
        bad = client.post(
            "/api/v1/auth/register", json={"email": "s@ex.com", "password": "tiny"}
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "validation_error"
        assert "tiny" not in json.dumps(bad.json())

        # Cannot self-assign admin role via extra field
        esc = client.post(
            "/api/v1/auth/register",
            json={
                "email": "hack@example.com",
                "password": "StrongPass!2026",
                "role": "admin",
            },
        )
        assert esc.status_code == 422

        # First user bootstraps admin
        admin, login_r = _register_and_login(client, "admin@bankrisk.local")
        assert admin["role"] == "admin"
        set_cookie = login_r.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie and "samesite=lax" in set_cookie
        assert client.get("/api/v1/auth/me").json()["email"] == "admin@bankrisk.local"
        # Matching arbitrary header/cookie pairs are insufficient: the token
        # must be bound to the authenticated JWT session.
        token = client.cookies.get("bankrisk_session")
        assert (
            client.post(
                "/api/v1/companies",
                json={"legal_name": "Forged CSRF"},
                headers={
                    "Cookie": f"bankrisk_session={token}; bankrisk_csrf=forged",
                    "X-CSRF-Token": "forged",
                },
            ).status_code
            == 403
        )

        # Duplicate email -> 409
        dup = client.post(
            "/api/v1/auth/register",
            json={"email": "admin@bankrisk.local", "password": "StrongPass!2026"},
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "conflict"

        # Wrong password -> 401
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "admin@bankrisk.local", "password": "wrong-password"},
            ).status_code
            == 401
        )

        # A cross-site request cannot clear a valid session.
        assert client.post("/api/v1/auth/logout").status_code == 403
        assert (
            client.post("/api/v1/auth/logout", headers=_csrf(client)).status_code == 204
        )
        assert client.get("/api/v1/auth/me").status_code == 401

        # Second registered user ALWAYS gets least privilege: viewer
        viewer, _ = _register_and_login(client, "viewer@bankrisk.local")
        assert viewer["role"] == "viewer"
        assert client.get("/api/v1/companies").status_code == 200
        assert (
            client.post(
                "/api/v1/companies", json={"legal_name": "Blocked Corp"}
            ).status_code
            == 403
        )
        assert (
            client.post("/api/v1/jobs", json={"job_type": "extract"}).status_code == 403
        )
        assert client.get("/api/v1/auth/users").status_code == 403

        # Tampered and expired JWT rejected
        client.cookies.set("bankrisk_session", "invalid.jwt.token")
        assert client.get("/api/v1/auth/me").status_code == 401
        expired = jwt.encode(
            {
                "sub": viewer["id"],
                "role": "viewer",
                "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
                "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
                "typ": "access",
            },
            SECRET,
            algorithm="HS256",
        )
        client.cookies.set("bankrisk_session", expired)
        assert client.get("/api/v1/auth/me").status_code == 401
        client.cookies.clear()

        # Admin promotes viewer -> analyst, then deactivates
        client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bankrisk.local", "password": "StrongPass!2026"},
        )
        # Missing/invalid CSRF token must be rejected 403 on state-changing call
        assert (
            client.patch(
                f"/api/v1/auth/users/{viewer['id']}/role", json={"role": "analyst"}
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/auth/users/{viewer['id']}/role",
                json={"role": "analyst"},
                headers={"X-CSRF-Token": "wrong-token"},
            ).status_code
            == 403
        )
        # Last active admin cannot demote or deactivate self -> 409
        assert (
            client.patch(
                f"/api/v1/auth/users/{admin['id']}/role",
                json={"role": "viewer"},
                headers=_csrf(client),
            ).status_code
            == 409
        )
        prom = client.patch(
            f"/api/v1/auth/users/{viewer['id']}/role",
            json={"role": "analyst"},
            headers=_csrf(client),
        )
        assert prom.status_code == 200 and prom.json()["role"] == "analyst"

        # Analyst can create company but cannot list users (admin-only)
        client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@bankrisk.local", "password": "StrongPass!2026"},
        )
        assert (
            client.post(
                "/api/v1/companies",
                json={"legal_name": "Analyst Corp"},
                headers=_csrf(client),
            ).status_code
            == 201
        )
        assert client.get("/api/v1/auth/users").status_code == 403

        # Admin deactivates analyst -> /auth/me rejected 401
        client.post(
            "/api/v1/auth/login",
            json={"email": "admin@bankrisk.local", "password": "StrongPass!2026"},
        )
        deact = client.patch(
            f"/api/v1/auth/users/{viewer['id']}/role",
            json={"role": "analyst", "is_active": False},
            headers=_csrf(client),
        )
        assert deact.status_code == 200 and deact.json()["is_active"] is False
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "viewer@bankrisk.local", "password": "StrongPass!2026"},
            ).status_code
            == 401
        )
    finally:
        engine.dispose()


def test_companies_documents_security_dedup_and_jobs(tmp_path: Path):
    client, app, engine = _make_client(
        tmp_path, max_upload_bytes=2048, max_xlsx_uncompressed_bytes=4096
    )
    try:
        _register_and_login(client, "admin@bankrisk.local")
        hdr = _csrf(client)

        # Company CRUD + conflicts + pagination + 404
        c = client.post(
            "/api/v1/companies",
            json={
                "legal_name": "Example Systems Limited",
                "ticker": "EXMP",
                "isin": "INE000A01010",
                "reporting_currency": "INR",
            },
            headers=hdr,
        )
        assert c.status_code == 201
        cid = c.json()["id"]
        assert (
            client.post(
                "/api/v1/companies",
                json={"legal_name": "Example Systems Limited"},
                headers=hdr,
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/v1/companies",
                json={"legal_name": "Other Corp", "isin": "INE000A01010"},
                headers=hdr,
            ).status_code
            == 409
        )
        assert client.get(f"/api/v1/companies/{uuid4()}").status_code == 404
        listed = client.get("/api/v1/companies?q=Example").json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == cid
        patched = client.patch(
            f"/api/v1/companies/{cid}", json={"sector": "IT Services"}, headers=hdr
        )
        assert patched.status_code == 200 and patched.json()["sector"] == "IT Services"

        # Upload validation rejections (must leave zero orphaned files!)
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={
                    "file": ("malware.exe", b"MZ\x00\x00", "application/octet-stream")
                },
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("fake.pdf", b"not a real pdf", "application/pdf")},
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("badhdr.pdf", b"%PDF-bad", "application/pdf")},
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("empty.pdf", b"", "application/pdf")},
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("big.pdf", b"%PDF-" + b"x" * 3000, "application/pdf")},
                headers=hdr,
            ).status_code
            == 413
        )
        # Malicious/malformed XLSX archive checks
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={
                    "file": (
                        "bad.xlsx",
                        b"PK\x03\x04corrupt",
                        "application/octet-stream",
                    )
                },
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={
                    "file": (
                        "missing_ct.xlsx",
                        _make_xlsx_bytes({"xl/workbook.xml": b"<xml/>"}),
                        "application/octet-stream",
                    )
                },
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={
                    "file": (
                        "slip.xlsx",
                        _make_xlsx_bytes(
                            {"[Content_Types].xml": b"<x/>", "../evil.xml": b"bad"}
                        ),
                        "application/octet-stream",
                    )
                },
                headers=hdr,
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={
                    "file": (
                        "bomb.xlsx",
                        _make_xlsx_bytes(
                            {"[Content_Types].xml": b"<x/>", "xl/big.xml": b"A" * 5000}
                        ),
                        "application/octet-stream",
                    )
                },
                headers=hdr,
            ).status_code
            == 400
        )
        assert not (tmp_path / "uploads").exists() or not list(
            (tmp_path / "uploads").iterdir()
        )
        # Request-level cap must also stop a large multipart body before form parsing.
        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("huge.pdf", b"x" * 100000, "application/pdf")},
                headers=hdr,
            ).status_code
            == 413
        )

        def body_chunks():
            yield b'--test\r\nContent-Disposition: form-data; name="file"; filename="big.pdf"\r\n\r\n'
            yield b"x" * 100000
            yield b"\r\n--test--\r\n"

        assert (
            client.post(
                f"/api/v1/companies/{cid}/documents",
                content=body_chunks(),
                headers={**hdr, "Content-Type": "multipart/form-data; boundary=test"},
            ).status_code
            == 413
        )

        # Valid PDF with path-traversal filename sanitized + SHA-256 dedup
        pdf_bytes = b"%PDF-1.7\n%synthetic-report"
        u1 = client.post(
            f"/api/v1/companies/{cid}/documents",
            files={"file": ("../../evil/report.pdf", pdf_bytes, "application/pdf")},
            data={"fiscal_year_label": "FY2025"},
            headers=hdr,
        )
        assert u1.status_code == 201
        d1 = u1.json()
        assert d1["created"] is True and d1["duplicate_detected"] is False
        assert d1["document"]["filename"] == "report.pdf"
        doc_id = d1["document"]["id"]

        u2 = client.post(
            f"/api/v1/companies/{cid}/documents",
            files={"file": ("copy.pdf", pdf_bytes, "application/pdf")},
            headers=hdr,
        )
        assert u2.status_code == 201
        assert u2.json()["created"] is False
        assert u2.json()["duplicate_detected"] is True
        assert u2.json()["document"]["id"] == doc_id
        other = client.post(
            "/api/v1/companies", json={"legal_name": "Another Corp"}, headers=hdr
        ).json()["id"]
        assert (
            client.post(
                f"/api/v1/companies/{other}/documents",
                files={"file": ("copy.pdf", pdf_bytes, "application/pdf")},
                headers=hdr,
            ).status_code
            == 409
        )

        # Structurally recognized minimal XLSX archive
        xlsx = client.post(
            f"/api/v1/companies/{cid}/documents",
            files={
                "file": (
                    "fs.xlsx",
                    _make_xlsx_bytes(
                        {
                            "[Content_Types].xml": b"<Types/>",
                            "_rels/.rels": b"<Relationships/>",
                            "xl/workbook.xml": b"<workbook/>",
                        }
                    ),
                    "application/octet-stream",
                )
            },
            headers=hdr,
        )
        assert xlsx.status_code == 201 and xlsx.json()["document"]["format"] == "xlsx"

        # Persistent background processing jobs
        job_r = client.post(
            "/api/v1/jobs",
            json={"document_id": doc_id, "job_type": "extract"},
            headers=hdr,
        )
        assert job_r.status_code == 201
        jid = job_r.json()["id"]
        assert job_r.json()["status"] == "pending"
        assert client.get(f"/api/v1/jobs/{jid}").json()["document_id"] == doc_id
        assert client.get("/api/v1/jobs?status=pending").json()["total"] == 1
        cancelled = client.post(f"/api/v1/jobs/{jid}/cancel", headers=hdr)
        assert (
            cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
        )
        assert client.post(f"/api/v1/jobs/{jid}/cancel", headers=hdr).status_code == 409

        # Confirm audit events recorded
        with app.state.session_factory() as s:
            actions = {e.action for e in s.scalars(select(AuditEvent)).all()}
            assert {
                "user_registered",
                "company_created",
                "company_updated",
                "document_registered",
                "job_created",
                "job_cancelled",
            }.issubset(actions)
    finally:
        engine.dispose()


def test_exact_decimal_serialization_and_log_redaction():
    class Sample(APIResponse):
        amount: ExactDecimalStr

    precise = Decimal("12345678901234567890.0000000001")
    dumped = json.loads(Sample(amount=precise).model_dump_json())
    assert dumped["amount"] == "12345678901234567890.0000000001"
    assert isinstance(dumped["amount"], str)

    redacted = redact(
        {
            "password": "secret",
            "nested": {"authorization": "Bearer xyz", "reported_value": "12345"},
            "request_id": "abc",
        }
    )
    assert redacted["password"] == "[REDACTED]"
    assert redacted["nested"]["authorization"] == "[REDACTED]"
    assert redacted["nested"]["reported_value"] == "[REDACTED]"
    assert redacted["request_id"] == "abc"


def test_login_rate_limiting_and_production_settings_guards(tmp_path: Path):
    client, _, engine = _make_client(tmp_path, login_attempts=2)
    try:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@bankrisk.local", "password": "wrong"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@bankrisk.local", "password": "wrong"},
            ).status_code
            == 401
        )
        limited = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@bankrisk.local", "password": "wrong"},
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert int(limited.headers["Retry-After"]) > 0
        # Cycling email addresses cannot circumvent the IP limit.
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "different@bankrisk.local", "password": "wrong"},
            ).status_code
            == 429
        )
    finally:
        engine.dispose()

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            database_url="sqlite://", environment="production", cookie_secure=True, jwt_secret_key=None
        )
    with pytest.raises(ValueError, match="32 characters"):
        Settings(database_url="sqlite://", jwt_secret_key="short-secret")
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(database_url="sqlite://", environment="production", jwt_secret_key=SECRET, cookie_secure=False)
    with pytest.raises(ValueError, match="CORS"):
        Settings(
            database_url="sqlite://",
            environment="production",
            jwt_secret_key=SECRET,
            cookie_secure=True,
            cors_origins="*",
        )
    assert (
        Settings(
            database_url="sqlite://",
            environment="production",
            jwt_secret_key=SECRET,
            cookie_secure=True,
            allow_open_registration=None,
        ).allow_open_registration
        is False
    )


def test_database_credentials_required(monkeypatch, tmp_path):
    from backend.app.db.session import get_database_url

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="database_url"):
        get_database_url()
    with pytest.raises(ValueError, match="explicit PostgreSQL credentials"):
        Settings(database_url="postgresql+psycopg://user@localhost/db")
    with pytest.raises(ValueError, match="Invalid DATABASE_URL") as error:
        Settings(database_url="invalid-sensitive-marker")
    assert "invalid-sensitive-marker" not in str(error.value)
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite:///local.db")
    assert get_database_url() == "sqlite:///local.db"
    monkeypatch.setenv("DATABASE_URL", "sqlite:///override.db")
    assert get_database_url() == "sqlite:///override.db"


@pytest.mark.postgres
def test_api_live_postgresql_end_to_end(tmp_path: Path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set; start docker compose postgres to run")
    engine = create_engine(url, pool_pre_ping=True)
    try:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", url)
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "base")
            command.upgrade(cfg, "head")
        settings = Settings(
            database_url=url,
            jwt_secret_key=SECRET,
            upload_root=tmp_path / "pg_uploads",
        )
        app = create_app(settings=settings, engine=engine)
        client = TestClient(app)
        assert client.get("/api/v1/health").json()["database"] == "connected"

        # Race the first registrations against an empty database.
        def register(email):
            return TestClient(app).post(
                "/api/v1/auth/register",
                json={"email": email, "password": "StrongPass!2026"},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(register, ["pg_a@bankrisk.local", "pg_b@bankrisk.local"])
            )
        assert all(r.status_code == 201 for r in responses)
        users = [r.json() for r in responses]
        assert sorted(u["role"] for u in users) == ["admin", "viewer"]
        admin = next(u for u in users if u["role"] == "admin")
        viewer = next(u for u in users if u["role"] == "viewer")
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": admin["email"], "password": "StrongPass!2026"},
            ).status_code
            == 200
        )
        hdr = _csrf(client)
        # Simultaneous self-demotions must leave one active administrator.
        assert (
            client.patch(
                f"/api/v1/auth/users/{viewer['id']}/role",
                json={"role": "admin"},
                headers=hdr,
            ).status_code
            == 200
        )
        peer = TestClient(app)
        assert (
            peer.post(
                "/api/v1/auth/login",
                json={"email": viewer["email"], "password": "StrongPass!2026"},
            ).status_code
            == 200
        )

        def self_demote(pair):
            session, user = pair
            return session.patch(
                f"/api/v1/auth/users/{user['id']}/role",
                json={"role": "viewer"},
                headers=_csrf(session),
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            demotions = list(pool.map(self_demote, [(client, admin), (peer, viewer)]))
        assert sorted(r.status_code for r in demotions) == [200, 409]
        client = client if demotions[0].status_code == 409 else peer
        hdr = _csrf(client)
        c = client.post(
            "/api/v1/companies", json={"legal_name": "PG Live Corp"}, headers=hdr
        )
        assert c.status_code == 201
        cid = c.json()["id"]

        def upload(_):
            return client.post(
                f"/api/v1/companies/{cid}/documents",
                files={"file": ("live.pdf", b"%PDF-1.7\nlive", "application/pdf")},
                headers=hdr,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            uploads = list(pool.map(upload, range(2)))
        assert all(r.status_code == 201 for r in uploads)
        assert sorted(r.json()["created"] for r in uploads) == [False, True]
        assert (
            uploads[0].json()["document"]["id"] == uploads[1].json()["document"]["id"]
        )
        up = uploads[0]
        job = client.post(
            "/api/v1/jobs",
            json={"document_id": up.json()["document"]["id"], "job_type": "pipeline"},
            headers=hdr,
        )
        assert job.status_code == 201 and job.json()["status"] == "pending"
        job_id = job.json()["id"]

        def cancel(_):
            return client.post(f"/api/v1/jobs/{job_id}/cancel", headers=hdr)

        with ThreadPoolExecutor(max_workers=2) as pool:
            cancellations = list(pool.map(cancel, range(2)))
        assert sorted(r.status_code for r in cancellations) == [200, 409]

        # Restore clean migrated schema after live test
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "base")
            command.upgrade(cfg, "head")
    finally:
        engine.dispose()
