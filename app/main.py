"""Entrypoint for SereneMind AI V1 (FastAPI + Uvicorn)."""

from __future__ import annotations

import uvicorn
from dotenv import load_dotenv

from .api import create_app
from .config import load_settings
from .logger import log_event
from .storage import create_storage


def build_runtime_app():
    load_dotenv()
    settings = load_settings()
    storage = create_storage(
        sqlite_path=settings.sqlite_path,
        database_url=settings.database_url,
        postgres_ssl=settings.postgres_ssl,
    )
    storage.migrate()
    return settings, create_app(settings, storage)


def main() -> None:
    settings, application = build_runtime_app()
    log_event(
        "info",
        "server_starting",
        port=settings.port,
        env=settings.app_env,
        storage="postgres" if settings.database_url else "sqlite",
    )
    uvicorn.run(application, host="0.0.0.0", port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
