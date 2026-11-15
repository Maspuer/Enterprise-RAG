import copy
from functools import partial
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from backend.eval.behavior import BEHAVIOR_METRICS, score_behavior
from backend.eval.compare import compare_reports
from backend.eval.evaluate import evaluate_one, run_evaluation_async, summarize
from backend.eval.schemas import validate_dataset
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from test_agent_flow import FakeModel, FakeTools, SEARCH, ANSWER, DRAFT, VALID, evidence
from test_evaluation import response


class BehaviorContractTests(unittest.TestCase):
    def test_booleans_are_strict_and_false_is_preserved(self):
        for label in ("expected_retrieval", "expected_citations"):
            self.assertIs(validate_dataset([{"question": "q", label: False}])[0][label], False)
            for value in ("false", 0, 1, [], {}):
                with self.subTest(label=label, value=value), self.assertRaises(ValueError):
                    validate_dataset([{"question": "q", label: value}])

    def test_unlabeled_or_unknown_behavior_never_gets_full_credit(self):
        self.assertTrue(all(score_behavior({}, response())[key] is None for key in BEHAVIOR_METRICS))
        for calls in (None, -1, True, "1"):
            data = response()
            data["usage"]["tool_calls"] = calls
            score = score_behavior({"expected_retrieval": False}, data)
            self.assertIsNone(score["actual_retrieval"])
            self.assertIsNone(score["behavior_correct"])
        data = response()
        data.pop("citations")
        self.assertIsNone(score_behavior({"expected_citations": False}, data)["citation_presence_correct"])

    def test_joint_behavior_requires_all_labels_and_status_subsets_are_separate(self):
        score = score_behavior({"expected_status": "needs_clarification", "expected_retrieval": True,
                                "expected_citations": True}, response())
        self.assertEqual(score["retrieval_behavior_correct"], 1)
        self.assertEqual(score["citation_presence_correct"], 1)
        self.assertEqual(score["clarification_status_correct"], 0)
        self.assertIsNone(score["insufficient_evidence_status_correct"])
        self.assertEqual(score["behavior_correct"], 0)


