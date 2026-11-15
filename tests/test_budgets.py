import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.agent.schemas import Plan, Rewrite
from backend.agent.state import BudgetExceeded, Runtime
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from backend.services.execution import run_blocking
from backend.services.llm import StructuredModel, invoke_llm
from backend.services.tracing import write_trace


class InputBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_budget_checks_whole_structured_input_before_model_call(self):
        for payload, instruction in (({"history": [{"content": "中" * 1000}]}, "short"),
                                     ({"evidence": ["文档" * 1000]}, "short"),
                                     ({}, "instruction" * 1000), ({}, "short")):
            with self.subTest(field=next(iter(payload), "instruction_or_schema")):
                runtime = Runtime("test")
                with patch("backend.config.MAX_LLM_INPUT_BYTES", 100), patch("backend.services.llm.load_llm") as load:
                    with self.assertRaisesRegex(BudgetExceeded, "input_budget"):
                        await StructuredModel().call(Rewrite, instruction, payload, runtime)
                load.assert_not_called()
                self.assertEqual(runtime.llm_calls, 0)
                self.assertGreater(runtime.max_input_bytes, 100)

    async def test_utf8_boundary_is_counted(self):
        messages = [("human", "中文")]
        size = len(json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8"))
        client = MagicMock()
        client.ainvoke = AsyncMock(return_value=SimpleNamespace(content="ok", usage_metadata=None))
        with patch("backend.services.llm.load_llm", return_value=client), patch("backend.config.MAX_LLM_INPUT_BYTES", size):
            await invoke_llm(messages, Runtime("a"))
        with patch("backend.services.llm.load_llm", return_value=client), patch("backend.config.MAX_LLM_INPUT_BYTES", size - 1):
            with self.assertRaises(BudgetExceeded):
                await invoke_llm(messages, Runtime("b"))
        self.assertEqual(client.ainvoke.await_count, 1)

    async def test_input_budget_returns_controlled_status(self):
        with tempfile.TemporaryDirectory() as root, patch("backend.config.TRACE_DIR", root), \
             patch("backend.config.MAX_LLM_INPUT_BYTES", 1), patch("backend.services.llm.load_llm") as load:
            result = await answer_question("q", mode="agentic", store=ConversationStore(Path(root) / "history.db"))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["exit_reason"], "input_budget")
        load.assert_not_called()

    async def test_retry_instruction_must_fit_remaining_input_limit(self):
        client = MagicMock()
        client.bind.return_value = client
        client.ainvoke = AsyncMock(return_value=SimpleNamespace(content="invalid", usage_metadata=None))
        runtime = Runtime("test")
        async def first_call(*args):
            # Permit the first serialized request only; repair instructions add bytes.
            patcher = patch("backend.config.MAX_LLM_INPUT_BYTES", runtime.max_input_bytes)
            patcher.start()
            self.addCleanup(patcher.stop)
            return SimpleNamespace(content="invalid", usage_metadata=None)
        client.ainvoke.side_effect = first_call
        with patch("backend.services.llm.load_llm", return_value=client):
            with self.assertRaisesRegex(BudgetExceeded, "input_budget"):
                await StructuredModel().call(Rewrite, "instruction", {}, runtime)
        self.assertEqual(client.ainvoke.await_count, 1)
        self.assertEqual(runtime.llm_calls, 1)


class FinalizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        self.store.load("a")
        # Do not include first-import cost in millisecond fault injection tests.
        from backend.agent.graph import build_graph
        patcher = patch("backend.config.TRACE_DIR", self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.model = SimpleNamespace(call=AsyncMock(return_value=Plan(action="greet", resolved_question="你好")))

    async def chat(self):
        return await answer_question("你好", "a", "agentic", store=self.store, model=self.model)

    async def test_slow_save_times_out_without_late_turn(self):
        original = self.store.save_turn
        finished = threading.Event()
        def slow(*args, **kwargs):
            try:
                time.sleep(.3)
                return original(*args, **kwargs)
            finally:
                finished.set()
        with patch.object(self.store, "save_turn", side_effect=slow), patch("backend.config.STORAGE_TIMEOUT_SECONDS", .1):
            result = await self.chat()
        await asyncio.to_thread(finished.wait, 1)
        self.assertEqual(result["exit_reason"], "storage_timeout")
        self.assertTrue(finished.is_set())
        self.assertEqual(self.store.load("a"), ([], {}))

    async def test_slow_trace_does_not_block_or_undo_saved_answer(self):
        finished = threading.Event()
        def slow(*args, **kwargs):
            try:
                time.sleep(.3)
                return write_trace(*args, **kwargs)
            finally:
                finished.set()
        with patch("backend.services.chat.write_trace", side_effect=slow), patch("backend.config.TRACE_TIMEOUT_SECONDS", .02):
            result = await self.chat()
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["trace_status"], "timeout")
        self.assertEqual(len(self.store.load("a")[0]), 2)
        await asyncio.to_thread(finished.wait, 1)
        self.assertFalse(list(Path(self.tmp.name).glob("*.json")))

    async def test_trace_disk_error_is_observable_but_answer_survives(self):
        with patch("backend.services.chat.write_trace", side_effect=OSError("private path")):
            result = await self.chat()
        self.assertEqual(result["trace_status"], "error")
        self.assertEqual(result["status"], "answered")
        self.assertNotIn("private path", json.dumps(result))

    async def test_sqlite_lock_respects_deadline_and_preserves_state(self):
        self.store.save_turn("a", "old", "old q", "old a", {"question": "pending"})
        before = self.store.load("a")
        conn = sqlite3.connect(self.store.path)
        conn.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        try:
            with self.assertRaises(TimeoutError):
                await run_blocking(self.store.save_turn, "a", "new", "new q", "new a", {},
                                   deadline=time.monotonic() + .05)
        finally:
            conn.rollback()
            conn.close()
        self.assertLess(time.monotonic() - started, .5)
        await asyncio.sleep(.03)
        self.assertEqual(self.store.load("a"), before)

    async def test_expired_request_skips_trace_io(self):
        async def slow(*args):
            await asyncio.sleep(1)
        self.model.call = slow
        with patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .05), patch("backend.services.chat.write_trace") as write:
            result = await self.chat()
        self.assertEqual(result["exit_reason"], "request_timeout")
        self.assertEqual(result["trace_status"], "skipped_deadline")
        write.assert_not_called()

    async def test_cancelled_transaction_rolls_back_before_commit(self):
        self.store.load("a")
        cancelled = threading.Event()
        with self.assertRaises(TimeoutError):
            with self.store.connection(cancelled=cancelled) as conn:
                conn.execute("INSERT INTO chat_history(session_id, role, content) VALUES ('a', 'user', 'not committed')")
                cancelled.set()
        self.assertEqual(self.store.load("a"), ([], {}))

    async def test_save_and_trace_share_remaining_request_time(self):
        original = self.store.save_turn
        finished = threading.Event()
        def slow(*args, **kwargs):
            try:
                time.sleep(.6)
                return original(*args, **kwargs)
            finally:
                finished.set()
        with patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .3), \
             patch("backend.config.STORAGE_TIMEOUT_SECONDS", 2), patch.object(self.store, "save_turn", side_effect=slow):
            result = await self.chat()
        await asyncio.to_thread(finished.wait, 1)
        self.assertEqual(result["exit_reason"], "storage_timeout")
        self.assertEqual(result["trace_status"], "skipped_deadline")
        self.assertLess(result["usage"]["elapsed_sec"], .55)
        self.assertEqual(self.store.load("a"), ([], {}))

    async def test_queued_operation_expires_without_running(self):
        started = [threading.Event(), threading.Event()]
        release = threading.Event()
        def occupy(index, **kwargs):
            started[index].set()
            release.wait(1)
        tasks = [asyncio.create_task(run_blocking(occupy, index, deadline=time.monotonic() + 2)) for index in range(2)]
        called = threading.Event()
        try:
            for event in started:
                self.assertTrue(await asyncio.to_thread(event.wait, 1))
            with self.assertRaises(TimeoutError):
                await run_blocking(lambda **kwargs: called.set(), deadline=time.monotonic() + .03)
        finally:
            release.set()
            await asyncio.gather(*tasks)
        self.assertFalse(called.is_set())
