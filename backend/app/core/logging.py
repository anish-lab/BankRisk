"""Structured JSON logging with redaction for credentials and sensitive financial fields."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

REDACTED_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "jwt",
        "cookie",
        "set-cookie",
        "authorization",
        "secret",
        "jwt_secret_key",
        "api_key",
        "gemini_api_key",
        "reported_value",
        "normalized_value",
        "raw_text",
    }
)


def redact(data: Any) -> Any:
    if isinstance(data, dict):
        return {
            k: "[REDACTED]" if str(k).lower() in REDACTED_KEYS else redact(v)
            for k, v in data.items()
        }
    if isinstance(data, (list, tuple)):
        return [redact(x) for x in data]
    return data


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured", None)
        if isinstance(extra, dict):
            payload.update(redact(extra))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger("bankrisk")
    root.setLevel(level.upper())
    if not any(isinstance(h.formatter, JSONFormatter) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JSONFormatter())
        root.addHandler(handler)
    root.propagate = False