class BehaviorFlowTests(unittest.IsolatedAsyncioTestCase):
    async def evaluate_flow(self, model, tools, item):
        with tempfile.TemporaryDirectory() as root, patch("backend.config.TRACE_DIR", root), \
                patch("backend.eval.evaluate.answer_question", partial(answer_question, model=model, tools=tools)):
            return await evaluate_one(item, mode="agentic", session_id="behavior",
                                      store=ConversationStore(Path(root) / "history.db"), judge=False)

    async def test_real_flow_greeting_clarification_empty_search_and_cited_answer(self):
        scenarios = [
            (FakeModel({"action": "greet", "resolved_question": "你好"}), FakeTools(), "answered", False, False),
            (FakeModel({"action": "clarify", "resolved_question": "维修费用", "clarification": "什么型号？"}),
             FakeTools(), "needs_clarification", False, False),
            (FakeModel(SEARCH, {"action": "stop"}), FakeTools([]), "insufficient_evidence", True, False),
            (FakeModel(SEARCH, ANSWER, DRAFT, VALID), FakeTools([evidence()]), "answered", True, True),
        ]
        for model, tools, status, retrieve, cite in scenarios:
            with self.subTest(status=status, cite=cite):
                result = await self.evaluate_flow(model, tools, {"question": "测试问题", "expected_status": status,
                    "expected_retrieval": retrieve, "expected_citations": cite})
                self.assertEqual(result["behavior_correct"], 1)
                self.assertEqual(result["actual_retrieval"], retrieve)
                self.assertEqual(result["actual_citations"], cite)
                if cite:
                    self.assertEqual(result["citation_id_validity"], 1)

    async def test_failed_tool_attempt_counts_even_without_retrieval_batch(self):
        tools = FakeTools()
        tools.search_knowledge = AsyncMock(side_effect=RuntimeError("private upstream error"))
        result = await self.evaluate_flow(FakeModel(SEARCH), tools, {"question": "q", "expected_status": "error",
                                         "expected_retrieval": True, "expected_citations": False})
        self.assertEqual(result["retrieval_batches"], [])
        self.assertEqual(result["exit_reason"], "retrieval_error")
        self.assertEqual(result["behavior_correct"], 1)
        self.assertNotIn("private upstream error", json.dumps(result))

    async def test_citation_presence_does_not_claim_validity_or_support(self):
        data = response()
        data["citations"] = [{"evidence_id": "nonexistent"}]
        with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=data)):
            result = await evaluate_one({"question": "q", "expected_citations": True}, mode="agentic",
                                        store=None, session_id="test", judge=False)
        self.assertEqual(result["citation_presence_correct"], 1)
        self.assertEqual(result["citation_id_validity"], 0)
        self.assertIsNone(result["faithfulness"])

    async def test_saved_multiturn_report_records_labels_and_scored_samples(self):
        dataset = [{"turns": [
            {"question": "维修费用", "expected_status": "needs_clarification", "expected_retrieval": False},
            {"question": "手表", "expected_status": "answered", "expected_retrieval": True, "expected_citations": True}]},
            {"question": "你好"}]
        model = FakeModel({"action": "clarify", "resolved_question": "维修费用", "clarification": "什么型号？"},
                          SEARCH, ANSWER, DRAFT, VALID, {"action": "greet", "resolved_question": "你好"})
        snapshot = {"status": "ready", "sha256": "a" * 64, "versioned": True}
        with tempfile.TemporaryDirectory() as root, patch("backend.config.TRACE_DIR", str(Path(root) / "traces")), \
                patch("backend.eval.evaluate.index_snapshot", return_value=snapshot), \
                patch("backend.eval.evaluate.answer_question", partial(answer_question, model=model, tools=FakeTools([evidence()]))):
            path = Path(root) / "dataset.json"
            path.write_text(json.dumps(dataset), encoding="utf-8")
            report = await run_evaluation_async(path, mode="agentic", judge=False, report_dir=root)
            saved = json.loads(next(Path(root).glob("agentic-*.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved, report)
        self.assertEqual(report["report_schema_version"], 4)
        self.assertFalse(report["details"][0]["expected_retrieval"])
        self.assertEqual(report["summary"]["scored_samples"]["behavior_correct"], ["0:0", "0:1"])
        self.assertEqual(report["summary"]["avg_behavior_correct"], 1)
        self.assertEqual(report["summary"]["scored_counts"]["clarification_status_correct"], 1)
        self.assertEqual(report["summary"]["scored_counts"]["insufficient_evidence_status_correct"], 0)
        self.assertIsNone(report["summary"]["avg_insufficient_evidence_status_correct"])
        self.assertEqual(model.payloads[1]["pending"]["question"], "维修费用")
        self.assertEqual(model.payloads[-1]["history"], [])

    async def test_invalid_behavior_in_later_turn_rejected_before_call(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "dataset.json"
            path.write_text(json.dumps([{"turns": [{"question": "q"},
                {"question": "next", "expected_retrieval": "false"}]}]), encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", AsyncMock()) as call:
                with self.assertRaises(ValueError):
                    await run_evaluation_async(path, report_dir=root)
                call.assert_not_called()


class ScoredSampleTests(unittest.TestCase):
    def reports(self):
        details = [{"case_index": i, "turn_index": 0, "faithfulness": score, "elapsed_sec": 1,
                    "status": "answered", "usage": {"llm_calls": 1, "tool_calls": 1, "total_tokens": None}}
                   for i, score in enumerate((1, None))]
        identity = {key: "a" * 64 for key in ("configuration_sha256", "environment_sha256", "code_sha256")}
        snapshot = {"status": "ready", "versioned": True, "sha256": "b" * 64}
        left = {"report_schema_version": 4, "mode": "classic", "dataset_sha256": "c" * 64,
                "baseline": {"comparison_ready": True, "before": identity, "after": identity,
                             "index_before": snapshot, "index_after": snapshot}, "summary": summarize(details)}
        right = copy.deepcopy(left)
        right["mode"] = "agentic"
        return details, left, right

    def test_same_count_different_judge_successes_do_not_produce_delta(self):
        details, left, right = self.reports()
        details[0]["faithfulness"], details[1]["faithfulness"] = None, 0
        right["summary"] = summarize(details)
        compared = compare_reports(left, right)
        self.assertTrue(compared["comparable"])
        self.assertNotIn("avg_faithfulness", compared["delta_agentic_minus_classic"])
        self.assertIn("avg_faithfulness_different_or_invalid_scored_samples", compared["metric_warnings"])
        self.assertEqual(compared["delta_agentic_minus_classic"]["avg_elapsed_sec"], 0)
        self.assertIn("p95_elapsed_sec", compared["delta_agentic_minus_classic"])

    def test_valid_samples_ignore_order_but_missing_duplicate_invalid_ids_are_rejected(self):
        _, left, right = self.reports()
        right["summary"]["scored_samples"]["elapsed_sec"].reverse()
        self.assertIn("avg_elapsed_sec", compare_reports(left, right)["delta_agentic_minus_classic"])
        for samples in (None, ["0:0", "0:0"], ["0:0", "bad"], ["0:0"], ["0:0", "01:0"]):
            with self.subTest(samples=samples):
                right["summary"]["scored_samples"]["elapsed_sec"] = samples
                self.assertNotIn("avg_elapsed_sec", compare_reports(left, right)["delta_agentic_minus_classic"])

    def test_old_report_version_is_rejected(self):
        _, left, right = self.reports()
        right["report_schema_version"] = 3
        result = compare_reports(left, right)
        self.assertFalse(result["comparable"])
        self.assertEqual(result["delta_agentic_minus_classic"], {})


if __name__ == "__main__":
    unittest.main()
