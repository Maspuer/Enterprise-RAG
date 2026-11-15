"""Local weight integrity/safety contracts; all files and model outputs are synthetic."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import prepare_local_models as preparation
from backend.eval.local_acceptance import isolated_environment, validate_inference


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.payload = b"synthetic weights"
        self.spec = {"repo_id": "BAAI/test", "revision": "a" * 40,
                     "files": {"weights.bin": [len(self.payload), "sha256", hashlib.sha256(self.payload).hexdigest()]}}
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text(json.dumps({"endpoint": "https://huggingface.co", "models": {"embedding": self.spec}}))
        self.directory = preparation.model_directory(self.root / "models", self.spec)
        self.file = self.directory / "weights.bin"
        patcher = patch.object(preparation, "MANIFEST", self.manifest)
        patcher.start()
        self.addCleanup(patcher.stop)

    def materialize(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.file.write_bytes(self.payload)

    def test_default_missing_is_read_only_and_never_downloads(self):
        with patch("huggingface_hub.hf_hub_download") as download:
            report = preparation.prepare(self.root / "models")
        download.assert_not_called()
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse((self.root / "models").exists())

    def test_explicit_download_uses_fixed_revision_public_origin_and_no_token(self):
        def download(**kwargs):
            self.assertEqual(kwargs["revision"], "a" * 40)
            self.assertEqual(kwargs["endpoint"], "https://huggingface.co")
            self.assertIs(kwargs["token"], False)
            self.materialize()
        with patch("huggingface_hub.hf_hub_download", side_effect=download) as loader:
            report = preparation.prepare(self.root / "models", download=True)
            self.assertEqual(report["status"], "verified")
            preparation.prepare(self.root / "models", download=True)
            self.assertEqual(loader.call_count, 1)

    def test_corrupt_existing_file_is_not_replaced(self):
        self.materialize()
        self.file.write_bytes(b"x" * len(self.payload))
        with patch("huggingface_hub.hf_hub_download") as download:
            report = preparation.prepare(self.root / "models", download=True)
        download.assert_not_called()
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(self.file.read_bytes(), b"x" * len(self.payload))

    def test_bad_download_and_exception_never_mark_verified_or_leak_message(self):
        def corrupt(**kwargs):
            self.materialize()
            self.file.write_bytes(b"wrong")
        with patch("huggingface_hub.hf_hub_download", side_effect=corrupt):
            self.assertEqual(preparation.prepare(self.root / "models", download=True)["status"], "incomplete")
        self.file.unlink()
        with patch("huggingface_hub.hf_hub_download", side_effect=ConnectionError("secret-token")):
            report = preparation.prepare(self.root / "models", download=True)
        self.assertEqual(report["status"], "incomplete")
        self.assertNotIn("secret-token", json.dumps(report))

    def test_git_blob_hash_and_size_are_verified(self):
        self.materialize()
        expected = [len(self.payload), "git_blob", hashlib.sha1(
            f"blob {len(self.payload)}\0".encode() + self.payload).hexdigest()]
        self.assertEqual(preparation.check_file(self.file, expected)["status"], "verified")
        self.file.write_bytes(self.payload + b"x")
        self.assertEqual(preparation.check_file(self.file, expected)["status"], "mismatch")

    def test_extra_weight_file_is_rejected_before_loading(self):
        self.materialize()
        (self.directory / "model.safetensors").write_bytes(b"unverified alternative")
        with self.assertRaises(ValueError):
            preparation.prepare(self.root / "models")

    def test_reparse_paths_are_rejected(self):
        self.materialize()
        real = Path.lstat
        def lstat(path, *args, **kwargs):
            result = real(path, *args, **kwargs)
            if path == self.directory:
                from types import SimpleNamespace
                return SimpleNamespace(st_mode=result.st_mode, st_file_attributes=0x400)
            return result
        with patch.object(Path, "lstat", lstat), self.assertRaises(ValueError):
            preparation.check_file(self.file, self.spec["files"]["weights.bin"])

    def test_windows_long_path_prefix_handles_drive_and_unc(self):
        with patch.object(preparation.os, "name", "nt"):
            self.assertEqual(preparation.download_directory("D:\\models"), "\\\\?\\D:\\models")
            self.assertEqual(preparation.download_directory("\\\\server\\models"), "\\\\?\\UNC\\server\\models")
            self.assertEqual(preparation.download_directory("\\\\?\\D:\\models"), "\\\\?\\D:\\models")

    def test_report_names_do_not_overwrite_and_cli_incomplete_exits_two(self):
        first = preparation.prepare(self.root / "models")
        second = preparation.prepare(self.root / "models")
        preparation.save_report(first, self.root / "reports")
        preparation.save_report(second, self.root / "reports")
        self.assertEqual(len(list((self.root / "reports").glob("*.json"))), 2)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(preparation.main(["--root", str(self.root / "missing")]), 2)

    def test_inference_rejects_nan_bad_dimensions_norms_and_wrong_rank(self):
        vectors = [[1., 0.], [1., 0.], [0., 1.]]
        self.assertEqual(validate_inference(vectors, [1., -1.])["dimension"], 2)
        for values, scores in [([[float("nan"), 0], *vectors[1:]], [1, -1]),
                               ([[2., 0.], *vectors[1:]], [1, -1]),
                               ([vectors[0], [1.], vectors[2]], [1, -1]),
                               (vectors, [float("inf"), 0]), (vectors, [0, 1]),
                               ([vectors[0], vectors[2], vectors[1]], [1, 0])]:
            with self.subTest(values=values, scores=scores), self.assertRaises(ValueError):
                validate_inference(values, scores)

    def test_isolated_settings_override_production_and_force_offline(self):
        env = isolated_environment(self.root, {"embedding": self.root / "e", "reranker": self.root / "r"}, "abc")
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["TRANSFORMERS_OFFLINE"], "1")
        self.assertEqual(env["COLLECTION_NAME"], "acceptance_abc")
        self.assertTrue(Path(env["PERSIST_DIR"]).is_relative_to(self.root))
        self.assertNotIn("DEEPSEEK_API_KEY", env)

    def test_missing_weights_stops_acceptance_before_models_and_production_config(self):
        code = ("import sys; from backend.eval.local_acceptance import run_acceptance; "
                "r,d=run_acceptance(sys.argv[1],sys.argv[2]); "
                "assert r['failed_stage']=='verify_files'; "
                "assert 'torch' not in sys.modules and 'backend.config' not in sys.modules; "
                "assert not (d/'chroma').exists()")
        child = subprocess.run([sys.executable, "-c", code, str(self.root / "absent"), str(self.root / "runs")],
                               capture_output=True, text=True, timeout=20)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(len(list((self.root / "runs").glob("*/*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
