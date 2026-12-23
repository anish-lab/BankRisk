"""FastAPI application factory for BankRisk Phase 3H-2."""

import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine

from backend.app.api.openapi import configure_openapi
from backend.app.api.v1 import api_v1_router
from backend.app.core.config import Settings
from backend.app.core.errors import register_exception_handlers
from backend.app.core.logging import configure_logging
from backend.app.core.middleware import RequestBodyLimit
from backend.app.core.rate_limit import SlidingWindowLimiter
from backend.app.db.session import make_engine, make_session_factory
from backend.app.schemas.api import ErrorEnvelope

logger = logging.getLogger("bankrisk.http")


def create_app(
    settings: Settings | None = None,
    engine: Engine | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    configure_logging(cfg.log_level)

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "BankRisk exposes versioned /api/v1 endpoints "
            "for authentication/RBAC, company management, validated report uploads, and "
            "persistent processing jobs and financial analysis backed by PostgreSQL 16."
        ),
        openapi_url=f"{cfg.api_v1_prefix}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        responses={code: {"model": ErrorEnvelope} for code in (400, 413, 422, 500)},
    )

    db_engine = engine or make_engine(cfg.database_url)
    app.state.settings = cfg
    app.state.engine = db_engine
    app.state.session_factory = make_session_factory(db_engine)
    app.state.login_limiter = SlidingWindowLimiter(
        cfg.login_rate_limit_attempts, cfg.login_rate_limit_window_seconds
    )

    app.add_middleware(RequestBodyLimit, max_upload_bytes=cfg.max_upload_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-ID", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid4())
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        logger.info(
            "http_request",
            extra={
                "structured": {
                    "request_id": req_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                }
            },
        )
        return response

    register_exception_handlers(app)
    app.include_router(api_v1_router, prefix=cfg.api_v1_prefix)
    configure_openapi(app, cfg)
    return app
