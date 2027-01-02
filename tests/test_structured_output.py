"""Structured outputs (WEB-030): JSON block validation, refs against KONTEKST, schema and template consistency.

Synthetic fixtures only (tests/fixtures/structured_output, tests/fixtures/prompts). No network, no model
calls. HOME is redirected to a temp dir, so nothing touches ~/.config, ~/.cache or ~/.local/share.
"""
import copy
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from garmin_hub.prompts import TEMPLATE_TYPES, load_template
from garmin_hub.private_files import PrivateFileError
from garmin_hub.structured_output import (
    MAX_RESPONSE_CHARS, SchemaError, _check_keywords, collect_refs, extract_json_block, load_schema,
    save_raw_response, validate_response,
)

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures" / "structured_output"
PROMPT_FIXTURES = ROOT / "fixtures" / "prompts"
EXPORT = json.loads((PROMPT_FIXTURES / "context_v2_example.json").read_text(encoding="utf-8"))
VALID_STATUSES = {"valid", "refused", "invalid"}
SECTION_LINE = re.compile(r"^\d+\. (.+?) -> ", re.MULTILINE)
QUOTED_NAME = re.compile(r'"([a-z_]+)"')


def fixture(template_type: str) -> str:
    return (FIXTURES / f"{template_type}_valid.txt").read_text(encoding="utf-8")


def wrap(payload: str) -> str:
    return f"Odpowiedź syntetyczna.\n\n```json\n{payload}\n```\n"


def valid_payload(template_type: str) -> dict:
    text = fixture(template_type)
    block = re.search(r"```json\n(.*?)\n```", text, re.DOTALL).group(1)
    return json.loads(block)


def schema_names(node) -> set[str]:
    """Every property name in a schema, including nested object and array-item properties."""
    names: set[str] = set()
    if isinstance(node, dict):
        for name, child in node.get("properties", {}).items():
            names.add(name)
            names |= schema_names(child)
        if "items" in node:
            names |= schema_names(node["items"])
    return names


def template_format_section(template_type: str) -> str:
    body = load_template(template_type).body
    return body.split("Format odpowiedzi:\n", 1)[1].split("{{CONTEXT_DATA}}", 1)[0]


