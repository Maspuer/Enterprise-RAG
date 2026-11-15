import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.agent.schemas import Rewrite
from backend.agent.state import Runtime, BudgetExceeded
from backend.services.llm import StructuredModel
from backend.services.errors import ServiceFailure
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore


def message(content, tokens=4):
    return SimpleNamespace(content=content, usage_metadata={"total_tokens": tokens})


class ModelFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_json_retries_once_and_counts_both_calls(self):
        client = MagicMock()
        client.bind.return_value = client
        client.ainvoke = AsyncMock(side_effect=[message("not json"), message('{"query":"保修"}')])
        runtime = Runtime("test")
        with patch("backend.services.llm.load_llm", return_value=client):
            result = await StructuredModel().call(Rewrite, "instruction", {}, runtime)
        self.assertEqual(result.query, "保修")
        self.assertEqual(runtime.llm_calls, 2)
        self.assertEqual(runtime.usage()["total_tokens"], 8)
        self.assertIn("上次 JSON 无效", client.ainvoke.call_args.args[0][0][1])

    async def test_schema_failures_stop_after_two_attempts(self):
        for invalid in ('{"query":""}', '{"query":"ok","tool":"delete"}', '[]', 'null'):
            with self.subTest(invalid=invalid):
                client = MagicMock()
                client.bind.return_value = client
                client.ainvoke = AsyncMock(return_value=message(invalid))
                with patch("backend.services.llm.load_llm", return_value=client):
                    with self.assertRaises(ServiceFailure) as raised:
                        await StructuredModel().call(Rewrite, "instruction", {}, Runtime("test"))
                self.assertEqual(raised.exception.code, "model_output_error")
                self.assertEqual(client.ainvoke.await_count, 2)

    async def test_retry_obeys_model_budget(self):
        client = MagicMock()
        client.bind.return_value = client
        client.ainvoke = AsyncMock(return_value=message("invalid"))
        with patch("backend.services.llm.load_llm", return_value=client), patch("backend.config.AGENT_MAX_LLM_CALLS", 1):
            with self.assertRaises(BudgetExceeded):
                await StructuredModel().call(Rewrite, "instruction", {}, Runtime("test"))
        self.assertEqual(client.ainvoke.await_count, 1)

    async def test_transport_failure_not_retried_and_usage_unknown(self):
        client = MagicMock()
        client.bind.return_value = client
        for failure, code in ((RuntimeError("private-key"), "model_error"), (TimeoutError("private-key"), "model_timeout")):
            client.ainvoke = AsyncMock(side_effect=failure)
            runtime = Runtime("test")
            with patch("backend.services.llm.load_llm", return_value=client):
                with self.assertRaises(ServiceFailure) as raised:
                    await StructuredModel().call(Rewrite, "instruction", {}, runtime)
            self.assertEqual(raised.exception.code, code)
            self.assertEqual(client.ainvoke.await_count, 1)
            self.assertIsNone(runtime.usage()["total_tokens"])
            self.assertNotIn("private-key", json.dumps(runtime.events))

    async def test_model_timeout_cancels_slow_invocation(self):
        client = MagicMock()
        client.bind.return_value = client
        cancelled = asyncio.Event()
        async def slow(*args):
            try:
                await asyncio.sleep(1)
            finally:
                cancelled.set()
        client.ainvoke = AsyncMock(side_effect=slow)
        with patch("backend.services.llm.load_llm", return_value=client), patch("backend.config.LLM_TIMEOUT_SECONDS", .01):
            with self.assertRaises(ServiceFailure) as raised:
                await StructuredModel().call(Rewrite, "instruction", {}, Runtime("test"))
        self.assertEqual(raised.exception.code, "model_timeout")
        self.assertTrue(cancelled.is_set())


class ChatFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_failure_codes_preserve_pending_and_hide_details(self):
        with tempfile.TemporaryDirectory() as root:
            store = ConversationStore(Path(root) / "history.db")
            store.save_turn("session", "old", "question", "clarify", {"question": "original"})
            before = store.load("session")
            with patch("backend.config.TRACE_DIR", root):
                for code in ("model_error", "model_timeout", "model_output_error"):
                    model = SimpleNamespace(call=AsyncMock(side_effect=ServiceFailure(code)))
                    result = await answer_question("answer", "session", "agentic", store=store, model=model)
                    self.assertEqual(result["exit_reason"], code)
                    self.assertEqual(result["status"], "error")
                    self.assertEqual(store.load("session"), before)

    async def test_storage_read_and_internal_failures_are_distinct(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("backend.config.TRACE_DIR", root):
                store = MagicMock()
                store.reserve_request.return_value = None
                store.load.side_effect = OSError("private-key")
                result = await answer_question("q", store=store)
                self.assertEqual(result["exit_reason"], "storage_error")
                store.save_turn.assert_not_called()
                store.load.side_effect = None
                store.load.return_value = ([], {})
                model = SimpleNamespace(call=AsyncMock(side_effect=RuntimeError("private-key")))
                result = await answer_question("q", mode="agentic", store=store, model=model)
                self.assertEqual(result["exit_reason"], "internal_error")
                self.assertNotIn("private-key", json.dumps(result))
                self.assertTrue(all("private-key" not in p.read_text(encoding="utf-8") for p in Path(root).glob("*.json")))

    async def test_request_deadline_is_distinct_from_node_timeout(self):
        entered = asyncio.Event()
        async def slow(*args):
            entered.set()
            await asyncio.sleep(1)
        with tempfile.TemporaryDirectory() as root, patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .2), \
             patch("backend.config.TRACE_DIR", root):
            store = ConversationStore(Path(root) / "history.db")
            store.load("session")  # schema setup is not the timeout under test
            result = await answer_question("q", "session", "agentic", store=store,
                                          model=SimpleNamespace(call=slow))
            self.assertEqual(result["exit_reason"], "request_timeout")
            self.assertTrue(entered.is_set())
            self.assertEqual(store.load("session"), ([], {}))

    async def test_graph_swallowing_cancellation_cannot_return_partial_success(self):
        async def swallow(*args, **kwargs):
            try:
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                return {}
        with tempfile.TemporaryDirectory() as root, patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .1), \
             patch("backend.config.TRACE_DIR", root), \
             patch("backend.agent.graph.build_graph", return_value=SimpleNamespace(ainvoke=swallow)):
            store = ConversationStore(Path(root) / "history.db")
            store.load("session")
            result = await answer_question("q", "session", "agentic", store=store)
            self.assertEqual(result["exit_reason"], "request_timeout")
            self.assertEqual(store.load("session"), ([], {}))

    async def test_real_structured_parser_failure_reaches_public_error(self):
        client = MagicMock()
        client.bind.return_value = client
        client.ainvoke = AsyncMock(return_value=message('{"action":"invented"}'))
        with tempfile.TemporaryDirectory() as root, patch("backend.services.llm.load_llm", return_value=client), \
             patch("backend.config.TRACE_DIR", root):
            store = ConversationStore(Path(root) / "history.db")
            result = await answer_question("q", "session", "agentic", store=store)
            self.assertEqual(result["exit_reason"], "model_output_error")
            self.assertEqual(result["usage"]["llm_calls"], 2)
            self.assertEqual(store.load("session"), ([], {}))

    async def test_classic_model_failure_is_classified(self):
        from backend.agent.schemas import Evidence, ClassicRewrite
        client = MagicMock()
        client.ainvoke = AsyncMock(side_effect=RuntimeError("private-key"))
        model = SimpleNamespace(call=AsyncMock(return_value=ClassicRewrite(query="query", pricing_intent="other")))
        tools = SimpleNamespace(search_knowledge=AsyncMock(return_value=[
            Evidence(chunk_id="id", document_id="doc", text="policy", source="p.pdf")]))
        with tempfile.TemporaryDirectory() as root, patch("backend.services.llm.load_llm", return_value=client), \
             patch("backend.config.TRACE_DIR", root):
            result = await answer_question("q", mode="classic", store=ConversationStore(Path(root) / "history.db"),
                                          model=model, tools=tools)
        self.assertEqual(result["exit_reason"], "model_error")
        self.assertNotIn("private-key", json.dumps(result))
