import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient
from backend.eval.evaluate import run_evaluation_async, load_dataset, evaluate_one


def response():
    result = {"answer": "需要检测", "status": "answered", "trace_id": "trace",
            "citations": [{"evidence_id": "c"}],
            "usage": {"llm_calls": 2, "tool_calls": 1, "total_tokens": None},
            "evidence": [{"source": src, "document_id": doc, "chunk_id": cid, "text": "检测"}
                         for src, doc, cid in [("其他.pdf", "a", "a1"), ("其他.pdf", "a", "a2"),
                                                ("政策.pdf", "b", "c")]]}
    result["retrieval_batches"] = [{"kind": "search", "round": 1, "tool_call": 1,
                                    "results": result["evidence"][:]}]
    return result


class EvaluationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from backend.services.conversation import ConversationStore
        self.security_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.security_tmp.cleanup)
        access_patch = patch("backend.services.access.ConversationStore",
                             return_value=ConversationStore(Path(self.security_tmp.name) / "history.db"))
        access_patch.start()
        self.addCleanup(access_patch.stop)
        quota_patch = patch("backend.config.API_DAILY_LLM_CALLS", 10000)
        quota_patch.start()
        self.addCleanup(quota_patch.stop)
        snapshot = {"status": "ready", "sha256": "a" * 64, "versioned": True, "chunk_count": 3}
        patcher = patch("backend.eval.evaluate.index_snapshot", return_value=snapshot)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_invalid_judge_output_is_unknown_not_zero_or_nan(self):
        judge = MagicMock()
        for value in ("NaN", "inf", "-1", "2", "0.3", "评分为1"):
            with self.subTest(value=value):
                judge.invoke.return_value.content = value
                with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=response())), \
                     patch("backend.eval.judge.invoke_llm", AsyncMock(return_value=SimpleNamespace(content=value))):
                    result = await evaluate_one({"question": "q"}, mode="classic", store=None,
                                                session_id="test", judge=True)
                self.assertIsNone(result["faithfulness"])
                self.assertIsNone(result["answer_relevance"])
                self.assertEqual(len(result["judge_errors"]), 2)
                json.dumps(result, allow_nan=False)

    async def test_multiround_rank_is_not_final_context_rank(self):
        data = response()
        a, _, b = data["evidence"]
        data["retrieval_batches"] = [
            {"kind": "search", "round": 1, "results": [a]},
            {"kind": "search", "round": 2, "results": [b, a]},
        ]
        data["evidence"] = [b]  # First-round result was evicted by context budget.
        with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=data)):
            result = await evaluate_one({"question": "q", "expected_sources": ["政策.pdf"]},
                                        mode="agentic", store=None, session_id="test", judge=False)
        self.assertEqual(result["mrr"], .5)
        self.assertEqual(result["context_hit_rate"], 1)
        self.assertEqual(result["retrieved_document_ids"], ["a", "b"])
        self.assertEqual(result["citation_id_validity"], 1)

    async def test_neighbor_context_does_not_count_as_search_hit(self):
        data = response()
        a, _, b = data["evidence"]
        data["retrieval_batches"] = [{"kind": "search", "results": [a]},
                                     {"kind": "context", "results": [b]}]
        data["evidence"] = [b]
        with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=data)):
            result = await evaluate_one({"question": "q", "expected_sources": ["政策.pdf"],
                                         "expected_chunk_ids": ["c"]},
                                        mode="agentic", store=None, session_id="test", judge=False)
        self.assertEqual(result["hit_rate"], 0)
        self.assertEqual(result["chunk_hit_rate"], 0)
        self.assertEqual(result["context_hit_rate"], 1)
        self.assertEqual(result["citation_id_validity"], 1)

    async def test_rank_sessions_modes_and_unique_reports(self):
        with tempfile.TemporaryDirectory() as root:
            dataset = Path(root) / "dataset.json"
            dataset.write_text(json.dumps([
                {"turns": [{"question": "手表", "expected_sources": ["政策.pdf"]},
                           {"question": "如何充电", "expected_document_ids": ["b"], "expected_status": "answered"}]},
                {"question": "耳机", "expected_chunk_ids": ["c"]}]), encoding="utf-8")
            fake = AsyncMock(side_effect=lambda *a, **kw: response())
            with patch("backend.eval.evaluate.answer_question", fake):
                first = await run_evaluation_async(dataset, mode="classic", judge=False, report_dir=root)
                second = await run_evaluation_async(dataset, mode="agentic", judge=False, report_dir=root)
            self.assertEqual(first["details"][0]["mrr"], .5)
            self.assertEqual(first["details"][1]["mrr"], .5)
            self.assertEqual(first["details"][2]["chunk_hit_rate"], 1)
            calls = fake.call_args_list
            self.assertEqual(calls[0].args[1], calls[1].args[1])
            self.assertNotEqual(calls[1].args[1], calls[2].args[1])
            self.assertNotEqual(calls[0].args[1], calls[3].args[1])
            self.assertFalse(Path(calls[0].kwargs["store"].path).exists())
            self.assertIsNone(first["summary"]["avg_total_tokens"])
            self.assertIsNone(first["summary"]["avg_faithfulness"])
            self.assertEqual(len(list(Path(root).glob("classic-*.json"))), 1)
            self.assertEqual(len(list(Path(root).glob("agentic-*.json"))), 1)
            self.assertEqual(first["dataset_sha256"], second["dataset_sha256"])

    async def test_judge_failure_does_not_destroy_report(self):
        with tempfile.TemporaryDirectory() as root:
            dataset = Path(root) / "dataset.json"
            dataset.write_text('[{"question":"test"}]', encoding="utf-8")
            with patch("backend.eval.evaluate.answer_question", AsyncMock(return_value=response())), \
                 patch("backend.eval.judge.invoke_llm", AsyncMock(side_effect=[RuntimeError("private details"), SimpleNamespace(content="1")])):
                report = await run_evaluation_async(dataset, report_dir=root)
            self.assertIsNone(report["details"][0]["faithfulness"])
            self.assertEqual(report["details"][0]["answer_relevance"], 1)
            self.assertNotIn("private details", json.dumps(report))

    def test_empty_dataset_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "empty.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_dataset(path)

    def test_api_awaits_evaluation_and_hides_errors(self):
        from fastapi import FastAPI
        from backend.api.eval import router
        app = FastAPI()
        app.include_router(router)
        client = TestClient(app, client=("127.0.0.1", 50000))
        report = {"run_id": "id", "mode": "agentic", "summary": {}, "details": []}
        with patch("backend.api.eval.run_evaluation_async", AsyncMock(return_value=report)) as run:
            self.assertEqual(client.post("/api/eval/?mode=agentic&judge=false").status_code, 200)
            run.assert_awaited_once_with(mode="agentic", judge=False)
        with patch("backend.api.eval.run_evaluation_async", AsyncMock(side_effect=RuntimeError("secret"))):
            result = client.post("/api/eval/")
            self.assertEqual(result.status_code, 500)
            self.assertNotIn("secret", result.text)
