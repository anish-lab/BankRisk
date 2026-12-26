"""Database engine and session factories. No global engine created at import."""

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings, validate_database_url


def get_database_url(url: str | None = None) -> str:
    if url is not None:
        return validate_database_url(url)
    return Settings().database_url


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
