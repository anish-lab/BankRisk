"""FastAPI dependencies for settings, DB sessions, cookie JWT auth and RBAC."""

import hashlib
import hmac
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from uuid import UUID

import jwt
from fastapi import Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.core.errors import ForbiddenError, UnauthorizedError
from backend.app.core.security import decode_access_token
from backend.app.db.models import User

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_sqlite_write_lock = threading.RLock()


@contextmanager
def serialize_mutation(db: Session, key: str):
    """Lock a domain invariant across cooperating transactions."""
    if db.get_bind().dialect.name == "postgresql":
        lock_id = int.from_bytes(
            hashlib.sha256(key.encode()).digest()[:8], "big", signed=True
        )
        db.execute(select(func.pg_advisory_xact_lock(lock_id)))
        yield
    else:
        # SQLite provides single-writer transactions; this lock also serializes
        # check-before-write code within one application process.
        with _sqlite_write_lock:
            yield


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    session_factory = request.app.state.session_factory
    session: Session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _verify_csrf(request: Request, settings: Settings, expected: str | None) -> None:
    """Double-submit CSRF protection for cookie-authenticated state-changing calls."""
    if request.method in SAFE_METHODS:
        return
    csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
    csrf_header = request.headers.get("X-CSRF-Token")
    if (
        not isinstance(expected, str)
        or not expected
        or not csrf_cookie
        or not csrf_header
        or not (
            hmac.compare_digest(csrf_cookie.encode("utf-8"), expected.encode("utf-8"))
            and hmac.compare_digest(
                csrf_header.encode("utf-8"), expected.encode("utf-8")
            )
        )
    ):
        raise ForbiddenError("Missing or invalid CSRF token", code="csrf_failed")


def get_current_user(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> User:
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise UnauthorizedError("Authentication required")
    try:
        payload = decode_access_token(
            token,
            secret_key=settings.jwt_secret_key,
            algorithm=settings.jwt_algorithm,
        )
        user_id = UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid or expired authentication session") from exc
    _verify_csrf(request, settings, payload.get("csrf"))

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Account unavailable or deactivated")
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], User]:
    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise ForbiddenError(
                f"Role '{current_user.role}' is not permitted for this action"
            )
        return current_user

    return _checker
