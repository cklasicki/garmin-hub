"""Operational log: private permissions, UTC format and rotation keep owner-only files (temp dirs only)."""
from __future__ import annotations

import logging
import stat
import tempfile
import unittest
from pathlib import Path

from garmin_hub.safe_logging import operational_logger


class OperationalLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log_dir = Path(self.tmp.name) / "state"
        self.log_path = self.log_dir / "client.log"

    def close(self, logger: logging.Logger) -> None:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)

    def test_log_directory_and_file_are_private(self):
        logger = operational_logger(self.log_path)
        self.addCleanup(self.close, logger)
        logger.info("operation finished code=ok")
        self.close(logger)
        self.assertEqual(stat.S_IMODE(self.log_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.log_path.stat().st_mode), 0o600)
        line = self.log_path.read_text(encoding="utf-8").strip()
        self.assertRegex(line, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}Z INFO operation finished code=ok$")

    def test_rotated_files_keep_owner_only_permissions(self):
        logger = operational_logger(self.log_path)
        self.addCleanup(self.close, logger)
        message = "operation finished code=ok " + "x" * 200
        for _ in range(2000):
            logger.info(message)
        self.close(logger)
        rotated = sorted(self.log_dir.glob("client.log*"))
        self.assertGreaterEqual(len(rotated), 2)
        self.assertLessEqual(len(rotated), 3)
        for path in rotated:
            with self.subTest(path=path.name):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_loose_existing_log_is_refused(self):
        self.log_dir.mkdir(mode=0o700)
        self.log_path.write_text("old\n", encoding="utf-8")
        self.log_path.chmod(0o644)
        from garmin_hub.private_files import PrivateFileError
        with self.assertRaises(PrivateFileError):
            operational_logger(self.log_path)
        self.assertEqual(self.log_path.read_text(encoding="utf-8"), "old\n")


if __name__ == "__main__":
    unittest.main()
