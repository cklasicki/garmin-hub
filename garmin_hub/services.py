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
from .context_schema_v2 import DEFAULT_MAX_CHARS
from .context_v2 import export_context_v2, validate_saved_v2
from .database import database_status, import_cache
from .prompts import list_templates, render_saved
from .fit_analytics import fit_laps, fit_status, fit_summary, import_fit
from .load_analytics import load_report
from .running_efficiency import efficiency_report
from .aerobic_decoupling import decoupling_report
from .recovery import recovery_daily, recovery_status, trend_report
from .recovery import sync_recovery
from .recovery_dashboard import recovery_dashboard
from .sync import sync_activities
from .training_analytics import (
    compare_rest_vs_fit,
    compare_zones,
    historical_zones,
    sync_zones,
    weekly_report,
    zone_profiles,
    zone_quality,
)
from .training_planning import (
    active_goal, archive_goal, calendar_data, clear_active_goal, clear_manual_match,
    create_cycle, create_goal, create_plan, delete_feedback, delete_workout,
    get_feedback, get_profile, list_cycles, list_goals, list_plans, list_workouts,
    manual_match, save_feedback, save_profile, save_workout, set_active_goal,
    update_cycle, update_goal,
)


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

    def zone_profiles(self, sport: str | None = None) -> list[dict]:
        return zone_profiles(self.store, sport)

    def zone_history(self, limit: int = 10, sport: str | None = None) -> list[dict]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit_out_of_range")
        return historical_zones(self.store, limit, sport)

    def compare_activity_zones(self, activity_id: str, sport: str) -> dict:
        return compare_zones(self.store, activity_id, sport)

    def compare_zone_sources(self, activity_id: str, sport: str) -> dict:
        return compare_rest_vs_fit(self.store, activity_id, sport)

    def zone_quality(self, start: date, end: date) -> dict:
        if start > end or (end - start).days > 366:
            raise ValueError("invalid_range")
        return zone_quality(self.store, start, end)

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

    def recovery_dashboard(self, days: int = 7, end: date | None = None) -> dict:
        if not 1 <= days <= 30:
            raise ValueError("days_out_of_range")
        return recovery_dashboard(self.store, days=days, end=end)

    def recovery_trends(self, end: date | None = None) -> dict:
        return trend_report(self.store, end=end)

    def training_load(self, weeks: int = 12, end: date | None = None) -> dict:
        return load_report(self.store, weeks=weeks, end=end)

    def running_efficiency(self, weeks: int = 12, end: date | None = None) -> dict:
        return efficiency_report(self.store, weeks=weeks, end=end)

    def aerobic_decoupling(self, weeks: int = 12, end: date | None = None) -> dict:
        return decoupling_report(self.store, weeks=weeks, end=end)

    def training_context(self, days: int = 30, end: date | None = None) -> dict:
        if not 1 <= days <= 30:
            raise ValueError("days_out_of_range")
        return export_chatgpt(self.store, days=days, end=end)

    def validate_training_context(self) -> dict:
        return validate_saved(self.store)

    def training_context_v2(self, days: int = 30, end: date | None = None,
                            max_chars: int = DEFAULT_MAX_CHARS) -> dict:
        return export_context_v2(self.store, days=days, end=end, max_chars=max_chars)

    def validate_training_context_v2(self) -> dict:
        return validate_saved_v2(self.store)

    def prompt_templates(self) -> list[dict]:
        return list_templates()

    def render_prompt(self, template_type: str, out: str | None = None) -> dict:
        return render_saved(self.store, template_type, out)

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
        return active_goal(self.store)

    def set_training_goal(self, *, goal_type: str, event_name: str,
                          event_date: date, target_time_s: int) -> dict:
        return set_active_goal(self.store, goal_type=goal_type, event_name=event_name,
                               event_date=event_date, target_time_s=target_time_s)

    def clear_training_goal(self) -> dict:
        return clear_active_goal(self.store)

    def athlete_profile(self) -> dict:
        return get_profile(self.store)

    def save_athlete_profile(self, profile: dict) -> dict:
        return save_profile(self.store, profile)

    def training_goals(self, *, include_archived: bool = False) -> dict:
        return list_goals(self.store, include_archived=include_archived)

    def create_training_goal(self, **payload) -> dict:
        return create_goal(self.store, **payload)

    def update_training_goal(self, goal_id: str, **payload) -> dict:
        return update_goal(self.store, goal_id, **payload)

    def archive_training_goal(self, goal_id: str) -> dict:
        return archive_goal(self.store, goal_id)

    def training_plans(self, *, goal_id: str | None = None) -> list[dict]:
        return list_plans(self.store, goal_id=goal_id)

    def create_training_plan(self, **payload) -> dict:
        return create_plan(self.store, **payload)

    def training_cycles(self, *, plan_id: str) -> list[dict]:
        return list_cycles(self.store, plan_id=plan_id)

    def create_training_cycle(self, **payload) -> dict:
        return create_cycle(self.store, **payload)

    def update_training_cycle(self, cycle_id: str, **payload) -> dict:
        return update_cycle(self.store, cycle_id, **payload)

    def planned_workouts(self, *, start_date: date, end_date: date,
                         plan_id: str | None = None) -> list[dict]:
        return list_workouts(self.store, start_date=start_date, end_date=end_date, plan_id=plan_id)

    def save_planned_workout(self, **payload) -> dict:
        return save_workout(self.store, **payload)

    def update_planned_workout(self, workout_id: str, **payload) -> dict:
        return save_workout(self.store, workout_id=workout_id, require_existing=True, **payload)

    def delete_planned_workout(self, workout_id: str) -> None:
        delete_workout(self.store, workout_id)

    def calendar(self, start_date: date, end_date: date) -> dict:
        return calendar_data(self.store, start_date, end_date)

    def match_workout(self, workout_id: str, activity_id: str) -> dict:
        return manual_match(self.store, workout_id, activity_id)

    def clear_workout_match(self, workout_id: str) -> None:
        clear_manual_match(self.store, workout_id)

    def activity_feedback(self, activity_id: str) -> dict:
        return get_feedback(self.store, activity_id)

    def save_activity_feedback(self, activity_id: str, **payload) -> dict:
        return save_feedback(self.store, activity_id, **payload)

    def delete_activity_feedback(self, activity_id: str) -> None:
        delete_feedback(self.store, activity_id)
