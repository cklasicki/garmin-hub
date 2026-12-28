"""Offline FIT decoding with Garmin's optional Python SDK, never uploading raw data."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
import json
import struct

from .activity_store import (
    ActivityStore, FitError, FIT_NAME, MAX_FIT_BYTES, MAX_METADATA_BYTES, read_private, sha256,
)
from .database import connection, import_locked, _number, _text
from .private_files import PrivateFileError

PARSER_VERSION = "1"
SUMMARY_COLUMNS = (
    "start_utc", "end_utc", "sport", "sub_sport", "timer_s", "elapsed_s",
    "distance_m", "average_hr_bpm", "max_hr_bpm", "average_speed_mps", "max_speed_mps",
    "average_cadence_rpm", "average_power_w", "vertical_oscillation_mm",
    "ground_contact_ms", "step_length_mm", "vertical_ratio_pct",
)
RECORD_COLUMNS = (
    "timestamp_utc", "distance_m", "speed_mps", "hr_bpm", "cadence_rpm", "power_w",
    "vertical_oscillation_mm", "ground_contact_ms", "step_length_mm", "vertical_ratio_pct",
)
EVENT_COLUMNS = ("timestamp_utc", "event", "event_type")


def sdk_version():
    try:
        from garmin_fit_sdk import Decoder, Stream  # noqa: F401
        return version("garmin-fit-sdk")
    except (ImportError, ModuleNotFoundError):
        raise PrivateFileError("Brak FIT SDK. Zainstaluj projekt: python -m pip install -e '.[fit]'") from None


def _time(value):
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _prefer(message, *keys):
    for key in keys:
        v = _number(message.get(key))
        if v is not None:
            return v
    return None


def _summary(m):
    return (
        _time(m.get("start_time")), _time(m.get("timestamp")),
        _text(m.get("sport")), _text(m.get("sub_sport")),
        _number(m.get("total_timer_time")), _number(m.get("total_elapsed_time")),
        _number(m.get("total_distance")), _number(m.get("avg_heart_rate")),
        _number(m.get("max_heart_rate")), _prefer(m, "enhanced_avg_speed", "avg_speed"),
        _prefer(m, "enhanced_max_speed", "max_speed"),
        _prefer(m, "avg_running_cadence", "avg_cadence"), _number(m.get("avg_power")),
        _number(m.get("avg_vertical_oscillation")), _number(m.get("avg_stance_time")),
        _number(m.get("avg_step_length")), _number(m.get("avg_vertical_ratio")),
    )


def _record(m):
    return (
        _time(m.get("timestamp")), _number(m.get("distance")),
        _prefer(m, "enhanced_speed", "speed"), _number(m.get("heart_rate")),
        _number(m.get("cadence")), _number(m.get("power")),
        _number(m.get("vertical_oscillation")), _number(m.get("stance_time")),
        _number(m.get("step_length")), _number(m.get("vertical_ratio")),
    )


def _event(m):
    return (_time(m.get("timestamp")), _text(m.get("event")), _text(m.get("event_type")))


MESSAGE_TYPES = (
    ("session_mesgs", "fit_sessions", SUMMARY_COLUMNS, _summary),
    ("lap_mesgs", "fit_laps", SUMMARY_COLUMNS, _summary),
    ("record_mesgs", "fit_records", RECORD_COLUMNS, _record),
    ("event_mesgs", "fit_events", EVENT_COLUMNS, _event),
)


def decode(payload):
    from garmin_fit_sdk import Decoder, Stream
    # Reject chained/trailing files explicitly: SDK integrity checking is
    # defined on the first FIT header. Do not silently drop other sessions.
    if len(payload) < 14 or payload[0] not in (12, 14):
        raise FitError("invalid_fit_header")
    size = struct.unpack_from("<I", payload, 4)[0]
    if payload[0] + size + 2 != len(payload):
        raise FitError("unsupported_fit_length")
    try:
        if not Decoder(Stream.from_byte_array(bytearray(payload))).check_integrity():
            raise FitError("fit_crc_error")
        messages, errors = Decoder(Stream.from_byte_array(bytearray(payload))).read(
            apply_scale_and_offset=True, convert_datetimes_to_dates=True,
            convert_types_to_strings=True, enable_crc_check=True,
        )
    except FitError:
        raise
    except Exception:
        raise FitError("fit_decode_error") from None
    if errors or not isinstance(messages, dict):
        raise FitError("fit_decode_error")
    if not messages.get("session_mesgs"):
        raise FitError("no_fit_session")
    return messages


def load_payload(store, aid, expected_sha):
    folder = store.activity_dir(aid)
    raw = read_private(folder / "fit-manifest.json", MAX_METADATA_BYTES)
    if sha256(raw) != expected_sha:
        raise FitError("fit_cache_changed")
    manifest = json.loads(raw)
    files = [x for x in manifest["files"] if FIT_NAME.fullmatch(x["name"])]
    if len(files) != 1:
        # Multiple files may be duplicates/segments. Keep raw and do not guess.
        raise FitError("multiple_fit_files")
    entry = files[0]
    payload = read_private(folder / entry["name"], MAX_FIT_BYTES)
    if sha256(payload) != entry["sha256"] or len(payload) != entry["size"]:
        raise FitError("fit_cache_changed")
    return payload


def _insert_messages(db, aid, messages):
    for key, table, columns, normalize in MESSAGE_TYPES:
        rows = messages.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise FitError("unexpected_message_format")
        names = ("activity_id", "seq", *columns)
        placeholders = ",".join("?" for _ in names)
        db.executemany(f"INSERT INTO {table} ({','.join(names)}) VALUES ({placeholders})",
                       ((aid, i, *normalize(row)) for i, row in enumerate(rows, 1)))


def import_fit(store: ActivityStore, *, force=False):
    decoder_version = PARSER_VERSION + "/" + sdk_version()
    counts = Counter({"decoded": 0, "cached": 0, "unavailable": 0, "error": 0})
    reasons = Counter()
    with store.locked():
        base = import_locked(store)
        with connection(store) as db:
            rows = db.execute("SELECT a.activity_id,a.fit_cache_sha,f.cache_sha,f.decoder_version,"
                              "f.status FROM activities a LEFT JOIN fit_imports f USING(activity_id)").fetchall()
            for row in rows:
                aid, cache_sha, previous_sha, previous_version, status = row
                if cache_sha is None:
                    counts["unavailable"] += 1
                    continue
                try:
                    # Check bytes against the manifest even for a cached projection.
                    payload = load_payload(store, aid, cache_sha)
                    if not force and status == "decoded" and cache_sha == previous_sha and decoder_version == previous_version:
                        counts["cached"] += 1
                        continue
                    messages = decode(payload)
                    with db:
                        db.execute("DELETE FROM fit_imports WHERE activity_id=?", (aid,))
                        db.execute("INSERT INTO fit_imports VALUES (?,?,?,?,?)",
                                   (aid, cache_sha, decoder_version, "decoded", None))
                        _insert_messages(db, aid, messages)
                    counts["decoded"] += 1
                except (FitError, PrivateFileError, OSError, KeyError, TypeError, ValueError) as exc:
                    reason = str(exc) if isinstance(exc, FitError) else "local_fit_error"
                    with db:
                        db.execute("DELETE FROM fit_imports WHERE activity_id=?", (aid,))
                        db.execute("INSERT INTO fit_imports VALUES (?,?,?,?,?)",
                                   (aid, cache_sha, decoder_version, "error", reason))
                    counts["error"] += 1
                    reasons[reason] += 1
    return {"status": "partial" if counts["error"] or counts["unavailable"] or base["status"] != "complete"
            else "complete", "counts": dict(counts), "reasons": dict(reasons), "decoder_version": decoder_version}


def fit_status(store):
    with store.locked(), connection(store, create=False) as db:
        return {
            "activities": db.execute("SELECT COUNT(*) FROM activities").fetchone()[0],
            "decoded": db.execute("SELECT COUNT(*) FROM fit_imports WHERE status='decoded'").fetchone()[0],
            "errors": db.execute("SELECT COUNT(*) FROM fit_imports WHERE status='error'").fetchone()[0],
            "pending_or_unavailable": db.execute("SELECT COUNT(*) FROM activities a LEFT JOIN fit_imports f "
                                                 "USING(activity_id) WHERE f.activity_id IS NULL").fetchone()[0],
            **{name: db.execute(f"SELECT COUNT(*) FROM fit_{name}").fetchone()[0]
               for name in ("sessions", "laps", "records", "events")},
            "reasons": dict(db.execute("SELECT reason,COUNT(*) FROM fit_imports WHERE status='error' "
                                       "GROUP BY reason").fetchall()),
        }


def _metrics(row):
    result = dict(row)
    distance, timer = result.get("distance_m"), result.get("timer_s")
    # Timer-based pace, not moving pace. Avoid fabricating it for non-running activities.
    if result.get("category") in ("running_outdoor", "running_treadmill", "running_unspecified") and distance and timer:
        result["timer_pace_s_per_km"] = round(timer * 1000 / distance, 2)
    else:
        result["timer_pace_s_per_km"] = None
    return result


def fit_summary(store, limit):
    with store.locked(), connection(store, create=False) as db:
        return [_metrics(row) for row in db.execute(
            "SELECT a.local_date,a.category,s.* FROM fit_sessions s JOIN activities a USING(activity_id) "
            "WHERE a.activity_id IN (SELECT activity_id FROM fit_imports JOIN activities USING(activity_id) "
            "WHERE status='decoded' ORDER BY local_date DESC,activity_id DESC LIMIT ?) "
            "ORDER BY a.local_date DESC,s.activity_id,s.seq", (limit,))]


def fit_laps(store, aid):
    with store.locked(), connection(store, create=False) as db:
        return [_metrics(row) for row in db.execute(
            "SELECT a.category,l.* FROM fit_laps l JOIN activities a USING(activity_id) "
            "WHERE activity_id=? ORDER BY seq", (aid,))]
