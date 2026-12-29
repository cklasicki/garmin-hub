"""POC-09–12: full bounded date-window ingestion into a private file store."""

from __future__ import annotations

from collections import Counter
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .activities import PAGE_SIZE, activity_id, collect_activities, detail_for, local_day
from .classification import classify_with_rules, load_rules
from .activity_store import ActivityStore, FitError
from .api import ApiError, Client
from .database import import_locked
from .private_files import PrivateFileError


# Zakres historii aktywności (WEB-021). Recovery i eksport pozostają na 30 dniach.
MAX_ACTIVITY_SYNC_DAYS = 90


def stop_after(exc: ApiError) -> bool:
    return exc.status in (401, 429, 500, 502, 503, 504) or exc.code in (
        "network_error", "network_or_tls_error", "tls_error"
    )


def _coverage(records: list[dict], start: date, end: date, *, complete: bool) -> dict:
    """Jawny opis pokrycia okna. Brak aktywności nie oznacza dnia bez treningu."""
    dates = sorted({r["date"] for r in records if r.get("date")})
    return {
        "requested_start_date": start.isoformat(),
        "requested_end_date": end.isoformat(),
        "window_complete": complete,
        "activity_days": len(dates),
        "first_activity_date": dates[0] if dates else None,
        "last_activity_date": dates[-1] if dates else None,
        "note": "Pokrycie okna pobrania; nie potwierdza kompletności każdego dnia.",
    }


def sync_activities(client: Client, store: ActivityStore, *, days: int = 30,
                    today: date | None = None, page_size: int = PAGE_SIZE,
                    skip_fit: bool = False, refresh_fit: bool = False,
                    progress=lambda current, total: None) -> dict:
    if not 1 <= days <= MAX_ACTIVITY_SYNC_DAYS or skip_fit and refresh_fit:
        raise ValueError("invalid_sync_options")
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    counts = Counter({k: 0 for k in (
        "summaries_saved", "details_saved", "details_unavailable", "details_errors", "details_skipped",
        "fit_downloaded", "fit_cached", "fit_unavailable", "fit_errors", "fit_skipped", "fit_files",
    )})
    categories = Counter()
    sources = Counter()
    issues = Counter()
    records = []
    with store.locked():
        rules = load_rules(store)
        pages = collect_activities(client, start, end, page_size=page_size)
        stopped = pages.error_code is not None
        if pages.error_code:
            issues["pagination:" + pages.error_code] += 1
        for index, item in enumerate(pages.records, 1):
            aid = activity_id(item["activityId"])
            assert aid is not None
            store.summary(aid, item)
            counts["summaries_saved"] += 1
            detail = None
            if stopped:
                counts["details_skipped"] += 1
                detail_status = "skipped"
            else:
                try:
                    detail = detail_for(client, aid)
                    store.detail(aid, detail)
                    counts["details_saved"] += 1
                    detail_status = "ok"
                except ApiError as exc:
                    detail_status = "unavailable" if exc.status == 404 else "error"
                    counts["details_" + ("unavailable" if detail_status == "unavailable" else "errors")] += 1
                    issues["detail:" + (str(exc.status) if exc.status is not None else exc.code)] += 1
                    stopped = stop_after(exc)
            category = classify_with_rules(item, detail, rules)
            categories[category.category] += 1
            sources[category.source] += 1
            fit_status = "skipped"
            fit_count = 0
            if skip_fit or stopped:
                counts["fit_skipped"] += 1
            else:
                cached = None if refresh_fit else store.cached_fit_count(aid)
                if cached is not None:
                    fit_count = cached
                    fit_status = "cached"
                    counts["fit_cached"] += 1
                else:
                    try:
                        response = client.get(f"/download-service/files/activity/{aid}",
                            accept="application/zip, application/x-zip-compressed, application/octet-stream")
                        if not response.body:
                            fit_status = "unavailable"
                            counts["fit_unavailable"] += 1
                            issues["fit:empty_response"] += 1
                        else:
                            fit_count = store.save_fit(aid, response.body)
                            fit_status = "downloaded"
                            counts["fit_downloaded"] += 1
                    except FitError as exc:
                        fit_status = "error"
                        counts["fit_errors"] += 1
                        issues["fit:" + str(exc)] += 1
                    except ApiError as exc:
                        fit_status = "unavailable" if exc.status == 404 else "error"
                        counts["fit_unavailable" if exc.status == 404 else "fit_errors"] += 1
                        issues["fit:" + (str(exc.status) if exc.status is not None else exc.code)] += 1
                        stopped = stop_after(exc)
                counts["fit_files"] += fit_count
            day = local_day(item)
            records.append({
                "activity_id": aid, "date": day.isoformat() if day else None,
                "category": category.category, "classification_source": category.source,
                "detail_status": detail_status, "fit_status": fit_status, "fit_count": fit_count,
            })
            progress(index, len(pages.records))
        complete = pages.complete and not (
            counts["details_errors"] or counts["details_unavailable"] or counts["details_skipped"]
            or counts["fit_errors"] or (counts["fit_skipped"] and not skip_fit)
        )
        report = {
            "sync_report_version": 1, "generated_utc": datetime.now(timezone.utc).isoformat(),
            "start_date": start.isoformat(), "end_date": end.isoformat(), "days": days,
            "status": "complete" if complete else "partial",
            "pagination": pages.metadata(), "counts": dict(counts),
            "classification": dict(sorted(categories.items())),
            "classification_sources": dict(sorted(sources.items())),
            "issues": dict(sorted(issues.items())),
            "fit_requested": not skip_fit,
            "note": "Aggregate diagnostic counts only; no activity IDs, names, GPS or measurement values.",
        }
        report["coverage"] = _coverage(records, start, end, complete=pages.complete)
        snapshot = {"report": report, "activities": records}
        store.index(snapshot)  # Preserve raw sync evidence even if SQLite fails.
        try:
            report["database"] = import_locked(store, snapshot)
        except (sqlite3.Error, PrivateFileError, OSError):
            report["database"] = {"status": "error", "reason": "local_database_error"}
        store.index(snapshot)
        return report
