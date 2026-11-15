import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from backend.services.errors import ServiceFailure
from test_agent_flow import FakeModel, FakeTools

GREET = {"action": "greet", "resolved_question": "你好"}


class SessionRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        patcher = patch("backend.config.TRACE_DIR", self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def chat(self, model=None, key="key", question="你好", mode="agentic", session="a"):
        return await answer_question(question, session, mode, request_id=key, store=self.store,
                                     model=model or FakeModel(GREET), tools=FakeTools())

    async def test_retry_replays_without_model_or_duplicate_turn(self):
        first = await self.chat()
        empty_model = FakeModel()
        replay = await self.chat(empty_model)
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["trace_id"], first["trace_id"])
        self.assertEqual(replay["answer"], first["answer"])
        self.assertEqual(replay["replay_usage"]["llm_calls"], 0)
        self.assertEqual(empty_model.payloads, [])
        self.assertEqual(len(self.store.load("a")[0]), 2)

    async def test_same_key_different_payload_or_mode_conflicts(self):
        await self.chat()
        for change in ({"question": "换屏费用"}, {"mode": "classic"}):
            result = await self.chat(**change)
            self.assertEqual(result["exit_reason"], "idempotency_conflict")
            self.assertEqual(result["usage"]["llm_calls"], 0)
        self.assertEqual(len(self.store.load("a")[0]), 2)

    async def test_same_key_is_scoped_to_session(self):
        await self.chat()
        result = await self.chat(session="b")
        self.assertNotIn("replayed", result)
        self.assertEqual(len(self.store.load("b")[0]), 2)

    async def test_concurrent_supplements_reject_overlap_and_retry_sees_latest_pending(self):
        entered, release = asyncio.Event(), asyncio.Event()
        class SlowModel(FakeModel):
            async def call(self, *args):
                entered.set()
                await release.wait()
                return await super().call(*args)
        model = SlowModel({"action": "clarify", "resolved_question": "X1换屏多少钱", "clarification": "保内还是保外"})
        first = asyncio.create_task(self.chat(model, question="X1"))
        await entered.wait()
        blocked = await self.chat(key="next", question="保外")
        self.assertEqual(blocked["exit_reason"], "session_busy")
        self.assertEqual(blocked["usage"]["llm_calls"], 0)
        release.set()
        await first
        retry_model = FakeModel(GREET)
        await self.chat(retry_model, key="next", question="保外")
        self.assertEqual(retry_model.payloads[0]["pending"]["question"], "X1换屏多少钱")
        self.assertEqual(retry_model.payloads[0]["history"][0]["content"], "X1")

    async def test_commit_then_lost_ack_replays_atomic_result(self):
        original = self.store.save_turn
        def lost_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError()
        with patch.object(self.store, "save_turn", side_effect=lost_ack):
            uncertain = await self.chat()
        self.assertEqual(uncertain["exit_reason"], "storage_timeout")
        retry = await self.chat(FakeModel())
        self.assertEqual(retry["status"], "answered")
        self.assertTrue(retry["replayed"])
        self.assertEqual(len(self.store.load("a")[0]), 2)

    async def test_model_timeout_can_retry_same_key_without_losing_pending(self):
        class SlowModel:
            async def call(self, *args):
                await asyncio.sleep(1)
        self.store.save_turn("a", "old", "q", "a", {"question": "pending"})
        with patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .05):
            timed_out = await self.chat(SlowModel())
        self.assertEqual(timed_out["exit_reason"], "request_timeout")
        model = FakeModel(GREET)
        retry = await self.chat(model)
        self.assertEqual(retry["status"], "answered")
        self.assertEqual(model.payloads[0]["pending"], {"question": "pending"})

    async def test_expired_owner_cannot_save_or_release_new_owner(self):
        self.store.reserve_request("a", "old", None, "f", time.time() - 1)
        self.store.reserve_request("a", "new", None, "f", time.time() + 10)
        with self.assertRaises(ServiceFailure) as raised:
            self.store.save_turn("a", "old", "q", "a", {}, {"client_key": None})
        self.assertEqual(raised.exception.code, "session_conflict")
        self.store.release_request("a", "old")
        with self.assertRaises(ServiceFailure):
            self.store.reserve_request("a", "other", None, "f", time.time() + 10)
        self.assertEqual(self.store.load("a"), ([], {}))

    async def test_separate_process_observes_active_lease(self):
        self.store.reserve_request("a", "parent", None, "f", time.time() + 30)
        code = ("import sys,time; from backend.services.conversation import ConversationStore; "
                "from backend.services.errors import ServiceFailure\n"
                "try: ConversationStore(sys.argv[1]).reserve_request('a','child',None,'f',time.time()+30)\n"
                "except ServiceFailure as e: print(e.code)\n")
        process = await asyncio.create_subprocess_exec(sys.executable, "-c", code, self.store.path,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, _ = await asyncio.wait_for(process.communicate(), 15)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(stdout.decode().strip(), "session_busy")

    async def test_missing_request_key_keeps_legacy_multiple_turns(self):
        await self.chat(key=None)
        await self.chat(key=None)
        self.assertEqual(len(self.store.load("a")[0]), 4)

    async def test_client_key_requires_stable_session_and_safe_format(self):
        for session, key in ((None, "key"), ("a", "../bad"), ("a", "")):
            with self.subTest(session=session, key=key), self.assertRaises(ValueError):
                await answer_question("q", session, request_id=key, store=self.store)

    async def test_failed_atomic_commit_has_no_turn_or_cached_answer(self):
        self.store.reserve_request("a", "owner", "key", "f", time.time() + 10)
        request = {"client_key": "key", "fingerprint": "wrong", "response": {"answer": "not committed"}}
        with self.assertRaises(ServiceFailure):
            self.store.save_turn("a", "owner", "q", "a", {}, request)
        self.assertEqual(self.store.load("a"), ([], {}))
        self.store.release_request("a", "owner")
        self.assertIsNone(self.store.reserve_request("a", "next", "key", "f", time.time() + 10))

    async def test_reservation_error_preserves_evaluation_debug_contract(self):
        self.store.reserve_request("a", "owner", None, "f", time.time() + 10)
        result = await answer_question("q", "a", store=self.store, include_debug=True)
        self.assertEqual(result["exit_reason"], "session_busy")
        for field in ("evidence", "retrieval_batches", "events", "validation_feedback"):
            self.assertEqual(result[field], [])
