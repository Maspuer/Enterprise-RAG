"""Regression cases for F01, including the production JSON parser and budgets."""
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError
from backend.agent.schemas import Verdict
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from backend.eval.model_probe import probe_structured_model
from test_agent_flow import SEARCH, ANSWER, DRAFT, VALID, FakeTools, evidence
from test_model_probe import RESPONSES


class VerdictContractTests(unittest.TestCase):
    def test_only_json_booleans_are_accepted(self):
        for value in ("true", "false", "yes", "1", 1, 0, 1.0, 0.0, None, [], {}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                Verdict.model_validate({"supported": value})
        for value in (True, False):
            self.assertIs(Verdict.model_validate({"supported": value}).supported, value)

    def test_supported_is_required(self):
        with self.assertRaises(ValidationError):
            Verdict.model_validate({"issues": []})


class VerdictFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        self.patcher = patch("backend.config.TRACE_DIR", self.tmp.name)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.client = MagicMock()
        self.client.bind.return_value = self.client
        self.client.ainvoke = AsyncMock()

    async def run_flow(self, *verdict_and_repairs, hook=None):
        responses = [SEARCH, ANSWER, DRAFT, *verdict_and_repairs]
        async def respond(messages):
            value = responses.pop(0)
            if hook:
                hook(value)
            return SimpleNamespace(content=json.dumps(value), usage_metadata={"total_tokens": 1})
        self.client.ainvoke.side_effect = respond
        with patch("backend.services.llm.load_llm", return_value=self.client):
            return await answer_question("进水能保修吗", "a", "agentic", store=self.store,
                                         tools=FakeTools([evidence()]), include_debug=True)

    async def test_valid_verdict_passes_without_answer_repair(self):
        result = await self.run_flow(VALID)
        self.assertEqual(result["exit_reason"], "validated")
        self.assertEqual(result["usage"]["llm_calls"], 4)
        self.assertEqual(result["validation_feedback"], [])

    async def test_invalid_or_missing_boolean_exhausts_only_json_retry(self):
        for invalid in ({"supported": "true"}, {"supported": 1}, {"issues": []}):
            with self.subTest(invalid=invalid):
                result = await self.run_flow(invalid, invalid)
                self.assertEqual(result["exit_reason"], "model_output_error")
                self.assertEqual(result["usage"]["llm_calls"], 5)
                self.assertEqual(result["citations"], [])
                self.assertEqual(self.store.load("a"), ([], {}))

    async def test_invalid_boolean_can_be_recovered_by_json_retry(self):
        result = await self.run_flow({"supported": "true"}, VALID)
        self.assertEqual(result["exit_reason"], "validated")
        self.assertEqual(result["usage"]["llm_calls"], 5)
        self.assertEqual(result["validation_feedback"], [])

    async def test_contradiction_requires_one_repair_then_passes(self):
        result = await self.run_flow({"supported": True, "issues": ["缺少适用条件"]}, DRAFT, VALID)
        self.assertEqual(result["exit_reason"], "validated")
        self.assertEqual(result["usage"]["llm_calls"], 6)
        self.assertEqual(result["validation_feedback"][0]["issues"], ["缺少适用条件"])
        repair_payload = json.loads(self.client.ainvoke.call_args_list[4].args[0][1][1])
        self.assertEqual(repair_payload["repair_issues"], ["缺少适用条件"])
        self.assertEqual(len(self.store.load("a")[0]), 2)

    async def test_repeated_contradiction_never_returns_draft_or_citations(self):
        invalid = {"supported": True, "issues": ["依据不充分"]}
        result = await self.run_flow(invalid, DRAFT, invalid)
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(result["usage"]["llm_calls"], 6)
        self.assertEqual(result["citations"], [])
        self.assertNotIn(DRAFT["claims"][0]["text"], result["answer"])
        self.assertEqual(len(result["validation_feedback"]), 2)

    async def test_false_without_issues_still_repairs_and_rejects(self):
        result = await self.run_flow({"supported": False}, DRAFT, {"supported": False})
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertTrue(result["validation_feedback"][0]["issues"])
        self.assertEqual(result["usage"]["llm_calls"], 6)

    async def test_repair_cannot_exceed_call_budget(self):
        with patch("backend.config.AGENT_MAX_LLM_CALLS", 4):
            result = await self.run_flow({"supported": True, "issues": ["缺少条件"]})
        self.assertEqual(result["exit_reason"], "llm_budget")
        self.assertEqual(result["usage"]["llm_calls"], 4)
        self.assertEqual(result["citations"], [])

    async def test_repair_cannot_exceed_input_budget(self):
        def hook(value):
            if "supported" in value:
                patcher = patch("backend.config.MAX_LLM_INPUT_BYTES", 1)
                patcher.start()
                self.addCleanup(patcher.stop)
        result = await self.run_flow({"supported": True, "issues": ["缺少条件"]}, hook=hook)
        self.assertEqual(result["exit_reason"], "input_budget")
        self.assertEqual(result["usage"]["llm_calls"], 4)

    async def test_repair_cannot_extend_request_deadline(self):
        from backend.agent.state import Runtime
        original = Runtime.consume_llm
        def consume(runtime):
            if runtime.llm_calls == 4:
                runtime.deadline = time.monotonic() - 1
            original(runtime)
        with patch.object(Runtime, "consume_llm", consume):
            result = await self.run_flow({"supported": True, "issues": ["缺少条件"]}, DRAFT)
        self.assertEqual(result["exit_reason"], "request_timeout")
        self.assertEqual(result["usage"]["llm_calls"], 4)
        self.assertEqual(self.store.load("a"), ([], {}))

    async def test_probe_rejects_contradiction_and_malformed_verdict(self):
        for verdict in ({"supported": True, "issues": ["缺少条件"]},
                        {"supported": False}, {"supported": 1}, {"issues": []}):
            with self.subTest(verdict=verdict):
                responses = [*RESPONSES[:3], verdict, verdict]
                self.client.ainvoke.side_effect = [
                    SimpleNamespace(content=json.dumps(value), usage_metadata=None)
                    for value in responses]
                with patch("backend.services.llm.load_llm", return_value=self.client), \
                        patch("backend.config.DEEPSEEK_API_KEY", "test-only"):
                    report = await probe_structured_model()
                self.assertEqual(report["status"], "failed")
                self.assertEqual(report["failed_schema"], "Verdict")
