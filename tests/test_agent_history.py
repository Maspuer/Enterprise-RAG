"""Role/source preservation tests; scripted verdicts do not measure model accuracy."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from test_agent_flow import FakeModel, FakeTools, SEARCH, ANSWER, DRAFT, VALID, evidence


class AgentHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_later_nodes_receive_role_history_not_rewrite_as_confirmation(self):
        cases = (("手表坏了", "可能是X1", False),
                 ("我的型号是X1", "已了解", True),
                 ("型号未知", "请提供型号", False))
        for user, assistant, confirmed in cases:
            with self.subTest(user=user), tempfile.TemporaryDirectory() as root, \
                    patch("backend.config.TRACE_DIR", root):
                store = ConversationStore(Path(root) / "history.db")
                pending = {"question": "X1换屏多少钱", "clarification": "请提供型号"}
                store.save_turn("a", "old", user, assistant, pending)
                history = store.load("a")[0]
                plan = {**SEARCH, "resolved_question": "X1换屏多少钱"}
                verdict = VALID if confirmed else {"supported": False, "issues": ["用户未确认X1"]}
                replies = [plan, ANSWER, DRAFT, verdict]
                if not confirmed:
                    replies += [DRAFT, verdict]
                model = FakeModel(*replies)
                result = await answer_question("换屏多少钱", "a", "agentic", store=store,
                    model=model, tools=FakeTools([evidence()]), include_debug=True)
                for payload in model.payloads[1:]:
                    self.assertEqual(payload["history"], history)
                    self.assertEqual(payload["pending"], pending)
                    self.assertEqual(payload["user_question"], "换屏多少钱")
                    self.assertEqual(payload["question"], "X1换屏多少钱")
                self.assertEqual(result["status"], "answered" if confirmed else "insufficient_evidence")
                trace = Path(root, result["trace_id"] + ".json").read_text(encoding="utf-8")
                self.assertNotIn(user, trace)
                self.assertNotIn(assistant, trace)

    async def test_history_is_bounded_at_store_and_included_in_full_input_budget(self):
        from backend.agent.nodes import Nodes
        from backend.agent.schemas import Verdict
        from backend.agent.state import Runtime, BudgetExceeded
        from backend.services.llm import StructuredModel
        with tempfile.TemporaryDirectory() as root:
            store = ConversationStore(Path(root) / "history.db")
            store.save_turn("a", "old", "型号" * 1000, "猜测" * 1000)
            with patch("backend.services.conversation.MAX_HISTORY_CHARS", 100):
                history, pending = store.load("a")
            self.assertLessEqual(sum(len(row["content"]) for row in history), 100)
            runtime = Runtime("test")
            payload = Nodes(None, None, runtime).payload({"question": "q", "history": history, "pending": pending})
            with patch("backend.config.MAX_LLM_INPUT_BYTES", 100), patch("backend.services.llm.load_llm") as load:
                with self.assertRaisesRegex(BudgetExceeded, "input_budget"):
                    await StructuredModel().call(Verdict, "check", payload, runtime)
            load.assert_not_called()
