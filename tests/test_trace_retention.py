import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.services.trace_retention import _plain, apply_retention, preview_retention
from backend.services.tracing import write_trace
from scripts.cleanup_traces import main


class TraceRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = 2_000_000_000
        self.cutoff = self.now - 30 * 86400

    def file(self, name, modified=None):
        path = self.root / name
        path.write_text("private trace body", encoding="utf-8")
        os.utime(path, (self.cutoff - 1 if modified is None else modified,) * 2)
        return path

    def plan(self):
        return preview_retention(self.root, now=self.now)

    def test_preview_and_apply_only_expired_published_traces(self):
        write_trace(self.root, "a" * 32, "private trace body")
        old = self.root / ("a" * 32 + ".json")
        os.utime(old, (self.cutoff - 1,) * 2)
        boundary = self.file("b" * 32 + ".json", self.cutoff)
        recent = self.file("c" * 32 + ".json", self.now)
        temporary = self.file("d" * 32 + ".tmp")
        unrelated = self.file("report.json")
        nested = self.root / ("e" * 32 + ".json")
        nested.mkdir()
        (nested / ("f" * 32 + ".json")).write_text("preserve")
        plan = self.plan()
        self.assertTrue(old.exists())
        self.assertEqual(plan.preview()["files"], [old.name])
        self.assertEqual(plan.preview()["candidate_bytes"], old.stat().st_size)
        self.assertNotIn("private trace body", json.dumps(plan.preview()))
        self.assertEqual(apply_retention(plan)["deleted"], [old.name])
        self.assertFalse(old.exists())
        self.assertTrue(all(p.exists() for p in (boundary, recent, temporary, unrelated, nested)))

    def test_changed_missing_and_new_files_are_not_deleted(self):
        changed = self.file("a" * 32 + ".json")
        missing = self.file("b" * 32 + ".json")
        plan = self.plan()
        changed.write_text("changed content")
        missing.unlink()
        new = self.file("c" * 32 + ".json")
        result = apply_retention(plan)
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["skipped"], [changed.name, missing.name])
        self.assertTrue(changed.exists() and new.exists())

    def test_second_cleaner_safely_skips_already_deleted_files(self):
        old = self.file("a" * 32 + ".json")
        first, second = self.plan(), self.plan()
        self.assertEqual(apply_retention(first)["deleted"], [old.name])
        self.assertEqual(apply_retention(second)["skipped"], [old.name])

    def test_per_file_failure_does_not_hide_other_results(self):
        locked = self.file("a" * 32 + ".json")
        other = self.file("b" * 32 + ".json")
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if path == locked:
                raise PermissionError("private error text")
            return original(path, *args, **kwargs)
        with patch.object(Path, "unlink", unlink):
            result = apply_retention(self.plan())
        self.assertEqual(result["deleted"], [other.name])
        self.assertEqual(result["errors"], [{"file": locked.name, "type": "PermissionError"}])
        self.assertTrue(locked.exists())

    def test_invalid_retention_and_missing_directory_do_not_create_files(self):
        for days in (0, -1, float("nan"), float("inf"), True, "30"):
            with self.subTest(days=days), self.assertRaises(ValueError):
                preview_retention(self.root, days)
        missing = self.root / "absent"
        with self.assertRaises(FileNotFoundError):
            preview_retention(missing)
        self.assertFalse(missing.exists())

    def test_link_and_windows_reparse_attributes_are_rejected(self):
        self.assertFalse(_plain(SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)))
        self.assertFalse(_plain(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)))
        old = self.file("a" * 32 + ".json")
        original = Path.lstat
        def reparse(path, *args, **kwargs):
            if path == old:
                return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", reparse):
            self.assertEqual(self.plan().candidates, ())
        plan = self.plan()
        with patch.object(Path, "lstat", reparse):
            self.assertEqual(apply_retention(plan)["skipped"], [old.name])
        self.assertTrue(old.exists())

    def test_directory_replacement_aborts_deletion(self):
        old = self.file("a" * 32 + ".json")
        plan = self.plan()
        original = Path.lstat
        def replaced(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path == plan.root:
                return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev,
                    st_ino=info.st_ino + 1, st_size=info.st_size,
                    st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns)
            return info
        with patch.object(Path, "lstat", replaced), self.assertRaisesRegex(ValueError, "changed"):
            apply_retention(plan)
        self.assertTrue(old.exists())

    def test_cli_defaults_to_preview_and_apply_prints_preview_first(self):
        old = self.file("a" * 32 + ".json", 1)
        cmd = [sys.executable, "-m", "scripts.cleanup_traces", "--directory", str(self.root)]
        preview = subprocess.run(cmd, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(preview.stdout)["candidate_count"], 1)
        self.assertTrue(old.exists())
        applied = subprocess.run(cmd + ["--apply"], capture_output=True, text=True, check=True)
        rows = [json.loads(line) for line in applied.stdout.splitlines()]
        self.assertEqual([row["action"] for row in rows], ["preview", "apply"])
        self.assertEqual(rows[1]["deleted"], [old.name])
        self.assertFalse(old.exists())

    def test_cli_error_exit_codes_and_safe_error_output(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--directory", str(self.root), "--keep-days", "nan"]), 2)
        self.assertEqual(json.loads(output.getvalue())["type"], "ValueError")
        self.file("a" * 32 + ".json", 1)
        output = io.StringIO()
        with patch.object(Path, "unlink", side_effect=PermissionError("private secret")), \
                contextlib.redirect_stdout(output):
            self.assertEqual(main(["--directory", str(self.root), "--apply"]), 1)
        self.assertNotIn("private secret", output.getvalue())


if __name__ == "__main__":
    unittest.main()
