"""Argon2id password hashing and HS256 JWT token utilities."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return _hasher.verify(plain_password, password_hash)


def create_access_token(
    *,
    user_id: UUID,
    role: str,
    secret_key: str,
    algorithm: str = "HS256",
    expire_minutes: int = 60,
    csrf_token: str | None = None,
) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expire_minutes)).timestamp()),
        "jti": str(uuid4()),
        "typ": "access",
    }
    if csrf_token is not None:
        payload["csrf"] = csrf_token
    return jwt.encode(payload, secret_key, algorithm=algorithm)


def decode_access_token(
    token: str, *, secret_key: str, algorithm: str = "HS256"
) -> dict:
    payload = jwt.decode(
        token,
        secret_key,
        algorithms=[algorithm],
        options={"require": ["sub", "exp", "iat", "typ"]},
    )
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("Unsupported token type")
    return payload
