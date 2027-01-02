"""Local-only FastAPI adapter over shared Garmin Hub services."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal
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

# Only loopback names are accepted in production; tests opt in to extra hosts explicitly.
PRODUCTION_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
API_DOCS_PATH = "/api/docs"
OPENAPI_PATH = "/api/openapi.json"
# Applied to HTML and static responses only; the JSON API never renders documents.
CONTENT_SECURITY_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                           "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
                           "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
GENERIC_SERVER_ERROR = "Wewnętrzny błąd lokalnego serwera."


class SyncRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=90)
    include_export: bool = False


class GoalRequest(BaseModel):
    goal_type: Literal["half_marathon", "marathon", "10k", "5k", "other"]
    event_name: str = Field(min_length=1, max_length=80)
    event_date: date
    target_time_s: int = Field(ge=1, le=172800)


class AthleteProfileRequest(BaseModel):
    available_days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]] = Field(default_factory=list)
    sessions_per_week: int | None = Field(default=None, ge=1, le=14)
    preferred_times: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    supplementary_sports: list[str] = Field(default_factory=list)


class TrainingGoalRequest(BaseModel):
    goal_type: Literal["half_marathon", "marathon", "10k", "5k", "other"]
    event_name: str = Field(min_length=1, max_length=80)
    event_date: date
    distance_m: float | None = Field(default=None, ge=100, le=200000)
    target_time_s: int | None = Field(default=None, ge=60, le=172800)
    priority: int = Field(default=3, ge=1, le=5)
    status: Literal["active", "archived"] = "active"
    is_primary: bool = False


class TrainingPlanRequest(BaseModel):
    goal_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=100)
    status: Literal["draft", "active", "archived"] = "draft"


class TrainingCycleRequest(BaseModel):
    cycle_type: Literal["macro", "phase", "meso", "micro"]
    title: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date
    parent_id: str | None = Field(default=None, max_length=64)
    sort_order: int = Field(default=0, ge=-1000, le=1000)


class PlannedWorkoutRequest(BaseModel):
    plan_id: str = Field(min_length=1, max_length=64)
    cycle_id: str | None = Field(default=None, max_length=64)
    local_date: date
    sport: Literal["running", "crossfit", "walking", "strength", "rest", "other"]
    name: str = Field(min_length=1, max_length=100)
    notes: str = Field(default="", max_length=2000)
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    status: Literal["planned", "skipped"] = "planned"


class ManualMatchRequest(BaseModel):
    activity_id: str = Field(min_length=1, max_length=64)


class TrainingFeedbackRequest(BaseModel):
    rpe: int | None = Field(default=None, ge=1, le=10)
    mood: Literal["great", "good", "neutral", "tired", "poor"] | None = None
    fatigue: int | None = Field(default=None, ge=0, le=10)
    pain: int | None = Field(default=None, ge=0, le=10)
    notes: str = Field(default="", max_length=2000)


def _parse_authority(value: str | None, default_port: int) -> tuple[str, int] | None:
    """Return (hostname, port) for a Host or Origin authority; reject userinfo, paths and bad ports."""
    if not value:
        return None
    try:
        parsed = urlsplit("//" + value)
        port = parsed.port
        hostname = parsed.hostname
    except ValueError:
        return None
    if not hostname or parsed.username is not None or parsed.password is not None \
            or parsed.path or parsed.query or parsed.fragment:
        return None
    return hostname.lower(), port if port is not None else default_port


def _origin_matches_host(origin: str, host: str | None, allowed: frozenset[str]) -> bool:
    """Origin must name an allowed host on the same port as the Host header (no bare-scheme or path tricks)."""
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or parsed.path or parsed.query or parsed.fragment:
        return False
    origin_parts = _parse_authority(parsed.netloc, 443 if parsed.scheme == "https" else 80)
    host_parts = _parse_authority(host, 80)
    return (origin_parts is not None and host_parts is not None
            and origin_parts[0] in allowed and origin_parts == host_parts)


def _secure_headers(response, path: str):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if path == "/api" or path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    else:
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    return response


def create_app(data_dir: Path | None = None, frontend_dir: Path | None = None, *,
               allowed_hosts: frozenset[str] = PRODUCTION_HOSTS, dev_api_docs: bool = False) -> FastAPI:
    """Build API and optional production React bundle for one local data store.

    ``allowed_hosts`` is for tests only (they pass ``testserver``); the CLI never changes it.
    ``dev_api_docs`` exposes Swagger/OpenAPI for development; it is off by default.
    """
    store = ActivityStore(data_dir or default_data_dir())
    services = HubServices(store)
    orchestrator = SyncOrchestrator(services)
    dist = (frontend_dir or (Path(__file__).parent.parent / "frontend" / "dist")).resolve()
    app = FastAPI(title="Garmin Training Data Hub", version="0.3.0-dev",
                  docs_url=API_DOCS_PATH if dev_api_docs else None, redoc_url=None,
                  openapi_url=OPENAPI_PATH if dev_api_docs else None)
    app.state.services = services
    app.state.sync_orchestrator = orchestrator
    allowed = frozenset(host.lower() for host in allowed_hosts)

    @app.middleware("http")
    async def local_request_guard(request: Request, call_next):
        path = request.url.path
        host = request.headers.get("host")
        host_parts = _parse_authority(host, 80)
        if host_parts is None or host_parts[0] not in allowed:
            return _secure_headers(JSONResponse(status_code=400, content={"detail": "Dozwolone jest wyłącznie połączenie lokalne."}), path)
        origin = request.headers.get("origin")
        if request.method in MUTATING_METHODS and origin is not None and not _origin_matches_host(origin, host, allowed):
            return _secure_headers(JSONResponse(status_code=403, content={"detail": "Żądanie z niedozwolonego źródła."}), path)
        return _secure_headers(await call_next(request), path)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, _: Exception):
        # Never echo exception text, paths or tracebacks to the browser.
        return _secure_headers(JSONResponse(status_code=500, content={"detail": GENERIC_SERVER_ERROR}), request.url.path)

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
                "api_docs_path": API_DOCS_PATH if dev_api_docs else None,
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

    @app.get("/api/v1/profile", tags=["planning"])
    def get_athlete_profile() -> dict:
        return services.athlete_profile()

    @app.put("/api/v1/profile", tags=["planning"])
    def put_athlete_profile(payload: AthleteProfileRequest) -> dict:
        try:
            return services.save_athlete_profile(payload.model_dump())
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny profil treningowy.") from None

    @app.get("/api/v1/goals", tags=["planning"])
    def get_training_goals(include_archived: bool = False) -> dict:
        return services.training_goals(include_archived=include_archived)

    @app.post("/api/v1/goals", tags=["planning"], status_code=201)
    def post_training_goal(payload: TrainingGoalRequest) -> dict:
        try:
            return services.create_training_goal(**payload.model_dump())
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny cel treningowy.") from None

    @app.put("/api/v1/goals/{goal_id}", tags=["planning"])
    def put_training_goal_by_id(goal_id: str, payload: TrainingGoalRequest) -> dict:
        try:
            return services.update_training_goal(goal_id, **payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono celu treningowego.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny cel treningowy.") from None

    @app.delete("/api/v1/goals/{goal_id}", tags=["planning"])
    def delete_training_goal_by_id(goal_id: str) -> dict:
        try:
            return services.archive_training_goal(goal_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono celu treningowego.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator celu.") from None

    @app.post("/api/v1/goals/{goal_id}/primary", tags=["planning"])
    def make_primary_goal(goal_id: str) -> dict:
        try:
            items = services.training_goals(include_archived=True)["items"]
            goal = next(item for item in items if item["goal_id"] == goal_id and item["status"] == "active")
            return services.update_training_goal(goal_id, **{key: goal[key] for key in (
                "goal_type", "event_name", "event_date", "distance_m", "target_time_s", "priority", "status")},
                is_primary=True)
        except (KeyError, StopIteration):
            raise HTTPException(status_code=404, detail="Nie znaleziono aktywnego celu.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator celu.") from None

    @app.get("/api/v1/plans", tags=["planning"])
    def get_training_plans(goal_id: str | None = None) -> list[dict]:
        try:
            return services.training_plans(goal_id=goal_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator celu.") from None

    @app.post("/api/v1/plans", tags=["planning"], status_code=201)
    def post_training_plan(payload: TrainingPlanRequest) -> dict:
        try:
            return services.create_training_plan(**payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono celu treningowego.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny plan treningowy.") from None

    @app.get("/api/v1/plans/{plan_id}/cycles", tags=["planning"])
    def get_training_cycles(plan_id: str) -> list[dict]:
        try:
            return services.training_cycles(plan_id=plan_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator planu.") from None

    @app.post("/api/v1/plans/{plan_id}/cycles", tags=["planning"], status_code=201)
    def post_training_cycle(plan_id: str, payload: TrainingCycleRequest) -> dict:
        try:
            return services.create_training_cycle(plan_id=plan_id, **payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono planu lub cyklu nadrzędnego.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny zakres periodyzacji.") from None

    @app.put("/api/v1/cycles/{cycle_id}", tags=["planning"])
    def put_training_cycle(cycle_id: str, payload: TrainingCycleRequest) -> dict:
        try:
            return services.update_training_cycle(cycle_id, **payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono cyklu treningowego.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny zakres periodyzacji.") from None

    @app.get("/api/v1/workouts", tags=["planning"])
    def get_planned_workouts(start_date: date, end_date: date, plan_id: str | None = None) -> list[dict]:
        try:
            return services.planned_workouts(start_date=start_date, end_date=end_date, plan_id=plan_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny zakres treningów.") from None

    @app.post("/api/v1/workouts", tags=["planning"], status_code=201)
    def post_planned_workout(payload: PlannedWorkoutRequest) -> dict:
        try:
            return services.save_planned_workout(**payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono planu lub cyklu.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawna struktura treningu.") from None

    @app.put("/api/v1/workouts/{workout_id}", tags=["planning"])
    def put_planned_workout(workout_id: str, payload: PlannedWorkoutRequest) -> dict:
        try:
            return services.update_planned_workout(workout_id, **payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono treningu, planu lub cyklu.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawna struktura treningu.") from None

    @app.delete("/api/v1/workouts/{workout_id}", tags=["planning"], status_code=204)
    def delete_planned_workout(workout_id: str) -> None:
        try:
            services.delete_planned_workout(workout_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator treningu.") from None

    @app.get("/api/v1/calendar", tags=["planning"])
    def training_calendar(start_date: date, end_date: date) -> dict:
        try:
            return services.calendar(start_date, end_date)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny zakres kalendarza.") from None

    @app.get("/api/v1/matches", tags=["planning"])
    def workout_matches(start_date: date, end_date: date) -> dict:
        try:
            return services.calendar(start_date, end_date)["matches"]
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny zakres dopasowania.") from None

    @app.post("/api/v1/matches/{workout_id}", tags=["planning"])
    def post_workout_match(workout_id: str, payload: ManualMatchRequest) -> dict:
        try:
            return services.match_workout(workout_id, payload.activity_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono treningu lub aktywności.") from None
        except ValueError:
            raise HTTPException(status_code=409, detail="Aktywność jest już przypisana lub identyfikator jest niepoprawny.") from None

    @app.delete("/api/v1/matches/{workout_id}", tags=["planning"], status_code=204)
    def delete_workout_match(workout_id: str) -> None:
        try:
            services.clear_workout_match(workout_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator treningu.") from None

    @app.get("/api/v1/load", tags=["analytics"])
    def training_load(weeks: int = Query(default=12, ge=1, le=52), end_date: date | None = None) -> dict:
        try:
            return services.training_load(weeks, end_date)
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalne dane są niedostępne lub wymagają sprawdzenia.") from None

    @app.get("/api/v1/running-efficiency", tags=["analytics"])
    def running_efficiency(weeks: int = Query(default=12, ge=1, le=52), end_date: date | None = None) -> dict:
        try:
            return services.running_efficiency(weeks, end_date)
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalne dane są niedostępne lub wymagają sprawdzenia.") from None

    @app.get("/api/v1/aerobic-decoupling", tags=["analytics"])
    def aerobic_decoupling(weeks: int = Query(default=12, ge=1, le=52), end_date: date | None = None) -> dict:
        try:
            return services.aerobic_decoupling(weeks, end_date)
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalne dane są niedostępne lub wymagają sprawdzenia.") from None

    @app.get("/api/v1/recovery/dashboard", tags=["recovery"])
    def recovery_dashboard(days: int = Query(default=7, ge=1, le=30), end_date: date | None = None) -> dict:
        try:
            return services.recovery_dashboard(days, end_date)
        except PrivateFileError:
            raise HTTPException(status_code=503, detail="Lokalne dane są niedostępne lub wymagają sprawdzenia.") from None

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

    @app.get("/api/v1/activities/{activity_id}/feedback", tags=["planning"])
    def get_activity_feedback(activity_id: str) -> dict:
        try:
            return services.activity_feedback(activity_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono aktywności.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator aktywności.") from None

    @app.put("/api/v1/activities/{activity_id}/feedback", tags=["planning"])
    def put_activity_feedback(activity_id: str, payload: TrainingFeedbackRequest) -> dict:
        try:
            return services.save_activity_feedback(activity_id, **payload.model_dump())
        except KeyError:
            raise HTTPException(status_code=404, detail="Nie znaleziono aktywności.") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny feedback treningowy.") from None

    @app.delete("/api/v1/activities/{activity_id}/feedback", tags=["planning"], status_code=204)
    def delete_activity_feedback(activity_id: str) -> None:
        try:
            services.delete_activity_feedback(activity_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="Niepoprawny identyfikator aktywności.") from None

    @app.get("/api/v1/zones/profiles", tags=["zones"])
    def zone_profiles(sport: str | None = Query(default=None, pattern="^[A-Za-z_]{1,32}$")) -> dict:
        return {"items": services.zone_profiles(sport), "historical_boundaries_known": False,
                "valid_period": "not_proven"}

    @app.get("/api/v1/zones/history", tags=["zones"])
    def zone_history(limit: int = Query(default=20, ge=1, le=200),
                     sport: str | None = Query(default=None, pattern="^[A-Za-z_]{1,32}$")) -> dict:
        return {"items": services.zone_history(limit, sport), "limit": limit,
                "sport": sport.upper() if sport else None,
                "historical_boundaries_known": False, "valid_period": "not_proven"}

    @app.get("/api/v1/zones/compare", tags=["zones"])
    def zone_compare(activity_id: str = Query(min_length=1, max_length=64),
                     sport: str = Query(pattern="^[A-Za-z_]{1,32}$")) -> dict:
        try:
            rest_vs_fit = services.compare_zone_sources(activity_id, sport)
        except KeyError:
            raise HTTPException(status_code=404, detail="Aktywność nie istnieje w lokalnej bazie.") from None
        try:
            what_if = services.compare_activity_zones(activity_id, sport)
        except PrivateFileError as error:
            what_if = {"status": "unavailable", "detail": str(error)}
        return {"activity_id": activity_id, "sport": sport.upper(),
                "what_if_current_snapshot": what_if, "rest_vs_fit": rest_vs_fit}

    @app.get("/api/v1/zones/quality", tags=["zones"])
    def zone_quality(start_date: date | None = None, end_date: date | None = None) -> dict:
        end = end_date or today_local()
        start = start_date or end - timedelta(days=29)
        if start > end:
            raise HTTPException(status_code=422, detail="Data początkowa musi poprzedzać końcową.")
        try:
            return services.zone_quality(start, end)
        except ValueError:
            raise HTTPException(status_code=422, detail="Zakres raportu jakości nie może przekraczać 366 dni.") from None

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
