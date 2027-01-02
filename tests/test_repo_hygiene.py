"""Tracked files must never contain real local data or credentials (checks only git-tracked content)."""
from __future__ import annotations

import fnmatch
import re
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
THIS_FILE = "tests/test_repo_hygiene.py"

FORBIDDEN_PATTERNS = (
    "*.fit", "*.sqlite", "*.sqlite3", "*.db", "*.log", "*.log.*", "*.sqlite-*", "*.sqlite3-*",
    "access-token.json", "access-token.lock", "training-context.json", "classification.json",
    "*.env", ".env.*", "*:Zone.Identifier",
)
FORBIDDEN_DIRS = ("data/", "reports/", "exports/", "backups/", "activities/", "logs/")
ALLOWED_FILES = {".env.example"}
PLACEHOLDER_VALUES = {"", "SYNTHETIC_TEST_KEY_NOT_REAL"}

KEY_ASSIGNMENT = re.compile(r"GARMIN_API_KEY\s*=\s*([^\s\"'#]*)")
JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
SECRET_NEAR_KEYWORD = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|secret|password)[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9+/_-]{32,}={0,2})")
BINARY_OR_GENERATED = ("package-lock.json",)


def tracked_files() -> list[str] | None:
    try:
        result = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True,
                                check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return [name for name in result.stdout.decode("utf-8", "replace").split("\0") if name]


def forbidden_path(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    if base in ALLOWED_FILES:
        return False
    if any(fnmatch.fnmatch(base, pattern) for pattern in FORBIDDEN_PATTERNS):
        return True
    return any(name.startswith(prefix) or ("/" + prefix) in ("/" + name) for prefix in FORBIDDEN_DIRS)


def content_findings(name: str, text: str) -> list[str]:
    findings = []
    for match in KEY_ASSIGNMENT.finditer(text):
        value = match.group(1)
        if value not in PLACEHOLDER_VALUES and not value.startswith(("SYNTHETIC_", "{")):  # "{" = f-string template
            findings.append("GARMIN_API_KEY assignment with a non-placeholder value")
    # Tests may use JWT-shaped fixtures, but only when they carry the explicit SYNTHETIC_ marker.
    if any("SYNTHETIC_" not in match.group(0) for match in JWT.finditer(text)):
        findings.append("JWT-shaped token")
    for match in SECRET_NEAR_KEYWORD.finditer(text):
        if "SYNTH" not in match.group(2).upper() and "SENTINEL" not in match.group(2).upper():
            findings.append("long value next to a secret keyword")
    return findings


@unittest.skipIf(tracked_files() is None, "git metadata is not available (for example in a source archive)")
class RepositoryHygieneTests(unittest.TestCase):
    def setUp(self):
        self.files = tracked_files()

    def test_no_private_data_file_types_or_directories_are_tracked(self):
        offenders = [name for name in self.files if forbidden_path(name)]
        self.assertEqual(offenders, [], "private data files must stay outside the repository")

    def test_tracked_text_contains_no_credentials_or_tokens(self):
        problems = {}
        for name in self.files:
            if name == THIS_FILE or name.rsplit("/", 1)[-1] in BINARY_OR_GENERATED:
                continue
            path = REPO / name
            if not path.is_file():
                continue
            data = path.read_bytes()
            if b"\0" in data:
                continue
            found = content_findings(name, data.decode("utf-8", "replace"))
            if found:
                problems[name] = sorted(set(found))
        self.assertEqual(problems, {})

    def test_prompt_fixtures_are_synthetic_only(self):
        fixtures = [name for name in self.files if name.startswith("tests/fixtures/prompts/")]
        self.assertTrue(fixtures, "prompt fixtures must be tracked")
        for name in fixtures:
            text = (REPO / name).read_text(encoding="utf-8")
            dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
            self.assertTrue(all(d.startswith(("2000-", "1999-12-")) for d in dates), name)
            self.assertIsNone(re.search(r"\b\d{7,}\b", text), name)
            self.assertIsNone(re.search(r"(?i)latitude|longitude|polyline|activityid", text), name)

    def test_scanner_detects_planted_synthetic_examples(self):
        self.assertTrue(content_findings("x", "GARMIN_API_KEY=abc123realish"))
        self.assertTrue(content_findings("x", "token = eyJSYNTHETIC1.eyJSYNTHETIC2.SYNTHETICSIG"))
        self.assertTrue(content_findings("x", "api_key: " + "A" * 40))
        self.assertFalse(content_findings("x", "GARMIN_API_KEY=SYNTHETIC_TEST_KEY_NOT_REAL"))
        self.assertFalse(content_findings("x", "GARMIN_API_KEY="))
        self.assertFalse(content_findings("x", "GARMIN_API_KEY=SYNTHETIC_TEST_KEY_OTHER"))
        self.assertFalse(content_findings("x", "t = eyJSYNTHETICHEADER.eyJSYNTHETICPAYLOAD.SYNTHETIC_SIGNATURE_NOT_REAL"))
        self.assertTrue(forbidden_path("data/training.sqlite3"))
        self.assertTrue(forbidden_path("frontend/reports/a.json"))
        self.assertFalse(forbidden_path(".env.example"))


if __name__ == "__main__":
    unittest.main()
