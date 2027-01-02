"""Versioned prompt templates rendered offline from the training context v2 export.

Templates are tracked files in garmin_hub/prompt_templates (header: type and integer version;
the body hash is pinned in versions.json). Nothing here calls a model. Only the rendered prompt
text is written, through the private write helper (600 in 700).

Context and notes are inserted as data blocks: JSON with <, > and & escaped, so no delimiter
sequence can occur inside the data. Placeholders are substituted in a single pass, so inserted
text is never scanned again and cannot change the template structure.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
import re

from .activity_store import ActivityStore, read_private
from .context_schema_v2 import EXPORT_NAME_V2, SCHEMA_VERSION_V2, validate_context_v2
from .database import DB_NAME, connection
from .private_files import atomic_private_write

TEMPLATE_DIR = Path(__file__).resolve().parent / "prompt_templates"
TEMPLATE_TYPES = ("workout", "review", "plan", "progress", "adapt")
PLACEHOLDERS = ("CONTEXT_DATA", "NOTES_DATA")
HEADER = re.compile(r"garmin-hub-prompt type=(?P<type>[a-z]+) version=(?P<version>[1-9][0-9]*)")
PLACEHOLDER_TOKEN = re.compile(r"\{\{([A-Z_]+)\}\}")
MAX_READ_BYTES = 16 * 1024 * 1024
MAX_NOTES = 20
MAX_NOTE_CHARS = 500
MAX_NOTES_TOTAL_CHARS = 8000
MAX_MISSING = 200
MISSING_STATUSES = frozenset({"missing", "not_entered", "unconfigured"})


class PromptError(Exception):
    """Template or render input is invalid; the message is safe to show locally."""


class Template:
    __slots__ = ("type", "version", "sha256", "body")

    def __init__(self, type_: str, version: int, body: str):
        self.type = type_
        self.version = version
        self.body = body
        self.sha256 = body_sha256(body)


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n")


def body_sha256(body: str) -> str:
    return hashlib.sha256(_normalize(body).encode("utf-8")).hexdigest()


def parse_template(text: str, expected_type: str) -> Template:
    first, newline, body = _normalize(text).partition("\n")
    match = HEADER.fullmatch(first.strip())
    if not newline or match is None or match["type"] != expected_type:
        raise PromptError(f"Nieprawidłowy nagłówek szablonu: {expected_type}.")
    tokens = set(PLACEHOLDER_TOKEN.findall(body))
    if tokens != set(PLACEHOLDERS):
        raise PromptError(f"Szablon {expected_type} musi zawierać dokładnie placeholdery danych.")
    return Template(expected_type, int(match["version"]), body)


def load_template(template_type: str) -> Template:
    if template_type not in TEMPLATE_TYPES:
        raise PromptError("Nieznany typ promptu.")
    text = (TEMPLATE_DIR / f"{template_type}.txt").read_text(encoding="utf-8")
    return parse_template(text, template_type)


def load_locked_versions() -> dict:
    return json.loads((TEMPLATE_DIR / "versions.json").read_text(encoding="utf-8"))


def verify_template(template: Template, locked: dict) -> None:
    """A body change needs a version bump, and the bump must be recorded in versions.json."""
    entry = locked.get(template.type)
    if entry is None:
        raise PromptError(f"Brak wpisu wersji dla szablonu {template.type} w versions.json.")
    if template.version < entry["version"]:
        raise PromptError(f"Wersja szablonu {template.type} została obniżona.")
    if template.version == entry["version"]:
        if template.sha256 != entry["sha256"]:
            raise PromptError(f"Zmieniono treść szablonu {template.type} bez podbicia wersji.")
        return
    raise PromptError(f"Podbito wersję szablonu {template.type}, ale versions.json nie został zaktualizowany.")


def list_templates() -> list[dict]:
    locked = load_locked_versions()
    result = []
    for template_type in TEMPLATE_TYPES:
        template = load_template(template_type)
        verify_template(template, locked)
        result.append({"type": template_type, "version": template.version, "sha256": template.sha256})
    return result


def _json_block(name: str, value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    # JSON allows these escapes in strings only, so escaping them cannot change structure.
    payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<<<BEGIN_DATA {name}>>>\n{payload}\n<<<END_DATA {name}>>>"


def missing_fields(value, path: str = "") -> list[str]:
    """Paths of null values and explicit missing/not-entered/unconfigured statuses."""
    found: list[str] = []
    if isinstance(value, dict):
        if value.get("status") in MISSING_STATUSES:
            found.append(path or "root")
        for key, item in value.items():
            child = f"{path}.{key}" if path else key
            if item is None:
                found.append(child)
            elif isinstance(item, (dict, list)):
                found.extend(missing_fields(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            label = item.get("ref") if isinstance(item, dict) and isinstance(item.get("ref"), str) else str(index)
            found.extend(missing_fields(item, f"{path}[{label}]"))
    return found


def select_notes(notes: list[dict]) -> tuple[list[dict], int, int]:
    """Applies count and length limits. Returns (selected, omitted_count, truncated_count)."""
    selected, omitted, truncated, used = [], 0, 0, 0
    for note in notes:
        text = note["text"].strip()
        was_cut = len(text) > MAX_NOTE_CHARS
        text = text[:MAX_NOTE_CHARS]
        if len(selected) >= MAX_NOTES or used + len(text) > MAX_NOTES_TOTAL_CHARS:
            omitted += 1
            continue
        used += len(text)
        truncated += was_cut
        selected.append({"date": note["date"], "source": note["source"], "text": text, "truncated": was_cut})
    return selected, omitted, truncated


def render_prompt(template: Template, export: dict, notes: list[dict]) -> tuple[str, dict]:
    if export.get("schema_version") != SCHEMA_VERSION_V2:
        raise PromptError("Render wymaga eksportu training-context v2.")
    selected, omitted, truncated = select_notes(notes)
    missing = missing_fields(export)
    context = {"missing": {"count": len(missing), "fields": missing[:MAX_MISSING]}, "export": export}
    notes_payload = {"count": len(selected), "omitted": omitted, "items": selected}
    blocks = {"CONTEXT_DATA": _json_block("context", context), "NOTES_DATA": _json_block("notes", notes_payload)}
    # Single pass over the template: inserted data is never scanned for placeholders.
    text = PLACEHOLDER_TOKEN.sub(lambda m: blocks[m.group(1)], template.body)
    meta = {
        "type": template.type,
        "template_version": template.version,
        "template_sha256": template.sha256,
        "export_schema_version": SCHEMA_VERSION_V2,
        "period": export["period"],
        "prompt_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "chars": len(text),
        "missing_count": len(missing),
        "notes_included": len(selected),
        "notes_omitted": omitted,
        "notes_truncated": truncated,
    }
    return text, meta


def load_notes(store: ActivityStore, start: date, end: date) -> list[dict]:
    """Free-text notes from feedback and planned workouts inside the window. Read-only.

    Without a local database there are no notes; the render then states zero notes explicitly.
    """
    if not (store.root / DB_NAME).exists():
        return []
    with store.locked():
        with connection(store, create=False) as db:
            rows = db.execute(
                "SELECT local_date, 'feedback' AS source, notes FROM training_feedback "
                "WHERE notes<>'' AND local_date BETWEEN ? AND ? "
                "UNION ALL "
                "SELECT local_date, 'planned_workout' AS source, notes FROM planned_workouts "
                "WHERE notes<>'' AND local_date BETWEEN ? AND ? "
                "ORDER BY local_date DESC, source",
                (start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat())).fetchall()
    return [{"date": row[0], "source": row[1], "text": row[2]} for row in rows]


def load_saved_export(store: ActivityStore) -> dict:
    with store.locked():
        path = store.root / "exports" / EXPORT_NAME_V2
        try:
            raw = read_private(path, MAX_READ_BYTES)
        except FileNotFoundError:
            raise PromptError("Brak zapisanego eksportu v2. Najpierw uruchom: garmin-hub export chatgpt") from None
        text = raw.decode("utf-8")
        data = json.loads(text)
        validate_context_v2(data, len(text))
        return data


def render_saved(store: ActivityStore, template_type: str, out: str | Path | None = None) -> dict:
    """Renders the saved v2 export and writes the prompt text to a private file."""
    template = load_template(template_type)
    verify_template(template, load_locked_versions())
    export = load_saved_export(store)
    start = date.fromisoformat(export["period"]["from"])
    end = date.fromisoformat(export["period"]["through"])
    text, meta = render_prompt(template, export, load_notes(store, start, end))
    path = Path(out) if out is not None else store.root / "prompts" / f"{template_type}.txt"
    atomic_private_write(path, text)
    return {**meta, "path": str(path), "bytes": len(text.encode("utf-8"))}
