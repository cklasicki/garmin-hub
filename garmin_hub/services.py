"""Application-level use cases shared by CLI and the local web API.

Keep transport concerns (argparse, HTTP, JSON rendering) outside this module.
The service methods call the existing domain modules so CLI and future API
routes share the same validation, storage rules, and calculations.
"""

from __future__ import annotations

from datetime import date

from .activity_store import ActivityStore
from .dashboard_data import activity_detail, activity_page, dashboard_data
from .ai_export import export_chatgpt, validate_saved
from .database import database_status, import_cache
from .fit_analytics import fit_laps, fit_status, fit_summary, import_fit
from .recovery import recovery_daily, recovery_status, trend_report
from .recovery import sync_recovery
from .sync import sync_activities
from .training_analytics import (
    compare_zones,
    historical_zones,
    sync_zones,
    weekly_report,
    zone_profiles,
)
from .training_goal import clear_goal, get_goal, set_goal


class HubServices:
    """Use cases over one configured local activity store."""

    def __init__(self, store: ActivityStore):
        self.store = store

    def database_status(self) -> dict:
        return database_status(self.store)

    def import_cached_activities(self) -> dict:
        return import_cache(self.store)

    def sync_activities(self, client, *, days: int = 30, skip_fit: bool = False,
                        refresh_fit: bool = False, progress=lambda current, total: None) -> dict:
        return sync_activities(
            client,
            self.store,
            days=days,
            skip_fit=skip_fit,
            refresh_fit=refresh_fit,
            progress=progress,
        )

    def fit_import(self, *, force: bool = False) -> dict:
        return import_fit(self.store, force=force)

    def fit_status(self) -> dict:
        return fit_status(self.store)

    def fit_summary(self, limit: int = 10) -> dict:
        if not 1 <= limit <= 1000:
            raise ValueError("limit_out_of_range")
        return fit_summary(self.store, limit)

    def fit_laps(self, activity_id: str) -> dict:
        return fit_laps(self.store, activity_id)

    def zone_profiles(self) -> list[dict]:
        return zone_profiles(self.store)

    def zone_history(self, limit: int = 10) -> list[dict]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit_out_of_range")
        return historical_zones(self.store, limit)

    def compare_activity_zones(self, activity_id: str, sport: str) -> dict:
        return compare_zones(self.store, activity_id, sport)

    def sync_heart_rate_zones(self, client) -> dict:
        return sync_zones(client, self.store)

    def sync_recovery(self, client, *, days: int = 30, end: date | None = None) -> dict:
        return sync_recovery(client, self.store, days=days, end=end)

    def weekly_report(self, weeks: int = 4, end: date | None = None) -> dict:
        if not 1 <= weeks <= 52:
            raise ValueError("weeks_out_of_range")
        return weekly_report(self.store, weeks, end=end)

    def recovery_status(self, days: int = 7, end: date | None = None) -> dict:
        if not 1 <= days <= 30:
            raise ValueError("days_out_of_range")
        return recovery_status(self.store, days, end=end)

    def recovery_daily(self, days: int = 7, end: date | None = None) -> list[dict]:
        if not 1 <= days <= 30:
            raise ValueError("days_out_of_range")
        return recovery_daily(self.store, days, end=end)

    def recovery_trends(self, end: date | None = None) -> dict:
        return trend_report(self.store, end=end)

    def training_context(self, days: int = 30, end: date | None = None) -> dict:
        if not 1 <= days <= 30:
            raise ValueError("days_out_of_range")
        return export_chatgpt(self.store, days=days, end=end)

    def validate_training_context(self) -> dict:
        return validate_saved(self.store)

    def dashboard(self, start: date, end: date) -> dict:
        return dashboard_data(self.store, start, end)

    def activities_page(self, *, start: date | None = None, end: date | None = None,
                        category: str | None = None, search: str | None = None,
                        fit: str = "any", sort: str = "date_desc",
                        page: int = 1, page_size: int = 25) -> dict:
        if not 1 <= page <= 100_000 or not 1 <= page_size <= 100:
            raise ValueError("pagination_out_of_range")
        return activity_page(self.store, start=start, end=end, category=category,
                             search=search, fit=fit, sort=sort, page=page, page_size=page_size)

    def activity_detail(self, activity_id: str) -> dict:
        return activity_detail(self.store, activity_id)

    def training_goal(self) -> dict:
        return get_goal(self.store)

    def set_training_goal(self, *, goal_type: str, event_name: str,
                          event_date: date, target_time_s: int) -> dict:
        return set_goal(self.store, goal_type=goal_type, event_name=event_name,
                        event_date=event_date, target_time_s=target_time_s)

    def clear_training_goal(self) -> dict:
        return clear_goal(self.store)
