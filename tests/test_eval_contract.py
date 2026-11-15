import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.eval.evaluate import load_dataset, run_evaluation_async, evaluate_one, summarize
from backend.eval.schemas import validate_dataset
from backend.eval.provenance import collection_snapshot, index_snapshot, fingerprint, run_identity, comparison_reasons
from backend.eval.compare import compare_reports
from backend import config
from test_evaluation import response


class DatasetTests(unittest.TestCase):
    def test_existing_dataset_and_multiturn_contract(self):
        self.assertTrue(load_dataset())
        result = validate_dataset([{"turns": [{"question": " first "}, {"question": "then", "expected_status": "answered"}]}])
        self.assertEqual(result[0]["turns"][0], {"question": "first"})

    def test_rejects_bad_shape_labels_status_and_ambiguous_sources(self):
        cases = [None, [], [None], [{"turns": []}], [{"question": "q", "keywords": "word"}],
                 [{"question": "q", "expected_sources": [1]}], [{"question": "q", "expected_status": "typo"}],
                 [{"question": "q", "expected_sources": [], "expected_document_ids": []}],
                 [{"question": "q", "unknown": True}], [{"question": "x" * 4001}]]
        for value in cases:
            with self.subTest(value=str(value)[:80]), self.assertRaises(ValueError):
                validate_dataset(value)

    def test_nested_error_has_location_and_no_input_echo(self):
        with self.assertRaises(ValueError) as error:
            validate_dataset([{"turns": [{"question": "q", "keywords": "secret-value"}]}])
        self.assertIn("0.turns.0.keywords", str(error.exception))
        self.assertNotIn("secret-value", str(error.exception))

    def test_rejects_duplicate_fields_and_nonfinite_json(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bad.json"
            for raw in ('[{"question":"a","question":"b"}]', '[{"question":"q","keywords":NaN}]'):
                path.write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_dataset(path)


class ProvenanceTests(unittest.TestCase):
    def test_real_chroma_paginated_snapshot_without_embedding_model(self):
        import chromadb
        from chromadb.config import Settings
        from uuid import uuid4
        client = chromadb.EphemeralClient(Settings(anonymized_telemetry=False))
        name = "fingerprint-" + uuid4().hex
        collection = client.create_collection(name, embedding_function=None)
        try:
            collection.add(ids=[f"chunk-{i}" for i in range(257)], documents=[f"text-{i}" for i in range(257)],
                           embeddings=[[float(i), 1.0] for i in range(257)],
                           metadatas=[{"document_id": "doc", "revision": "v1", "content_hash": "hash"}] * 257)
            first = collection_snapshot(collection)
            self.assertEqual(first["chunk_count"], 257)
            self.assertTrue(first["versioned"])
            collection.update(ids=["chunk-256"], embeddings=[[999.0, 1.0]])
            self.assertNotEqual(first["sha256"], collection_snapshot(collection)["sha256"])
        finally:
            client.delete_collection(name)

    def snapshot(self, rows):
        collection = MagicMock()
        collection.get.side_effect = [{"ids": [row[0] for row in rows], "metadatas": [row[1] for row in rows],
                                       "documents": [row[2] for row in rows], "embeddings": [row[3] for row in rows]},
                                      {"ids": []}]
        return collection_snapshot(collection)

    def test_fingerprint_is_order_independent_and_detects_actual_changes(self):
        rows = [("one", {"document_id": "doc", "revision": "v1", "content_hash": "hash"}, "private text", [1.0]),
                ("two", {"document_id": "doc", "revision": "v1", "content_hash": "hash"}, "more", [2.0])]
        original = self.snapshot(rows)
        self.assertEqual(original["sha256"], self.snapshot(list(reversed(rows)))["sha256"])
        for replacement in (("one", rows[0][1], "changed", [1.0]),
                            ("one", rows[0][1], rows[0][2], [3.0]),
                            ("one", {**rows[0][1], "model": "other"}, rows[0][2], [1.0])):
            self.assertNotEqual(original["sha256"], self.snapshot([replacement, rows[1]])["sha256"])
        self.assertNotIn("private text", json.dumps(original))

    def test_missing_index_is_not_created(self):
        with tempfile.TemporaryDirectory() as root, patch.object(config, "PERSIST_DIR", str(Path(root) / "missing")):
            self.assertEqual(index_snapshot()["status"], "missing")
            self.assertFalse((Path(root) / "missing").exists())

    def test_legacy_index_and_changed_snapshot_are_not_baseline_ready(self):
        legacy = self.snapshot([("one", {}, "text", [1.0])])
        identity = run_identity(False)
        reasons = comparison_reasons(legacy, {**legacy, "sha256": "different"}, identity, identity)
        self.assertIn("index_metadata_incomplete", reasons)
        self.assertIn("index_changed_during_run", reasons)

    def test_identity_is_allowlisted_and_changes_with_budget(self):
        with patch.object(config, "DEEPSEEK_API_KEY", "secret-value"):
            first = run_identity(False)
            with patch.object(config, "AGENT_MAX_LLM_CALLS", config.AGENT_MAX_LLM_CALLS + 1):
                second = run_identity(False)
        self.assertNotIn("secret-value", json.dumps(first))
        self.assertNotIn(config.HISTORY_DB, json.dumps(first))
        self.assertNotEqual(first["configuration_sha256"], second["configuration_sha256"])

    def reports(self):
        identity = run_identity(False)
        snapshot = {"status": "ready", "sha256": "a" * 64, "versioned": True}
        report = {"report_schema_version": 4, "mode": "classic", "dataset_sha256": "b" * 64,
                  "baseline": {"comparison_ready": True, "before": identity, "after": identity,
                               "index_before": snapshot, "index_after": snapshot},
                  "summary": {"avg_mrr": .5, "scored_counts": {"mrr": 2}, "scored_samples": {"mrr": ["0:0", "1:0"]}}}
        other = copy.deepcopy(report)
        other["mode"] = "agentic"
        other["summary"]["avg_mrr"] = 1
        return report, other

    def test_comparison_accepts_matching_inputs_and_rejects_mismatch(self):
        left, right = self.reports()
        result = compare_reports(left, right)
        self.assertTrue(result["comparable"])
        self.assertEqual(result["delta_agentic_minus_classic"]["avg_mrr"], .5)
        right["dataset_sha256"] = "c" * 64
        self.assertFalse(compare_reports(left, right)["comparable"])
        left, right = self.reports()
        right["baseline"]["after"]["configuration_sha256"] = "d" * 64
        right["baseline"]["before"]["configuration_sha256"] = "d" * 64
        self.assertFalse(compare_reports(left, right)["comparable"])

    def test_incomplete_reports_and_unequal_scored_counts_do_not_give_deltas(self):
        left, right = self.reports()
        right["baseline"]["before"].pop("code_sha256")
        self.assertFalse(compare_reports(left, right)["comparable"])
        left, right = self.reports()
        right["summary"]["scored_counts"]["mrr"] = 1
        result = compare_reports(left, right)
        self.assertEqual(result["delta_agentic_minus_classic"], {})
        self.assertTrue(result["metric_warnings"])


class EvaluationContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_later_case_fails_before_any_model_call(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dataset.json"
            path.write_text('[{"question":"ok"},{"question":"q","keywords":3}]', encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", AsyncMock()) as call:
                with self.assertRaises(ValueError):
                    await run_evaluation_async(path, report_dir=root)
                call.assert_not_called()
            self.assertFalse(list(Path(root).glob("classic-*.json")))

    async def test_ids_match_exactly_and_missing_keywords_are_unscored(self):
        data = response()
        with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=data)):
            result = await evaluate_one({"question": "q", "expected_document_ids": ["B"], "expected_chunk_ids": ["folder/c"]},
                                        mode="classic", store=None, session_id="test", judge=False)
        self.assertEqual(result["hit_rate"], 0)
        self.assertEqual(result["chunk_hit_rate"], 0)
        self.assertIsNone(result["keyword_coverage"])
        self.assertEqual(summarize([result])["scored_counts"]["keyword_coverage"], 0)

    async def test_changed_index_preserves_report_but_marks_not_comparable(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dataset.json"
            path.write_text('[{"question":"q"}]', encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=response())), \
                 patch("backend.eval.evaluate.index_snapshot", side_effect=[
                     {"status": "ready", "sha256": "a" * 64, "versioned": True},
                     {"status": "ready", "sha256": "b" * 64, "versioned": True}]):
                report = await run_evaluation_async(path, mode="classic", judge=False, report_dir=root)
            self.assertFalse(report["baseline"]["comparison_ready"])
            self.assertIn("index_changed_during_run", report["baseline"]["reasons"])
            self.assertTrue(list(Path(root).glob("classic-*.json")))
