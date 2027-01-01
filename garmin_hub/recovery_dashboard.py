"""WEB-025: recovery dashboard over stored Garmin wellness data (read-only, no network).

Shows daily Garmin values with their source and field name, known-day coverage and
means over known days only. Missing measurements are null, never zero. There is no
readiness score and no judgement about a day; Garmin's own baseline is shown as a field.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import json

from .database import connection
from .recovery import _rows
from .training_analytics import today_local

# key, label, source, series (None = any channel), Garmin field, unit
DAILY_METRICS = (
    ("hrv_night_ms", "HRV nocne [ms]", "hrv", "daily", "hrv_night_ms", "ms"),
    ("hrv_weekly_ms", "HRV średnie tygodniowe [ms]", "hrv", "daily", "hrv_weekly_ms", "ms"),
    ("hrv_baseline_low_ms", "Baseline HRV – dolna granica [ms]", "hrv", "daily", "baseline_low_ms", "ms"),
    ("hrv_baseline_upper_ms", "Baseline HRV – górna granica [ms]", "hrv", "daily", "baseline_upper_ms", "ms"),
    ("sleep_s", "Czas snu [s]", "sleep", "daily", "sleep_s", "s"),
    ("sleep_score", "Wynik snu", "sleep", "daily", "sleep_score", "pkt"),
    ("resting_hr_bpm", "Tętno spoczynkowe [bpm]", "daily_summary", "daily", "resting_hr_bpm", "bpm"),
    ("body_battery_charged", "Naładowanie Body Battery", "body_battery", "daily", "charged", "pkt"),
    ("body_battery_drained", "Rozładowanie Body Battery", "body_battery", "daily", "drained", "pkt"),
    ("stress_avg", "Średni poziom stresu", "stress", "daily", "stress_avg", "pkt"),
)
VO2MAX = ("vo2max_precise", "VO2max [ml/kg/min]", "vo2max", None, "vo2max_precise", "ml/kg/min")


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _metric_summary(key, label, source, series, field, unit, days, values):
    """values: list of (date_iso, value) for known days, ascending by date."""
    known = [v for _, v in values]
    return {
        "key": key, "label": label, "source": source, "field": field, "unit": unit,
        "series": series, "window_days": days, "known_days": len(known),
        "missing_days": days - len(known),
        "mean": round(sum(known) / len(known), 2) if known else None,
        "latest": known[-1] if known else None,
        "latest_date": values[-1][0] if values else None,
    }


def recovery_dashboard(store, *, days: int = 7, end: date | None = None) -> dict:
    if not 1 <= days <= 30:
        raise ValueError("days_out_of_range")
    end = end or today_local()
    start = end - timedelta(days=days - 1)
    with store.locked(), connection(store, create=False) as db:
        rows = _rows(db, start, end)
        last_run = db.execute("SELECT MAX(run_utc) FROM wellness_fetches").fetchone()[0]
        last_chunks = [dict(x) for x in db.execute(
            "SELECT source,status,COUNT(*) AS chunks FROM wellness_fetches WHERE run_utc=? "
            "GROUP BY source,status ORDER BY source", (last_run,))] if last_run else []

    window = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    # (source, series, metric) -> [(date, value)], and per-day lookup
    values: dict[tuple, list] = defaultdict(list)
    by_day: dict[str, dict[tuple, float]] = defaultdict(dict)
    for row in rows:
        metrics = json.loads(row["metrics_json"])
        for field, raw in metrics.items():
            value = _number(raw)
            if value is None:
                continue
            values[(row["source"], row["series"], field)].append((row["local_date"], value))
            by_day[row["local_date"]][(row["source"], row["series"], field)] = value

    metrics = []
    for key, label, source, series, field, unit in DAILY_METRICS:
        points = sorted(values.get((source, series, field), []))
        metrics.append(_metric_summary(key, label, source, series, field, unit, days, points))

    # VO2max is kept per sport channel; never mixed across channels.
    vo2_channels = sorted({series for (src, series, field) in values if src == VO2MAX[2] and field == VO2MAX[4]})
    vo2_points = []
    for channel in vo2_channels:
        points = sorted(values[(VO2MAX[2], channel, VO2MAX[4])])
        metrics.append(_metric_summary(VO2MAX[0], VO2MAX[1], VO2MAX[2], channel, VO2MAX[4], VO2MAX[5],
                                       days, points))
        vo2_points.extend({"date": d, "series": channel, "value": v} for d, v in points)

    daily = []
    for day in window:
        row_values = {}
        for key, _, source, series, field, _ in DAILY_METRICS:
            row_values[key] = by_day[day].get((source, series, field))
        daily.append({"date": day, "values": row_values})

    return {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": days,
        "last_sync_utc": last_run,
        "last_sync_chunks": last_chunks,
        "metrics": metrics,
        "daily": daily,
        "vo2max_points": sorted(vo2_points, key=lambda p: (p["date"], p["series"])),
        "definitions": {
            "coverage": "Dni z wartością / dni w oknie. Brak pomiaru nie jest zerem i nie wchodzi do średniej.",
            "mean": "Średnia tylko z dni z wartością.",
            "sources": "Każdy wskaźnik pokazuje źródło Garmin (hrv, sleep, body_battery, stress, daily_summary, vo2max) i pole zapisane w lokalnej bazie.",
            "baseline": "Zakres HRV (baseline) pochodzi z Garmin; nie jest oceną dnia.",
            "no_custom_index": "Brak własnego wskaźnika gotowości i oceny treningu; pokazywane są tylko wartości Garmin.",
            "data": "Dane tylko z lokalnej bazy; odczyt nie wykonuje zapytań do Garmin.",
        },
    }
