import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from backend.eval.compare import compare_reports
from backend.eval.evaluate import evaluate_one, run_evaluation_async, summarize
from backend.eval.metrics import evidence_requirement_scores, REQUIREMENT_METRICS
from backend.eval.schemas import validate_dataset
from test_evaluation import response


def group(kind, *values):
    return {"kind": kind, "any_of": list(values)}


class RequirementContractTests(unittest.TestCase):
    def test_strict_contract_rejects_ambiguous_or_empty_groups(self):
        invalid = [None, "policy.pdf", [{}], [group("source")], [group("unknown", "a")],
                   [group("source", 1)], [group("source", " ")], [group("source", "a", "a")],
                   [group("source", "a", "b"), group("source", "b", "a")],
                   [{**group("source", "a"), "unexpected": True}],
                   [group("source", *[str(i) for i in range(21)])]]
        for groups in invalid:
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                validate_dataset([{"question": "q", "required_evidence_groups": groups}])
        valid = validate_dataset([{"question": "q", "required_evidence_groups": [
            group("source", "policy.pdf"), group("chunk_id", "exact-id")]}])
        self.assertEqual(len(valid[0]["required_evidence_groups"]), 2)

    def test_alternatives_count_once_and_all_groups_must_match(self):
        groups = [group("source", "a.pdf", "b.pdf"), group("document_id", "fees")]
        rows = [{"source": "a.pdf"}, {"source": "b.pdf"}, {"source": "a.pdf"}]
        result = evidence_requirement_scores(groups, rows, rows + [{"document_id": "fees"}])
        self.assertEqual(result["search_requirement_coverage"], .5)
        self.assertEqual(result["search_requirements_complete"], 0)
        self.assertEqual(result["context_requirement_coverage"], 1)
        self.assertEqual(result["context_requirements_complete"], 1)
        self.assertEqual(result["requirement_matches"][0]["search_matches"], ["a.pdf", "b.pdf"])

    def test_filenames_normalize_but_stable_ids_match_exactly(self):
        groups = [group("source", "POLICY.PDF"), group("document_id", "Doc"), group("chunk_id", "chunk")]
        rows = [{"source": "folder\\policy.pdf", "document_id": "doc", "chunk_id": "folder/chunk"}]
        result = evidence_requirement_scores(groups, rows, rows)
        self.assertAlmostEqual(result["context_requirement_coverage"], 1 / 3)
        self.assertEqual(result["requirement_matches"][1]["context_matches"], [])
        self.assertEqual(result["requirement_matches"][2]["context_matches"], [])

    def test_no_labels_are_unscored_but_empty_retrieval_scores_zero(self):
        empty_labels = evidence_requirement_scores([], [], [])
        self.assertTrue(all(empty_labels[key] is None for key in REQUIREMENT_METRICS))
        missing = evidence_requirement_scores([group("chunk_id", "required")], [], [])
        self.assertTrue(all(missing[key] == 0 for key in REQUIREMENT_METRICS))


class RequirementEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def evaluate(self, item, data):
        with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=data)):
            return await evaluate_one({"question": "q", **item}, mode="agentic", store=None,
                                      session_id="test", judge=False)

    async def test_legacy_any_hit_does_not_mean_all_requirements_satisfied(self):
        data = response()
        data["evidence"] = data["evidence"][:1]
        data["retrieval_batches"][0]["results"] = data["evidence"]
        result = await self.evaluate({"expected_sources": ["其他.pdf", "政策.pdf"],
            "required_evidence_groups": [group("source", "其他.pdf"), group("source", "政策.pdf")]}, data)
        self.assertEqual(result["hit_rate"], 1)
        self.assertEqual(result["mrr"], 1)
        self.assertEqual(result["search_requirement_coverage"], .5)
        self.assertEqual(result["context_requirements_complete"], 0)

    async def test_neighbor_context_can_fill_a_gap_but_evicted_evidence_is_missing(self):
        data = response()
        a, _, b = data["evidence"]
        neighbor = {"source": "fees.pdf", "document_id": "fees", "chunk_id": "n", "text": "fees"}
        data["retrieval_batches"] = [{"kind": "search", "results": [a]},
                                     {"kind": "search", "results": [b, a]},
                                     {"kind": "context", "results": [neighbor]}]
        data["evidence"] = [b, neighbor]
        result = await self.evaluate({"required_evidence_groups": [group("chunk_id", "a1"),
            group("document_id", "b"), group("chunk_id", "n")]}, data)
        self.assertAlmostEqual(result["search_requirement_coverage"], 2 / 3)
        self.assertAlmostEqual(result["context_requirement_coverage"], 2 / 3)
        self.assertEqual(result["requirement_matches"][0]["context_matches"], [])
        self.assertEqual(result["requirement_matches"][2]["search_matches"], [])
        self.assertEqual(result["requirement_matches"][2]["context_matches"], ["n"])

    async def test_summary_averages_labeled_turns_and_records_sample_identity(self):
        data = response()
        first = await self.evaluate({"required_evidence_groups": [group("source", "其他.pdf"),
                                    group("source", "missing.pdf")]}, data)
        second = await self.evaluate({"required_evidence_groups": [group("chunk_id", "c")]}, data)
        unlabeled = await self.evaluate({}, data)
        for index, result in enumerate((first, second, unlabeled)):
            result.update(case_index=4, turn_index=index)
        summary = summarize([first, second, unlabeled])
        self.assertEqual(summary["avg_context_requirement_coverage"], .75)
        self.assertEqual(summary["avg_context_requirements_complete"], .5)
        self.assertEqual(summary["scored_counts"]["context_requirement_coverage"], 2)
        self.assertEqual(summary["scored_samples"]["context_requirement_coverage"], ["4:0", "4:1"])

    async def test_bad_later_label_is_rejected_before_models_or_index_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dataset.json"
            path.write_text(json.dumps([{"question": "first"}, {"question": "later",
                "required_evidence_groups": [group("source")]}]), encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", AsyncMock()) as call, \
                    patch("backend.eval.evaluate.index_snapshot") as snapshot:
                with self.assertRaises(ValueError):
                    await run_evaluation_async(path, report_dir=root)
                call.assert_not_called()
                snapshot.assert_not_called()

    async def test_saved_reports_compare_new_metrics_using_matching_samples(self):
        async def answer(question, session, mode, **kwargs):
            data = response()
            if mode == "classic":
                data["evidence"] = data["evidence"][:1]
                data["retrieval_batches"][0]["results"] = data["evidence"]
            return data
        snapshot = {"status": "ready", "sha256": "a" * 64, "versioned": True}
        with tempfile.TemporaryDirectory() as root:
            dataset = Path(root) / "dataset.json"
            dataset.write_text(json.dumps([{"question": "q", "required_evidence_groups": [
                group("source", "其他.pdf"), group("source", "政策.pdf")]}]), encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", side_effect=answer), \
                    patch("backend.eval.evaluate.index_snapshot", return_value=snapshot):
                classic = await run_evaluation_async(dataset, mode="classic", judge=False, report_dir=root)
                agentic = await run_evaluation_async(dataset, mode="agentic", judge=False, report_dir=root)
            saved = json.loads(next(Path(root).glob("agentic-*.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved["details"][0]["requirement_matches"][1]["context_matches"], ["政策.pdf"])
        comparison = compare_reports(classic, agentic)
        self.assertTrue(comparison["comparable"])
        self.assertEqual(comparison["delta_agentic_minus_classic"]["avg_context_requirement_coverage"], .5)
        self.assertEqual(comparison["delta_agentic_minus_classic"]["avg_context_requirements_complete"], 1)
        wrong_samples = copy.deepcopy(agentic)
        wrong_samples["summary"]["scored_samples"]["context_requirement_coverage"] = ["1:0"]
        self.assertNotIn("avg_context_requirement_coverage",
                         compare_reports(classic, wrong_samples)["delta_agentic_minus_classic"])


if __name__ == "__main__":
    unittest.main()
