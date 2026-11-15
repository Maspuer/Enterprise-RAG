import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.agent.schemas import Evidence
from backend.services.answer_policy import answer_issues, display_excerpt
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from test_agent_flow import FakeModel, FakeTools


DOC = Evidence(chunk_id="price", document_id="manual", source="维修手册.pdf", page=2,
               text="SmartWatch X1 保外换屏299元，含配件和人工费，不含来回运费。电话400-XXX-XXXX。")
PLAN = {"action": "search", "resolved_question": "SmartWatch X1 保外换屏费用和运费", "queries": ["X1 换屏"]}
ASSESS = {"action": "answer"}
BAD = {"claims": [{"text": "请拨打400-XXX-XXXX咨询运费。", "evidence_ids": ["price"]}]}
GOOD = {"claims": [{"text": "SmartWatch X1 保外换屏299元，含配件和人工费，不含来回运费。", "evidence_ids": ["price"]}]}


def message(text):
    return SimpleNamespace(content=text, usage_metadata={"total_tokens": 4})


class PhonePolicyTests(unittest.TestCase):
    def test_placeholder_formats_and_unicode_variants(self):
        for phone in ("400-XXX-XXXX", "800 xxx xxxx", "138****8888", "010-XXXXXXXX", "０１０－ＸＸＸＸＸＸＸＸ",
                      "400—XXX—XXXX", "400-???-????", "138 XXXX 8888", "400-×××-××××"):
            with self.subTest(phone=phone):
                self.assertTrue(answer_issues("联系" + phone + "咨询"))
                self.assertNotIn(phone, display_excerpt(phone))

    def test_normal_numbers_models_prices_and_markdown_are_not_blocked(self):
        for text in ("电话400-123-4567", "电话13812345678", "010-12345678", "**4001234567**",
                     "**0101234567**", "SmartWatch X1 价格299元", "版本V2.3.1延长1天", "电话未提供"):
            with self.subTest(text=text):
                self.assertEqual(answer_issues(text), [])
                self.assertEqual(display_excerpt(text), text)

    def test_citation_redacts_before_truncation_and_preserves_original_evidence(self):
        doc = DOC.model_copy(update={"text": "a" * 343 + "400-XXX-XXXX"})
        citation = doc.citation()
        self.assertNotIn("400-XXX", citation["excerpt"])
        self.assertIn("占位电话", citation["excerpt"])
        self.assertEqual(doc.text, "a" * 343 + "400-XXX-XXXX")
        self.assertEqual(citation["evidence_id"], "price")


class AnswerPolicyFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ConversationStore(Path(self.tmp.name) / "history.db")
        patcher = patch("backend.config.TRACE_DIR", str(Path(self.tmp.name) / "traces"))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def classic(self, replies, **kwargs):
        client = MagicMock()
        client.ainvoke = AsyncMock(side_effect=[message(reply) if isinstance(reply, str) else reply for reply in replies])
        with patch("backend.services.llm.load_llm", return_value=client):
            result = await answer_question("那运费呢？", "test", "classic", store=self.store,
                                           model=FakeModel({"query": "X1 运费", "pricing_intent": "other"}, {
                                               "facts_supported": True, "scope_respected": True,
                                               "clarification_appropriate": True, "obligations_supported": True}),
                                           tools=FakeTools([DOC]),
                                           include_debug=True, **kwargs)
        return result, client

    async def test_classic_repairs_once_and_only_saves_corrected_text(self):
        self.store.save_turn("test", "earlier", "SmartWatch X1 换屏多少钱", "保外299元。", {})
        result, client = await self.classic(["请拨打400-XXX-XXXX。", "不含来回运费，资料未提供可用电话号码。"])
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["usage"]["llm_calls"], 4)
        self.assertEqual(client.ainvoke.await_count, 2)
        payload = json.loads(client.ainvoke.call_args_list[1].args[0][1][1])
        self.assertTrue(payload["repair_issues"])
        self.assertIn("SmartWatch X1", json.dumps(payload["history"], ensure_ascii=False))
        self.assertEqual(payload["evidence"][0]["text"], DOC.text)
        self.assertNotIn("400-XXX", json.dumps(self.store.load("test")[0], ensure_ascii=False))

    async def test_classic_repeated_placeholder_stops_at_two_generations(self):
        result, client = await self.classic(["400-XXX-XXXX", "400-XXX-XXXX"])
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(client.ainvoke.await_count, 2)
        self.assertNotIn("400-XXX", result["answer"])

    async def test_classic_clean_response_has_one_validation_without_regeneration(self):
        result, client = await self.classic(["X1 保外换屏299元，不含运费。"])
        self.assertEqual(result["usage"]["llm_calls"], 3)
        self.assertEqual(client.ainvoke.await_count, 1)

    async def test_classic_repair_obeys_existing_call_budget(self):
        with patch("backend.config.AGENT_MAX_LLM_CALLS", 2):
            result, client = await self.classic(["400-XXX-XXXX", "正确答案"])
        self.assertEqual(result["exit_reason"], "llm_budget")
        self.assertEqual(client.ainvoke.await_count, 1)

    async def test_classic_repair_transport_failure_is_not_retried(self):
        result, client = await self.classic(["400-XXX-XXXX", ConnectionError("secret")])
        self.assertEqual(result["exit_reason"], "model_error")
        self.assertEqual(client.ainvoke.await_count, 2)
        self.assertEqual(self.store.load("test"), ([], {}))

    async def agent(self, *responses, question="SmartWatch X1 换屏费用和运费？"):
        model = FakeModel(*responses)
        result = await answer_question(question, "test", "agentic", store=self.store,
                                       model=model, tools=FakeTools([DOC]), include_debug=True)
        return result, model

    async def test_agent_placeholder_repair_skips_support_verdict_until_clean(self):
        result, model = await self.agent(PLAN, ASSESS, BAD, GOOD, {"supported": True})
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["usage"]["llm_calls"], 5)
        self.assertTrue(model.payloads[3]["repair_issues"])
        self.assertEqual(result["validation_feedback"][0]["source"], "program")
        self.assertNotIn("400-XXX", result["answer"])
        self.assertNotIn("400-XXX", result["citations"][0]["excerpt"])
        self.assertIn("400-XXX", result["evidence"][0]["text"])

    async def test_agent_repeated_placeholder_exhausts_single_repair(self):
        result, _ = await self.agent(PLAN, ASSESS, BAD, BAD)
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(result["usage"]["llm_calls"], 4)
        self.assertEqual(result["citations"], [])

    async def test_scope_verdict_repair_receives_question_and_can_keep_necessary_conditions(self):
        unsafe = {"claims": [{"text": "屏幕299元，电池149元，所有产品适用。", "evidence_ids": ["price"]}]}
        result, model = await self.agent(PLAN, ASSESS, unsafe,
                                        {"supported": False, "issues": ["价格必须说明适用型号，不得扩大至全部产品。"]},
                                        GOOD, {"supported": True})
        self.assertEqual(result["status"], "answered")
        self.assertEqual(model.payloads[3]["question"], PLAN["resolved_question"])
        self.assertEqual(model.payloads[3]["user_question"], "SmartWatch X1 换屏费用和运费？")
        self.assertEqual(result["validation_feedback"][0]["source"], "model")
        self.assertIn("适用型号", model.payloads[4]["repair_issues"][0])
        self.assertIn("不含来回运费", result["answer"])

    async def test_explicit_version_question_is_not_keyword_blocked(self):
        draft = {"claims": [{"text": "V2.3.1典型续航延长约1天。", "evidence_ids": ["price"]}]}
        result, _ = await self.agent(PLAN, ASSESS, draft, {"supported": True}, question="V2.3.1更新改变了多少续航？")
        self.assertEqual(result["status"], "answered")
        self.assertIn("V2.3.1", result["answer"])

    async def test_feedback_is_debug_only_and_not_plaintext_in_traces(self):
        issue = "测试资料型号适用范围不明，需要限定型号。"
        result = await answer_question("保外费用？", "test", "agentic", store=self.store,
                                       model=FakeModel(PLAN, ASSESS, GOOD, {"supported": False, "issues": [issue]},
                                                       GOOD, {"supported": True}), tools=FakeTools([DOC]))
        self.assertNotIn("validation_feedback", result)
        trace = json.loads((Path(self.tmp.name) / "traces" / (result["trace_id"] + ".json")).read_text(encoding="utf-8"))
        self.assertNotIn(issue, json.dumps(trace, ensure_ascii=False))
        failed = next(row for row in trace["events"] if row["node"] == "validate" and not row["supported"])
        self.assertEqual(failed["issue_source"], "model")
        self.assertEqual(failed["issue_count"], 1)


if __name__ == "__main__":
    unittest.main()
