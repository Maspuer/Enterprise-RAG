import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from backend.eval.paired import select_cases, verify_acceptance, require_snapshot, evaluate_pair


class PairedPreflightTests(unittest.TestCase):
    def test_selection_preserves_whole_multiturn_cases_and_original_mapping(self):
        dataset = [{"question": "unused"}, {"turns": [{"question": "first"}, {"question": "followup"}]}]
        review = {"turns": [{"case_index": 1, "turn_index": i, "status": "source_checked"} for i in range(2)]}
        selected, mapping = select_cases(dataset, review, (1,))
        self.assertEqual(selected, [dataset[1]])
        self.assertEqual([row["original_case_index"] for row in mapping], [1, 1])
        self.assertEqual([row["turn_index"] for row in mapping], [0, 1])
        self.assertEqual([row["subset_case_index"] for row in mapping], [0, 0])

    def test_selection_rejects_partial_review_pending_and_invalid_indices(self):
        dataset = [{"turns": [{"question": "first"}, {"question": "next"}]}]
        for review in ({"turns": []}, {"turns": [{"case_index": 0, "turn_index": 0, "status": "source_checked"}]},
                       {"turns": [{"case_index": 0, "turn_index": i, "status": "needs_business_review"} for i in range(2)]}):
            with self.assertRaises(ValueError):
                select_cases(dataset, review, (0,))
        for indices in ((), (0, 0), (-1,), (2,), (True,)):
            with self.assertRaises(ValueError):
                select_cases(dataset, {"turns": []}, indices)

    def test_acceptance_rejects_changed_weights_sources_and_wrong_directory(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            run_id = "a" * 32
            index_dir = root / run_id / "chroma"
            index_dir.mkdir(parents=True)
            (index_dir / "chroma.sqlite3").write_bytes(b"synthetic")
            (root / "source.pdf").write_bytes(b"source")
            files = {"status": "verified", "manifest_sha256": "b" * 64, "models": {"embedding": {"hash": "c"}}}
            record = {"kind": "local_model_acceptance", "run_id": run_id, "status": "passed",
                      "inference": {"status": "passed"}, "model_files": copy.deepcopy(files),
                      "inputs": [{"name": "source.pdf", "sha256": hashlib.sha256(b"source").hexdigest()}],
                      "index": {"status": "passed", "reopened_in_separate_process": True, "collection": "acceptance_" + run_id}}
            self.assertEqual(verify_acceptance(record, index_dir, files, root), index_dir)
            for change in ({"status": "incomplete"}, {"models": {}}, {"manifest_sha256": "d" * 64}):
                with self.assertRaises(ValueError):
                    verify_acceptance(record, index_dir, {**files, **change}, root)
            with self.assertRaises(ValueError):
                verify_acceptance(record, root / "production", files, root)
            (root / "source.pdf").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                verify_acceptance(record, index_dir, files, root)
            record["inputs"][0]["name"] = "../source.pdf"
            with self.assertRaises(ValueError):
                verify_acceptance(record, index_dir, files, root)

    def test_snapshot_requires_actual_ready_versioned_hash_and_count(self):
        snapshot = {"status": "ready", "versioned": True, "sha256": "a" * 64, "chunk_count": 39}
        require_snapshot(snapshot, snapshot)
        for change in ({"status": "missing"}, {"versioned": False}, {"sha256": "b" * 64}, {"chunk_count": 38}):
            with self.assertRaises(ValueError):
                require_snapshot({**snapshot, **change}, snapshot)

    def test_missing_acceptance_cli_records_failure_without_loading_models_or_config(self):
        with tempfile.TemporaryDirectory() as root:
            code = ("import sys; from backend.eval.paired import main; "
                    "assert main(['--model-root',sys.argv[1], '--acceptance-report',sys.argv[1]+'/absent.json',"
                    "'--index-dir',sys.argv[1]+'/absent', '--output-root',sys.argv[1]+'/runs'])==2; "
                    "assert 'torch' not in sys.modules and 'backend.config' not in sys.modules")
            child = subprocess.run([sys.executable, "-c", code, root], capture_output=True, text=True, timeout=20)
            self.assertEqual(child.returncode, 0, child.stderr)
            reports = list((Path(root) / "runs").glob("*/*.json"))
            self.assertEqual(len(reports), 1)
            self.assertEqual(json.loads(reports[0].read_bytes())["status"], "failed")


class PairedExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_modes_use_identical_dataset_no_judge_and_guards(self):
        runner = AsyncMock(side_effect=[{"mode": mode, "run_id": mode, "details": [{"status": "answered"}]}
                                       for mode in ("classic", "agentic")])
        verify = Mock()
        comparator = Mock(return_value={"comparable": True})
        result = await evaluate_pair("subset.json", "isolated", verify, runner=runner, comparator=comparator)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(verify.call_count, 4)
        self.assertEqual([call.kwargs["mode"] for call in runner.call_args_list], ["classic", "agentic"])
        for call in runner.call_args_list:
            self.assertEqual(call.args, ("subset.json",))
            self.assertEqual(call.kwargs["report_dir"], "isolated")
            self.assertIs(call.kwargs["judge"], False)

    async def test_changed_assets_stop_before_next_mode_or_comparison(self):
        runner = AsyncMock(return_value={"mode": "classic", "run_id": "one", "details": []})
        comparator = Mock()
        with self.assertRaises(ValueError):
            await evaluate_pair("subset", "out", Mock(side_effect=[None, ValueError("changed")]),
                                runner=runner, comparator=comparator)
        self.assertEqual(runner.await_count, 1)
        comparator.assert_not_called()

    async def test_comparable_failure_reports_are_not_success(self):
        runner = AsyncMock(side_effect=[{"mode": mode, "run_id": mode, "details": [{"status": "error"}]}
                                       for mode in ("classic", "agentic")])
        result = await evaluate_pair("subset", "out", Mock(), runner=runner,
                                     comparator=Mock(return_value={"comparable": True}))
        self.assertEqual(result["status"], "completed_with_errors")
        self.assertEqual(result["error_turns"], {"classic": 1, "agentic": 1})


if __name__ == "__main__":
    unittest.main()
