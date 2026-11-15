import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.agent.schemas import Evidence
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore


def evidence(cid="policy", text="非人为损坏保修一年，是否免费需经售后检测。"):
    return Evidence(chunk_id=cid, document_id="doc", text=text, source="售后政策.pdf", page=1)


class FakeModel:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.payloads = []

    async def call(self, schema, instruction, payload, runtime):
        runtime.consume_llm()
        runtime.record_usage(None)
        self.payloads.append(payload)
        return schema.model_validate(self.responses.pop(0))


class FakeTools:
    def __init__(self, *results):
        self.results = list(results)
        self.queries = []

    async def search_knowledge(self, query, filters):
        self.queries.append(query)
        return self.results.pop(0)

    async def get_document_context(self, chunk_id):
        self.queries.append(chunk_id)
        return self.results.pop(0)


SEARCH = {"action": "search", "resolved_question": "进水能保修吗", "queries": ["进水保修"],
          "subquestions": ["保修条件"]}
ANSWER = {"action": "answer"}
DRAFT = {"claims": [{"text": "是否免费需要检测。", "evidence_ids": ["policy"]}]}
VALID = {"supported": True}


class AgentFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        self.trace_patch = patch("backend.config.TRACE_DIR", str(Path(self.tmp.name) / "traces"))
        self.trace_patch.start()

    def tearDown(self):
        self.trace_patch.stop()
        self.tmp.cleanup()

    async def run_agent(self, model, tools, question="进水能保修吗", session="a"):
        return await answer_question(question, session, "agentic", model=model, tools=tools,
                                     store=self.store, include_debug=True)

    async def test_simple_answer_has_real_citation_and_one_turn(self):
        result = await self.run_agent(FakeModel(SEARCH, ANSWER, DRAFT, VALID), FakeTools([evidence()]))
        self.assertEqual(result["status"], "answered")
        self.assertIn("[1]", result["answer"])
        self.assertEqual(result["citations"][0]["evidence_id"], "policy")
        self.assertEqual(len(self.store.load("a")[0]), 2)
        self.assertIsNone(result["usage"]["total_tokens"])

    async def test_retry_changes_query_and_adds_evidence(self):
        model = FakeModel(SEARCH, {"action": "search", "queries": ["售后进水检测"],
                                  "missing_information": ["免费条件"]}, ANSWER, DRAFT, VALID)
        tools = FakeTools([evidence("irrelevant", "佩戴指南")], [evidence()])
        result = await self.run_agent(model, tools)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["usage"]["retrieval_rounds"], 2)
        self.assertEqual(tools.queries, ["进水保修", "售后进水检测"])
        batches = result["retrieval_batches"]
        self.assertEqual([b["round"] for b in batches], [1, 2])
        self.assertEqual([b["results"][0]["chunk_id"] for b in batches], ["irrelevant", "policy"])
        self.assertNotIn("query", batches[0])
        self.assertNotIn("text", batches[0]["results"][0])

    async def test_clarification_resumes_original_and_isolates_sessions(self):
        result = await self.run_agent(FakeModel({"action": "clarify", "resolved_question": "这款产品维修费用",
            "clarification": "请问是哪一款产品？"}), FakeTools())
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(self.store.load("b"), ([], {}))
        model = FakeModel(SEARCH, ANSWER, DRAFT, VALID)
        await self.run_agent(model, FakeTools([evidence()]), question="手表")
        self.assertEqual(model.payloads[0]["pending"]["question"], "这款产品维修费用")
        self.assertEqual(len(model.payloads[0]["history"]), 2)
        self.assertEqual(self.store.load("a")[1], {})

    async def test_empty_retrieval_can_rewrite_then_stop(self):
        result = await self.run_agent(FakeModel(SEARCH, {"action": "search", "queries": ["另一查询"]}), FakeTools([], []))
        self.assertEqual(result["exit_reason"], "no_progress")
        self.assertEqual(result["citations"], [])

    async def test_repeated_query_exits_without_second_tool_call(self):
        result = await self.run_agent(FakeModel(SEARCH, {"action": "search", "queries": ["进水 保修"]}),
                                      FakeTools([evidence()]))
        self.assertEqual(result["exit_reason"], "no_progress")
        self.assertEqual(result["usage"]["tool_calls"], 1)

    async def test_duplicate_evidence_exits(self):
        result = await self.run_agent(FakeModel(SEARCH, {"action": "search", "queries": ["新查询"]}),
                                      FakeTools([evidence()], [evidence()]))
        self.assertEqual(result["exit_reason"], "no_progress")

    async def test_context_tool_uses_known_id(self):
        model = FakeModel(SEARCH, {"action": "context", "context_ids": ["cut"]}, ANSWER, DRAFT, VALID)
        result = await self.run_agent(model, FakeTools([evidence("cut")], [evidence()]))
        self.assertEqual(result["status"], "answered")
        self.assertIn("context", result["steps"])
        self.assertEqual([b["kind"] for b in result["retrieval_batches"]], ["search", "context"])

    async def test_classic_records_rank_before_context_budget(self):
        with patch("backend.config.MAX_CONTEXT_TOKENS", 0):
            result = await answer_question("问题", "a", "classic", store=self.store,
                model=FakeModel({"query": "保修", "pricing_intent": "other"}), tools=FakeTools([evidence()]), include_debug=True)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["evidence"], [])
        self.assertEqual(result["retrieval_batches"][0]["results"][0]["chunk_id"], "policy")

    async def test_nonexistent_citation_is_never_returned(self):
        bad = {"claims": [{"text": "免费", "evidence_ids": ["invented"]}]}
        result = await self.run_agent(FakeModel(SEARCH, ANSWER, bad, bad), FakeTools([evidence()]))
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(result["citations"], [])

    async def test_unsupported_claim_gets_one_repair(self):
        model = FakeModel(SEARCH, ANSWER, DRAFT, {"supported": False, "issues": ["条件缺失"]}, DRAFT, VALID)
        result = await self.run_agent(model, FakeTools([evidence()]))
        self.assertEqual(result["status"], "answered")
        self.assertEqual(model.payloads[-2]["repair_issues"], ["条件缺失"])

    async def test_llm_and_tool_budgets(self):
        with patch("backend.config.AGENT_MAX_LLM_CALLS", 1):
            result = await self.run_agent(FakeModel(SEARCH, ANSWER), FakeTools([evidence()]))
        self.assertEqual(result["exit_reason"], "llm_budget")
        with patch("backend.config.AGENT_MAX_TOOL_CALLS", 0):
            result = await self.run_agent(FakeModel(SEARCH), FakeTools())
        self.assertEqual(result["exit_reason"], "tool_budget")

    async def test_retrieval_round_budget(self):
        with patch("backend.config.AGENT_MAX_RETRIEVAL_ROUNDS", 1):
            result = await self.run_agent(FakeModel(SEARCH, {"action": "search", "queries": ["再查"]}), FakeTools([evidence()]))
        self.assertEqual(result["exit_reason"], "retrieval_budget")

    async def test_timeout_and_tool_error_are_not_saved_as_answers(self):
        class SlowTools:
            async def search_knowledge(self, *args):
                await asyncio.sleep(1)
        with patch("backend.config.TOOL_TIMEOUT_SECONDS", 0.01):
            result = await self.run_agent(FakeModel(SEARCH), SlowTools())
        self.assertEqual(result["exit_reason"], "retrieval_timeout")
        self.assertEqual(self.store.load("a"), ([], {}))
        result = await self.run_agent(FakeModel(SEARCH), FakeTools())
        self.assertEqual(result["status"], "error")

    async def test_default_sessions_are_unique(self):
        greeting = {"action": "greet", "resolved_question": "你好"}
        a = await self.run_agent(FakeModel(greeting), FakeTools(), session=None)
        b = await self.run_agent(FakeModel(greeting), FakeTools(), session=None)
        self.assertNotEqual(a["session_id"], b["session_id"])

    async def test_storage_error_is_explicit(self):
        with patch.object(self.store, "save_turn", side_effect=OSError("disk full")):
            result = await self.run_agent(FakeModel({"action": "greet", "resolved_question": "你好"}), FakeTools())
        self.assertEqual(result["exit_reason"], "storage_error")


if __name__ == "__main__":
    unittest.main()