class StructuredOutputTestCase(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {"HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)


class ValidExampleTests(StructuredOutputTestCase):
    def test_one_valid_example_per_type_passes(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                result = validate_response(fixture(template_type), template_type, EXPORT)
                self.assertEqual(result["status"], "valid", result)
                self.assertIsNone(result["reason"])
                self.assertEqual(result["errors"], [])
                self.assertEqual(result["data"], valid_payload(template_type))

    def test_valid_result_never_carries_raw_text(self):
        result = validate_response(fixture("workout"), "workout", EXPORT)
        self.assertNotIn("```", json.dumps(result))

    def test_every_type_has_a_fixture_file(self):
        for template_type in TEMPLATE_TYPES:
            self.assertTrue((FIXTURES / f"{template_type}_valid.txt").is_file(), template_type)


class NegativeTests(StructuredOutputTestCase):
    def assertInvalid(self, text, template_type, reason_part=None):
        result = validate_response(text, template_type, EXPORT)
        self.assertEqual(result["status"], "invalid", result)
        self.assertIsNone(result["data"])
        self.assertTrue(result["reason"])
        if reason_part:
            self.assertIn(reason_part, result["reason"])
        return result

    def test_no_json_block_is_invalid(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                self.assertInvalid("Same zdania bez bloku JSON.", template_type, "Brak bloku JSON")

    def test_bare_json_without_fence_is_invalid(self):
        payload = json.dumps(valid_payload("review"))
        self.assertInvalid(payload, "review", "Brak bloku JSON")

    def test_two_json_blocks_are_invalid(self):
        text = fixture("plan") + "\n" + fixture("plan")
        self.assertInvalid(text, "plan", "więcej niż jeden blok")

    def test_malformed_json_is_invalid_without_exception(self):
        for payload in ("{", "[1, 2", '{"missing": [],}', "not json at all", ""):
            with self.subTest(payload=payload):
                self.assertInvalid(wrap(payload), "adapt", "nie jest poprawnym JSON")

    def test_nan_and_duplicate_keys_are_rejected(self):
        self.assertInvalid(wrap('{"missing": NaN}'), "progress", "nie jest poprawnym JSON")
        self.assertInvalid(wrap('{"missing": [], "missing": []}'), "progress", "nie jest poprawnym JSON")

    def test_wrong_field_type_is_invalid(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                payload = valid_payload(template_type)
                payload["missing"] = "brak"
                result = validate_response(wrap(json.dumps(payload)), template_type, EXPORT)
                self.assertEqual(result["status"], "invalid")
                self.assertTrue(any("missing" in error for error in result["errors"]), result["errors"])

    def test_nested_wrong_type_and_range_are_invalid(self):
        payload = valid_payload("workout")
        payload["proposal"]["duration_min"] = "40"
        self.assertEqual(validate_response(wrap(json.dumps(payload)), "workout", EXPORT)["status"], "invalid")
        payload["proposal"]["duration_min"] = 9999
        self.assertEqual(validate_response(wrap(json.dumps(payload)), "workout", EXPORT)["status"], "invalid")
        payload["proposal"]["duration_min"] = True  # bool is not an integer in JSON Schema terms
        self.assertEqual(validate_response(wrap(json.dumps(payload)), "workout", EXPORT)["status"], "invalid")

    def test_plan_week_out_of_range_is_invalid(self):
        payload = valid_payload("plan")
        payload["weeks"][0]["week"] = 0
        self.assertInvalid(wrap(json.dumps(payload)), "plan")

    def test_missing_required_field_is_invalid(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                payload = valid_payload(template_type)
                del payload["missing"]
                self.assertInvalid(wrap(json.dumps(payload)), template_type, "schematu")

    def test_unknown_field_is_invalid(self):
        payload = valid_payload("adapt")
        payload["apply_to_plan"] = True
        self.assertInvalid(wrap(json.dumps(payload)), "adapt")

    def test_unknown_refs_are_rejected(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                payload = valid_payload(template_type)
                payload["refs"] = payload["refs"] + ["a9999"]
                self.assertInvalid(wrap(json.dumps(payload)), template_type, "KONTEKST")

    def test_refs_outside_context_are_rejected_even_if_well_formed(self):
        payload = valid_payload("review")
        payload["refs"] = ["p0002"]
        self.assertInvalid(wrap(json.dumps(payload)), "review", "KONTEKST")

    def test_refs_must_be_in_context_not_just_in_the_response_shape(self):
        payload = valid_payload("workout")
        payload["refs"] = ["a0002"]  # exists in the export; must still pass
        self.assertEqual(validate_response(wrap(json.dumps(payload)), "workout", EXPORT)["status"], "valid")
        narrower = copy.deepcopy(EXPORT)
        narrower["activities"] = [narrower["activities"][0]]
        result = validate_response(wrap(json.dumps(payload)), "workout", narrower)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("KONTEKST", result["reason"])
        self.assertNotIn("a0002", collect_refs(narrower))

    def test_refusal_with_reason_is_reported_as_refused(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                payload = {"missing": ["cel zawodów"], "refusal": "Brak celu w danych; nie proponuję planu.",
                           "refs": []}
                for name in ("proposal", "weeks", "rationale", "risks", "summary", "observations", "questions",
                             "dimensions", "changes", "not_assessable", "signals"):
                    if name in load_schema(template_type)["properties"]:
                        payload[name] = None
                result = validate_response(wrap(json.dumps(payload)), template_type, EXPORT)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["reason"], "Brak celu w danych; nie proponuję planu.")
                self.assertEqual(result["errors"], [])

    def test_refusal_without_reason_is_invalid(self):
        payload = valid_payload("workout")
        payload["refusal"] = ""
        self.assertInvalid(wrap(json.dumps(payload)), "workout")
        payload["refusal"] = 1
        self.assertInvalid(wrap(json.dumps(payload)), "workout")

    def test_null_content_without_refusal_is_invalid(self):
        payload = valid_payload("progress")
        payload["changes"] = None
        self.assertInvalid(wrap(json.dumps(payload)), "progress", "Brak treści bez odmowy: changes")

    def test_refused_response_still_checks_refs(self):
        payload = {"missing": [], "refusal": "Brak danych.", "refs": ["z9999"]}
        for name in ("proposal", "rationale", "risks"):
            payload[name] = None
        self.assertInvalid(wrap(json.dumps(payload)), "workout", "KONTEKST")

    def test_oversized_or_non_text_input_is_invalid(self):
        self.assertInvalid("x" * (MAX_RESPONSE_CHARS + 1), "review", "zbyt długa")
        self.assertInvalid(None, "review", "nie jest tekstem")

    def test_deep_nesting_does_not_raise(self):
        text = wrap("[" * 5000 + "]" * 5000)
        self.assertInvalid(text, "adapt")

    def test_validator_never_raises_for_hostile_inputs(self):
        samples = [None, 0, [], {}, "```json\n```", wrap("null"), wrap("[]"), wrap('"text"'), wrap("1e999"),
                   wrap('{"refs": 5}'), "```json\n{\n```\n```json\n{}\n```"]
        for template_type in TEMPLATE_TYPES:
            for sample in samples:
                with self.subTest(type=template_type, sample=sample):
                    result = validate_response(sample, template_type, EXPORT)
                    self.assertIn(result["status"], VALID_STATUSES)


class ExportRefTests(StructuredOutputTestCase):
    def test_collect_refs_finds_nested_refs_only(self):
        self.assertEqual(collect_refs(EXPORT), {"a0001", "a0002", "p0001"})
        self.assertEqual(collect_refs({"ref": 5, "x": [{"ref": "a0009"}]}), {"a0009"})

    def test_text_outside_json_cannot_add_refs(self):
        text = "Odwołuję się do a0009 w tekście.\n" + fixture("workout")
        result = validate_response(text, "workout", EXPORT)
        self.assertEqual(result["status"], "valid")
        self.assertNotIn("a0009", result["data"]["refs"])


class ParserTests(StructuredOutputTestCase):
    def test_extract_returns_parsed_object(self):
        parsed, problem = extract_json_block(fixture("plan"))
        self.assertIsNone(problem)
        self.assertEqual(parsed["refs"], ["p0001"])

    def test_parser_writes_nothing_and_leaves_input_untouched(self):
        before = sorted(os.listdir(self.temp.name))
        text = fixture("adapt")
        validate_response(text, "adapt", EXPORT)
        self.assertEqual(sorted(os.listdir(self.temp.name)), before)
        self.assertEqual(text, fixture("adapt"))

    def test_unknown_template_type_raises_schema_error_not_response_error(self):
        with self.assertRaises(SchemaError):
            validate_response(fixture("workout"), "send", EXPORT)

    def test_unsupported_schema_keyword_is_rejected(self):
        with self.assertRaises(SchemaError):
            _check_keywords({"type": "object", "if": {}}, "root")
        for template_type in TEMPLATE_TYPES:
            load_schema(template_type)

    def test_raw_response_copy_is_private_600_in_700_dir(self):
        target = Path(self.temp.name) / "raw" / "review-invalid.txt"
        save_raw_response(target, fixture("review"))
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
        self.assertEqual(target.read_text(encoding="utf-8"), fixture("review"))

    def test_raw_response_refuses_non_private_directory(self):
        loose = Path(self.temp.name) / "loose"
        loose.mkdir(mode=0o755)
        os.chmod(loose, 0o755)
        with self.assertRaises(PrivateFileError):
            save_raw_response(loose / "raw.txt", "x")
        self.assertFalse((loose / "raw.txt").exists())


class SchemaTemplateConsistencyTests(unittest.TestCase):
    def test_schema_version_matches_template_version(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                schema = load_schema(template_type)
                self.assertEqual(schema["x-template-version"], load_template(template_type).version)
                self.assertEqual(schema["x-prompt-type"], template_type)

    def test_format_section_lists_the_schema_sections_in_order(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                schema = load_schema(template_type)
                expected = [spec["x-section"] for spec in schema["properties"].values() if "x-section" in spec]
                listed = SECTION_LINE.findall(template_format_section(template_type))
                self.assertEqual(listed, expected)

    def test_format_section_quotes_exactly_the_schema_field_names(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                schema = load_schema(template_type)
                quoted = set(QUOTED_NAME.findall(template_format_section(template_type)))
                self.assertEqual(quoted, schema_names(schema))

    def test_common_fields_are_present_in_every_schema(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                schema = load_schema(template_type)
                for name in ("missing", "refusal", "refs"):
                    self.assertIn(name, schema["required"])
                    self.assertIn(name, schema["properties"])
                self.assertFalse(schema["additionalProperties"])

    def test_content_fields_are_the_sections_after_braki(self):
        for template_type in TEMPLATE_TYPES:
            with self.subTest(type=template_type):
                schema = load_schema(template_type)
                titles = [spec["x-section"] for spec in schema["properties"].values() if "x-section" in spec]
                self.assertEqual(titles[0], "Braki danych")
                content = [name for name, spec in schema["properties"].items() if spec.get("x-content")]
                self.assertEqual(len(content), len(titles) - 1)


if __name__ == "__main__":
    unittest.main()
