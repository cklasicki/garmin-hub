"""Validation of the text response of a prompt-template model call (WEB-030).

The model answers in plain text. The answer must contain exactly one fenced ```json block, which
is checked against garmin_hub/prompt_schemas/<type>.schema.json and against the ID set of the
KONTEKST block. This module never calls a model, never writes to the plan and never raises for a
bad response: every outcome is returned as a result dict with status valid, refused or invalid.

Validator: a small explicit checker for the JSON Schema subset listed in SUPPORTED_KEYWORDS.
The project has no runtime dependencies, so no validator package is added. Schema files are
still plain JSON Schema 2020-12 documents; unsupported keywords are rejected at load time.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

from .prompts import TEMPLATE_TYPES
from .private_files import atomic_private_write

SCHEMA_DIR = Path(__file__).resolve().parent / "prompt_schemas"
MAX_RESPONSE_CHARS = 200_000
MAX_ERRORS = 20
JSON_BLOCK = re.compile(r"```json[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.DOTALL)
SUPPORTED_KEYWORDS = frozenset({
    "$schema", "$id", "title", "description", "type", "properties", "required", "additionalProperties",
    "items", "enum", "const", "minLength", "maxLength", "minItems", "maxItems", "uniqueItems",
    "minimum", "maximum", "pattern",
    # Project annotations: section title in the template, content marker, template version, type.
    "x-section", "x-content", "x-template-version", "x-prompt-type",
})
TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


class SchemaError(Exception):
    """A schema file is missing, malformed or uses an unsupported keyword (a programming error)."""


def _check_keywords(node, where: str) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in SUPPORTED_KEYWORDS and not key.startswith("x-"):
                raise SchemaError(f"Nieobsługiwane słowo kluczowe {key} w {where}.")
            if key == "properties":
                for name, child in value.items():
                    _check_keywords(child, f"{where}.{name}")
            elif key == "items":
                _check_keywords(value, f"{where}[]")
            elif key == "additionalProperties" and not isinstance(value, bool):
                raise SchemaError(f"additionalProperties w {where} musi być true albo false.")
    elif isinstance(node, list):
        for child in node:
            _check_keywords(child, where)


def load_schema(template_type: str) -> dict:
    if template_type not in TEMPLATE_TYPES:
        raise SchemaError("Nieznany typ promptu.")
    try:
        schema = json.loads((SCHEMA_DIR / f"{template_type}.schema.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SchemaError(f"Brak lub błędny schemat dla {template_type}.") from error
    if schema.get("x-prompt-type") != template_type or schema.get("type") != "object":
        raise SchemaError(f"Schemat {template_type} ma złe metadane.")
    _check_keywords(schema, template_type)
    return schema


def _json_type_ok(value, names) -> bool:
    names = [names] if isinstance(names, str) else list(names)
    return any(TYPE_CHECKS[name](value) for name in names)


def validate_instance(value, schema: dict, path: str = "$") -> list[str]:
    """Returns a list of human-readable errors; an empty list means the value conforms."""
    errors: list[str] = []
    if "type" in schema and not _json_type_ok(value, schema["type"]):
        return [f"{path}: zły typ wartości"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: wartość inna niż dozwolona")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: wartość spoza listy dozwolonych")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: tekst za krótki")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: tekst za długi")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            errors.append(f"{path}: niedozwolony format")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: wartość poniżej minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: wartość powyżej maksimum")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: za mało elementów")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: za dużo elementów")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            errors.append(f"{path}: powtarzające się elementy")
        if "items" in schema:
            for index, item in enumerate(value):
                errors.extend(validate_instance(item, schema["items"], f"{path}[{index}]"))
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{path}.{name}: pole wymagane")
        if schema.get("additionalProperties") is False:
            for name in value:
                if name not in properties:
                    errors.append(f"{path}.{name}: pole nieznane schematowi")
        for name, child in properties.items():
            if name in value:
                errors.extend(validate_instance(value[name], child, f"{path}.{name}"))
    return errors[:MAX_ERRORS]


def _reject_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(name):
    raise ValueError(f"niedozwolona stała JSON {name}")


def extract_json_block(text: str) -> tuple[object | None, str | None]:
    """Returns (parsed, None) or (None, reason). Exactly one ```json block is accepted."""
    if not isinstance(text, str):
        return None, "Odpowiedź nie jest tekstem."
    if len(text) > MAX_RESPONSE_CHARS:
        return None, "Odpowiedź jest zbyt długa."
    blocks = JSON_BLOCK.findall(text)
    if not blocks:
        return None, "Brak bloku JSON w odpowiedzi."
    if len(blocks) > 1:
        return None, "Odpowiedź zawiera więcej niż jeden blok JSON."
    try:
        parsed = json.loads(blocks[0], object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return None, "Blok JSON nie jest poprawnym JSON-em."
    return parsed, None


def collect_refs(export) -> set[str]:
    """All ref values of the KONTEKST export (the only IDs a response may cite)."""
    found: set[str] = set()
    if isinstance(export, dict):
        for key, value in export.items():
            if key == "ref" and isinstance(value, str):
                found.add(value)
            else:
                found |= collect_refs(value)
    elif isinstance(export, list):
        for item in export:
            found |= collect_refs(item)
    return found


def _result(template_type: str, status: str, reason: str | None = None, errors=(), data=None) -> dict:
    return {"type": template_type, "status": status, "reason": reason, "errors": list(errors), "data": data}


def validate_response(text: str, template_type: str, export: dict) -> dict:
    """Validates a model text response. Returns a result dict; never writes anything.

    status: "valid" (data set), "refused" (reason set, data set, content fields may be null),
    or "invalid" (reason set, data None).
    """
    schema = load_schema(template_type)
    parsed, problem = extract_json_block(text)
    if problem is not None:
        return _result(template_type, "invalid", problem)
    errors = validate_instance(parsed, schema)
    if errors:
        return _result(template_type, "invalid", "Odpowiedź nie przechodzi walidacji schematu.", errors)
    allowed = collect_refs(export)
    unknown = sorted(ref for ref in parsed["refs"] if ref not in allowed)
    if unknown:
        shown = ", ".join(item[:20] for item in unknown[:5])
        return _result(template_type, "invalid", f"Odwołania spoza bloku KONTEKST: {shown}.")
    content = [name for name, spec in schema["properties"].items() if spec.get("x-content")]
    if parsed["refusal"] is not None:
        return _result(template_type, "refused", parsed["refusal"], data=parsed)
    empty = [name for name in content if parsed[name] is None]
    if empty:
        return _result(template_type, "invalid", f"Brak treści bez odmowy: {', '.join(empty)}.")
    return _result(template_type, "valid", data=parsed)


def save_raw_response(path: str | Path, text: str) -> None:
    """Optional debug copy of a raw response: private 600 file inside a private 700 directory only."""
    atomic_private_write(Path(path), text)
