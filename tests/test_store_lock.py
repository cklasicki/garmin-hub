import fcntl
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from garmin_hub import activity_store
from garmin_hub.activity_store import ActivityStore
from garmin_hub.private_files import PrivateFileError


class StoreLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "data"
        self.store = ActivityStore(self.root)
        self.store.prepare()

    def tearDown(self):
        self._tmp.cleanup()

    def test_parallel_readers_in_one_process_do_not_fail(self):
        errors = []

        def read():
            try:
                for _ in range(5):
                    with self.store.locked():
                        time.sleep(0.01)
            except PrivateFileError as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=read) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])

    def test_nested_lock_in_same_thread_fails_fast(self):
        started = time.monotonic()
        with self.store.locked():
            with self.assertRaises(PrivateFileError):
                with self.store.locked():
                    pass
        self.assertLess(time.monotonic() - started, 2.0)

    def test_lock_held_by_another_process_fails_after_wait(self):
        lock_path = self.root / "sync.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with mock.patch.object(activity_store, "LOCK_WAIT_S", 0.3):
                started = time.monotonic()
                with self.assertRaises(PrivateFileError):
                    with self.store.locked():
                        pass
                self.assertGreaterEqual(time.monotonic() - started, 0.3)
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
