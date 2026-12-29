"""Local-only FastAPI adapter over shared Garmin Hub services."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .activity_store import ActivityStore, default_data_dir
from .config import ConfigError, load_key
from .private_files import PrivateFileError
from .services import HubServices
from .sync_orchestration import SyncOrchestrator
from .training_analytics import today_local

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


class SyncRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=30)
    include_export: bool = False


class GoalRequest(BaseModel):
    goal_type: Literal["half_marathon", "marathon", "10k", "5k", "other"]
    event_name: str = Field(min_length=1, max_length=80)
    event_date: date
    target_time_s: int = Field(ge=1, le=172800)


def _host_is_local(host: str | None) -> bool:
    if not host:
        return False
    try:
        parsed = urlsplit("//" + host)
        return parsed.hostname is not None and parsed.hostname.lower() in ALLOWED_HOSTS and parsed.username is None
    except ValueError:
        return False


def create_app(data_dir: Path | None = None, frontend_dir: Path | None = None) -> FastAPI:
    """Build API and optional production React bundle for one local data store."""
    store = ActivityStore(data_dir or default_data_dir())
    services = HubServices(store)
    orchestrator = SyncOrchestrator(services)
    dist = (frontend_dir or (Path(__file__).parent.parent / "frontend" / "dist")).resolve()
    app = FastAPI(title="Garmin Training Data Hub", version="0.3.0-dev",
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.state.services = services
    app.state.sync_orchestrator = orchestrator

    @app.middleware("http")
    async def local_request_guard(request: Request, call_next):
        if not _host_is_local(request.headers.get("host")):
            return JSONResponse(status_code=400, content={"detail": "Dozwolone jest wyłącznie połączenie lokalne."})
        origin = request.headers.get("origin")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin:
            try:
                parsed = urlsplit(origin)
                origin_host = parsed.hostname.lower() if parsed.hostname else None
                request_parts = urlsplit("//" + request.headers.get("host", ""))
                request_host = request_parts.hostname.lower() if request_parts.hostname else None
                valid_origin = (parsed.scheme in {"http", "https"} and origin_host in ALLOWED_HOSTS
                                and request_host in ALLOWED_HOSTS and parsed.username is None
                                and not parsed.path and not parsed.query and not parsed.fragment)
            except ValueError:
                valid_origin = False
            if not valid_origin:
                return JSONResponse(status_code=403, content={"detail": "Żądanie z niedozwolonego źródła."})
        return await call_next(request)

    @app.exception_handler(PrivateFileError)
    async def private_data_error(_: Request, __: PrivateFileError):
        return JSONResponse(status_code=503, content={"detail": "Lokalne dane są niedostępne lub wymagają sprawdzenia."})

    @app.get("/api/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/status", tags=["system"])
    def status() -> dict:
        try:
            return services.database_status()
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalna baza jest niedostępna. Uruchom `garmin-hub db import`.") from None

    @app.get("/api/v1/settings", tags=["system"])
    def settings() -> dict:
        try:
            load_key()
            key_configured = True
        except ConfigError:
            key_configured = False
        try:
            db_status = services.database_status()
            database_ready = True
        except PrivateFileError:
            db_status = None
            database_ready = False
        return {"mode": "local_only", "garmin_key_configured": key_configured,
                "database_ready": database_ready,
                "frontend_available": (dist / "index.html").is_file(),
                "api_docs_path": "/api/docs",
                "database": {"schema_version": db_status.get("schema_version") if db_status else None,
                             "last_sync_status": db_status.get("metadata", {}).get("last_sync_status") if db_status else None}}

    @app.get("/api/v1/goal", tags=["settings"])
    def get_training_goal() -> dict:
        return services.training_goal()

    @app.put("/api/v1/goal", tags=["settings"])
    def put_training_goal(payload: GoalRequest) -> dict:
        try:
            return services.set_training_goal(goal_type=payload.goal_type, event_name=payload.event_name,
                                              event_date=payload.event_date, target_time_s=payload.target_time_s)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny cel treningowy.") from None

    @app.delete("/api/v1/goal", tags=["settings"])
    def delete_training_goal() -> dict:
        return services.clear_training_goal()

    @app.get("/api/v1/dashboard", tags=["dashboard"])
    def dashboard(start_date: date | None = None, end_date: date | None = None) -> dict:
        end = end_date or today_local()
        start = start_date or end - timedelta(days=29)
        if start > end:
            raise HTTPException(status_code=422, detail="Data początkowa musi poprzedzać końcową.")
        try:
            result = services.dashboard(start, end)
            result["goal"] = services.training_goal()
            return result
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalna baza jest niedostępna.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Zakres dashboardu nie może przekraczać 366 dni.") from None

    @app.get("/api/v1/activities", tags=["activities"])
    def activities(
        start_date: date | None = None,
        end_date: date | None = None,
        category: str | None = Query(default=None, min_length=1, max_length=80),
        search: str | None = Query(default=None, min_length=1, max_length=100),
        fit: str = Query(default="any", pattern="^(any|available|missing)$"),
        sort: str = Query(default="date_desc", pattern="^(date_desc|date_asc|distance_desc|duration_desc|name_asc)$"),
        page: int = Query(default=1, ge=1, le=100_000),
        page_size: int = Query(default=25, ge=1, le=100),
    ) -> dict:
        if start_date and end_date and start_date > end_date:
            raise HTTPException(status_code=422, detail="Data początkowa musi poprzedzać końcową.")
        try:
            return services.activities_page(start=start_date, end=end_date, category=category,
                                            search=search, fit=fit, sort=sort,
                                            page=page, page_size=page_size)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawne filtry aktywności.") from None

    @app.get("/api/v1/activities/{activity_id}", tags=["activities"])
    def activity(activity_id: str) -> dict:
        try:
            return services.activity_detail(activity_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Aktywność nie istnieje w lokalnej bazie.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator aktywności.") from None

    @app.get("/api/v1/sync", tags=["sync"])
    def sync_status() -> dict:
        return orchestrator.status()

    @app.post("/api/v1/sync", tags=["sync"], status_code=202)
    def start_sync(payload: SyncRequest) -> dict:
        try:
            return orchestrator.start(days=payload.days, include_export=payload.include_export)
        except RuntimeError:
            raise HTTPException(status_code=409, detail="Synchronizacja już trwa.") from None

    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Nie znaleziono endpointu API.")
        index = dist / "index.html"
        if not index.is_file():
            raise HTTPException(status_code=503, detail="Brak zbudowanego panelu. Uruchom `npm run build` w frontend/.")
        candidate = (dist / path).resolve()
        if path and candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)

    return app
