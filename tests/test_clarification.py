import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
from backend.agent.schemas import ClassicRewrite
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from test_agent_flow import FakeModel, FakeTools, evidence, SEARCH, ANSWER, DRAFT, VALID
from test_classic_validation import ACCEPT

CLARIFY = {"query": "我的手表换屏多少钱", "pricing_intent": "specific_price",
           "action": "clarify", "clarification": "请提供手表型号。"}
KNOWN = {"query": "X1换屏多少钱", "pricing_intent": "specific_price", "action": "search"}


class ClarificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        patcher = patch("backend.config.TRACE_DIR", self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def chat(self, model, question="换屏多少钱", mode="classic", tools=None):
        return await answer_question(question, "a", mode, store=self.store, model=model,
                                     tools=tools or FakeTools(), include_debug=True)

    async def test_unknown_model_clarifies_without_retrieval_and_keeps_fields(self):
        result = await self.chat(FakeModel(CLARIFY))
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["usage"]["llm_calls"], 1)
        self.assertEqual(result["usage"]["tool_calls"], 0)
        self.assertEqual(self.store.load("a")[1]["question"], CLARIFY["query"])
        for key in ("answer", "sources", "citations", "session_id", "trace_id", "mode", "usage", "steps"):
            self.assertIn(key, result)

    async def test_confirmed_model_resumes_and_clears_pending(self):
        await self.chat(FakeModel(CLARIFY))
        model = FakeModel(KNOWN, ACCEPT)
        with patch("backend.rag.qa_chain.invoke_llm", AsyncMock(return_value=SimpleNamespace(content="X1资料中的报价。"))) as gen:
            result = await self.chat(model, "是X1", tools=FakeTools([evidence()]))
        self.assertEqual(result["status"], "answered")
        self.assertEqual(model.payloads[0]["pending"]["question"], CLARIFY["query"])
        self.assertEqual(model.payloads[0]["history"][0]["role"], "user")
        self.assertEqual(json.loads(gen.call_args.args[0][1][1])["pending"]["question"], CLARIFY["query"])
        self.assertEqual(self.store.load("a")[1], {})

    async def test_general_fees_does_not_require_model(self):
        model = FakeModel({"query": "通用收费", "pricing_intent": "general_fees"}, ACCEPT)
        with patch("backend.rag.qa_chain.invoke_llm", AsyncMock(return_value=SimpleNamespace(content="资料列有配件费和人工费。"))):
            result = await self.chat(model, "通用收费项目有哪些", tools=FakeTools([evidence()]))
        self.assertEqual(result["status"], "answered")
        self.assertEqual(self.store.load("a")[1], {})

    async def test_post_retrieval_required_question_creates_pending(self):
        model = FakeModel(KNOWN, {**ACCEPT, "response_status": "needs_clarification"})
        with patch("backend.rag.qa_chain.invoke_llm", AsyncMock(return_value=SimpleNamespace(content="请确认购买日期。"))):
            result = await self.chat(model, "X1保修吗", tools=FakeTools([evidence()]))
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(self.store.load("a")[1]["clarification"], "请确认购买日期。")

    async def test_mode_switch_preserves_pending_in_both_directions(self):
        await self.chat(FakeModel(CLARIFY))
        agent = FakeModel({"action": "clarify", "resolved_question": "X1换屏报价", "clarification": "保内还是保外？"})
        await self.chat(agent, "X1", mode="agentic")
        self.assertEqual(agent.payloads[0]["pending"]["question"], CLARIFY["query"])
        classic = FakeModel(CLARIFY)
        await self.chat(classic, "保外")
        self.assertEqual(classic.payloads[0]["pending"]["question"], "X1换屏报价")

    async def test_new_question_greeting_clears_old_pending_without_search(self):
        await self.chat(FakeModel(CLARIFY))
        result = await self.chat(FakeModel({"query": "你好", "pricing_intent": "other", "action": "greet"}), "你好")
        self.assertEqual(result["exit_reason"], "greeting")
        self.assertEqual(result["usage"]["tool_calls"], 0)
        self.assertEqual(self.store.load("a")[1], {})

    def test_clarify_requires_text_and_unknown_actions_fail(self):
        for update in ({"clarification": ""}, {"action": "invented"}):
            with self.subTest(update=update), self.assertRaises(ValidationError):
                ClassicRewrite.model_validate({**CLARIFY, **update})
