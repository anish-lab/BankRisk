"""Database engine and session factories. No global engine created at import."""

import os

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def get_database_url(url: str | None = None) -> str:
    resolved = url or os.environ.get("DATABASE_URL")
    if not resolved:
        raise RuntimeError(
            "DATABASE_URL is not set. Configure .env or pass url explicitly."
        )
    return resolved


def make_engine(url: str | None = None) -> Engine:
    resolved = get_database_url(url)
    kwargs: dict = {"pool_pre_ping": True}
    if resolved.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(resolved, **kwargs)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
