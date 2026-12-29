"""Local-only FastAPI adapter over the shared Garmin Hub services."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException

from .activity_store import ActivityStore, default_data_dir
from .private_files import PrivateFileError
from .services import HubServices


def create_app(data_dir: Path | None = None) -> FastAPI:
    """Build the API app for one local data directory.

    The process is intended to bind to loopback only. No CORS origins are
    enabled, and this module does not expose Garmin credentials or raw files.
    """
    services = HubServices(ActivityStore(data_dir or default_data_dir()))
    app = FastAPI(
        title="Garmin Training Data Hub",
        version="0.3.0-dev",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    @app.get("/api/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/status", tags=["dashboard"])
    def status() -> dict:
        try:
            return services.database_status()
        except PrivateFileError:
            raise HTTPException(
                status_code=503,
                detail="Lokalna baza jest niedostępna. Uruchom najpierw `garmin-hub db import`.",
            ) from None

    return app
