"""Background orchestration for a user-triggered local refresh."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import threading
from typing import Callable
from uuid import uuid4

from .api import ApiError, Client
from .config import ConfigError, load_key
from .private_files import PrivateFileError
from .safe_logging import operational_logger
from .sync import MAX_ACTIVITY_SYNC_DAYS
from .token_cache import TokenCache


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SyncOrchestrator:
    """Runs one refresh at a time and publishes a safe, pollable status."""

    def __init__(self, services, *, client_factory: Callable[[], Client] | None = None,
                 key_loader: Callable[[], str] | None = None):
        self.services = services
        self.client_factory = client_factory or self._new_client
        self.key_loader = key_loader or load_key
        self._mutex = threading.RLock()
        self._state: dict = {
            "status": "idle", "job_id": None, "stage": None, "progress": None,
            "started_utc": None, "finished_utc": None, "days": None,
            "stages": {}, "error": None,
        }

    @staticmethod
    def _new_client() -> Client:
        return Client(cache=TokenCache(), logger=operational_logger())

    def status(self) -> dict:
        with self._mutex:
            return deepcopy(self._state)

    def start(self, *, days: int = 30, include_export: bool = False) -> dict:
        if not 1 <= days <= MAX_ACTIVITY_SYNC_DAYS:
            raise ValueError("invalid_sync_days")
        with self._mutex:
            if self._state["status"] == "running":
                raise RuntimeError("sync_already_running")
            job_id = uuid4().hex
            self._state = {
                "status": "running", "job_id": job_id, "stage": "authentication",
                "progress": None, "started_utc": _utc_now(), "finished_utc": None,
                "days": days, "stages": {}, "error": None,
            }
        thread = threading.Thread(target=self._run, args=(job_id, days, include_export),
                                  name="garmin-hub-refresh", daemon=True)
        thread.start()
        return self.status()

    def _set(self, job_id: str, **values) -> None:
        with self._mutex:
            if self._state.get("job_id") == job_id:
                self._state.update(values)

    def _stage(self, job_id: str, name: str, status: str, result: dict | None = None,
               error: str | None = None) -> None:
        with self._mutex:
            if self._state.get("job_id") != job_id:
                return
            stages = deepcopy(self._state["stages"])
            stages[name] = {"status": status, "result": result, "error": error,
                            "updated_utc": _utc_now()}
            self._state["stages"] = stages

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        if isinstance(exc, ApiError):
            return f"api_http_{exc.status}" if exc.status else exc.code
        if isinstance(exc, ConfigError):
            return "garmin_key_not_configured"
        if isinstance(exc, PrivateFileError):
            return "local_data_error"
        if isinstance(exc, RuntimeError) and str(exc) == "sync_already_running":
            return "sync_already_running"
        return "operation_failed"

    def _run(self, job_id: str, days: int, include_export: bool) -> None:
        stage_names = ("activities", "fit", "recovery", "zones", "export")
        try:
            # One cross-process lock covers every phase. CLI sync and local API
            # operations use the same lock, so they cannot overlap this job.
            with self.services.store.orchestration_locked():
                self._set(job_id, stage="authentication")
                try:
                    client = self.client_factory()
                    client.authenticate(self.key_loader())
                    self._stage(job_id, "authentication", "complete", {"status": "authenticated"})
                except Exception as exc:
                    error = self._safe_error(exc)
                    self._stage(job_id, "authentication", "error", error=error)
                    for name in stage_names:
                        self._stage(job_id, name, "skipped", error="authentication_failed")
                    self._finish(job_id, "error", error)
                    return

                self._set(job_id, stage="activities", progress={"current": 0, "total": None})
                try:
                    activity_result = self.services.sync_activities(
                        client, days=days,
                        progress=lambda current, total: self._set(
                            job_id, progress={"current": current, "total": total}
                        ),
                    )
                    status = activity_result.get("status", "partial")
                    self._stage(job_id, "activities", status, activity_result)
                except Exception as exc:
                    self._stage(job_id, "activities", "error", error=self._safe_error(exc))

                self._set(job_id, stage="fit", progress=None)
                try:
                    fit_result = self.services.fit_import()
                    self._stage(job_id, "fit", fit_result.get("status", "partial"), fit_result)
                except Exception as exc:
                    self._stage(job_id, "fit", "error", error=self._safe_error(exc))

                self._set(job_id, stage="recovery")
                try:
                    recovery_result = self.services.sync_recovery(client, days=days)
                    self._stage(job_id, "recovery", recovery_result.get("status", "partial"), recovery_result)
                except Exception as exc:
                    self._stage(job_id, "recovery", "error", error=self._safe_error(exc))

                self._set(job_id, stage="zones")
                try:
                    zone_result = self.services.sync_heart_rate_zones(client)
                    self._stage(job_id, "zones", zone_result.get("status", "partial"), zone_result)
                except Exception as exc:
                    self._stage(job_id, "zones", "error", error=self._safe_error(exc))

                self._set(job_id, stage="export")
                if include_export:
                    try:
                        result = self.services.training_context(days=days)
                        # Do not return the host filesystem path through HTTP.
                        result.pop("path", None)
                        self._stage(job_id, "export", "complete", result)
                    except Exception as exc:
                        self._stage(job_id, "export", "error", error=self._safe_error(exc))
                else:
                    self._stage(job_id, "export", "skipped", {"status": "not_requested"})

                states = [item["status"] for item in self.status()["stages"].values()]
                if any(value == "error" for value in states):
                    overall = "partial" if any(value == "complete" for value in states) else "error"
                elif any(value == "partial" for value in states):
                    overall = "partial"
                else:
                    overall = "complete"
                self._finish(job_id, overall)
        except Exception as exc:
            self._finish(job_id, "error", self._safe_error(exc))

    def _finish(self, job_id: str, status: str, error: str | None = None) -> None:
        self._set(job_id, status=status, stage=None, progress=None,
                  finished_utc=_utc_now(), error=error)
