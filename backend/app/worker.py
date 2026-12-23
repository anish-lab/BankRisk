"""Run the independent worker: python -m backend.app.worker."""

import logging
import signal
from threading import Event

from backend.app.core.config import Settings
from backend.app.db.session import make_engine, make_session_factory
from backend.app.services.jobs import Worker


def main():
    settings = Settings()
    logging.basicConfig(level=settings.log_level)
    engine = make_engine(settings.database_url)
    if engine.dialect.name != "postgresql":
        raise RuntimeError("The worker requires PostgreSQL")
    stop = Event()

    def shutdown(*_):
        stop.set()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    try:
        Worker(make_session_factory(engine)).run_forever(stop)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
