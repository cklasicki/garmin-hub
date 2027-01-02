"""Local key handling: permissions, symlinks, env precedence and error wording (synthetic key only)."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from garmin_hub import config
from garmin_hub.config import ConfigError, configure, load_key, validate_key

SYNTHETIC_KEY = "SYNTHETIC_TEST_KEY_NOT_REAL"
OTHER_KEY = "SYNTHETIC_TEST_KEY_OTHER"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name) / "home"
        home.mkdir(mode=0o700)
        env = {"HOME": str(home)}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("GARMIN_API_KEY", None)
        self.key_dir = home / ".config" / "garmin-training-data-hub"
        self.key_file = self.key_dir / ".env"

    def write_key(self, content: str, mode: int = 0o600) -> None:
        self.key_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.key_file.write_text(content, encoding="utf-8")
        os.chmod(self.key_file, mode)

    def test_missing_key_gives_generic_message(self):
        with self.assertRaises(ConfigError) as ctx:
            load_key()
        self.assertIn("configure", str(ctx.exception))

    def test_private_key_file_is_read(self):
        self.write_key(f"GARMIN_API_KEY={SYNTHETIC_KEY}\n")
        self.assertEqual(load_key(), SYNTHETIC_KEY)

    def test_group_or_world_readable_key_file_is_refused_without_echo(self):
        for mode in (0o644, 0o640, 0o604):
            with self.subTest(mode=oct(mode)):
                self.write_key(f"GARMIN_API_KEY={SYNTHETIC_KEY}\n", mode=mode)
                with self.assertRaises(ConfigError) as ctx:
                    load_key()
                self.assertNotIn(SYNTHETIC_KEY, str(ctx.exception))

    def test_symlinked_key_file_is_refused(self):
        target = Path(self.tmp.name) / "target.env"
        target.write_text(f"GARMIN_API_KEY={SYNTHETIC_KEY}\n", encoding="utf-8")
        os.chmod(target, 0o600)
        self.key_dir.mkdir(parents=True, mode=0o700)
        self.key_file.symlink_to(target)
        with self.assertRaises(ConfigError):
            load_key()

    def test_key_file_owned_by_another_user_is_refused(self):
        self.write_key(f"GARMIN_API_KEY={SYNTHETIC_KEY}\n")
        with patch("garmin_hub.config.os.getuid", return_value=os.getuid() + 1):
            with self.assertRaises(ConfigError):
                load_key()

    def test_environment_key_takes_precedence_over_file(self):
        self.write_key(f"GARMIN_API_KEY={OTHER_KEY}\n")
        with patch.dict(os.environ, {"GARMIN_API_KEY": f"  {SYNTHETIC_KEY}  "}):
            self.assertEqual(load_key(), SYNTHETIC_KEY)

    def test_invalid_keys_are_rejected_without_echoing_them(self):
        bad_values = ["", "   ", f"{SYNTHETIC_KEY} extra", f"SYNTH\tETIC", "SYNTH\x01KEY", "KLUCZ_Z_ŻÓŁWIEM"]
        for value in bad_values:
            with self.subTest(value=repr(value)):
                with patch.dict(os.environ, {"GARMIN_API_KEY": value}):
                    with self.assertRaises(ConfigError) as ctx:
                        load_key()
                message = str(ctx.exception)
                self.assertNotIn("SYNTH", message)
                if value.strip():
                    self.assertNotIn(value.strip(), message)

    def test_validate_key_strips_outer_whitespace_only(self):
        self.assertEqual(validate_key(f" {SYNTHETIC_KEY}\n"), SYNTHETIC_KEY)
        with self.assertRaises(ConfigError):
            validate_key("SYNTH KEY")

    def test_configure_refuses_without_tty(self):
        with patch.object(config.sys, "stdin") as stdin:
            stdin.isatty.return_value = False
            with self.assertRaises(ConfigError):
                configure()
        self.assertFalse(self.key_file.exists())

    def test_configure_does_not_overwrite_without_replace(self):
        self.write_key(f"GARMIN_API_KEY={OTHER_KEY}\n")
        with self.assertRaises(ConfigError):
            configure()
        self.assertEqual(self.key_file.read_text(encoding="utf-8"), f"GARMIN_API_KEY={OTHER_KEY}\n")

    def test_configure_writes_private_file_and_never_prints_key(self):
        with patch.object(config.sys, "stdin") as stdin, \
             patch.object(config.getpass, "getpass", return_value=SYNTHETIC_KEY), \
             patch("builtins.print") as printed:
            stdin.isatty.return_value = True
            path = configure()
        self.assertEqual(path, self.key_file)
        self.assertEqual(stat.S_IMODE(self.key_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.key_dir.stat().st_mode), 0o700)
        self.assertEqual(load_key(), SYNTHETIC_KEY)
        self.assertNotIn(SYNTHETIC_KEY, " ".join(str(c) for c in printed.call_args_list))


if __name__ == "__main__":
    unittest.main()
