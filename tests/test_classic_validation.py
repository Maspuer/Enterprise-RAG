"""Control-flow checks with scripted verdicts, not proof of model semantics."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.services.chat import answer_question
from backend.agent.schemas import ClassicVerdict, ClassicRewrite
from backend.services.answer_policy import pricing_issues
from pydantic import ValidationError
from backend.services.conversation import ConversationStore
from test_agent_flow import FakeTools
from test_answer_policy import DOC


ACCEPT = {"facts_supported": True, "scope_respected": True,
          "clarification_appropriate": True, "obligations_supported": True}
REJECT = {**ACCEPT, "scope_respected": False, "issues": ["未提供型号的通用收费问题不应列具体价格。"]}
GENERAL = "现有手表维修资料说明保外维修收取配件费和人工费。"
SPECIFIC = "SmartWatch X1 保外换屏299元，含配件和人工费，不含来回运费。"


class ClassicValidationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = ConversationStore(self.root / "history.db")
        patcher = patch("backend.config.TRACE_DIR", str(self.root / "traces"))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def run_classic(self, question, *responses, debug=True, pricing_intent="other"):
        client = MagicMock()
        client.bind.return_value = client
        outputs = [{"query": "X1 维修", "pricing_intent": pricing_intent}, *responses]
        client.ainvoke = AsyncMock(side_effect=[item if isinstance(item, Exception) else
            SimpleNamespace(content=json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else item,
                            usage_metadata={"total_tokens": 4}) for item in outputs])
        with patch("backend.services.llm.load_llm", return_value=client):
            result = await answer_question(question, "test", "classic", store=self.store,
                                           tools=FakeTools([DOC]), include_debug=debug)
        return result, client

    @staticmethod
    def payload(client, index):
        return json.loads(client.ainvoke.call_args_list[index].args[0][1][1])

    async def test_unknown_model_price_is_repaired_and_revalidated_before_save(self):
        result, client = await self.run_classic("保外维修怎么收费？", "换屏299元。", REJECT, GENERAL, ACCEPT)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["answer"], GENERAL)
        self.assertEqual(result["usage"]["llm_calls"], 5)
        self.assertEqual(result["usage"]["total_tokens"], 20)
        check = self.payload(client, 2)
        self.assertEqual(check["user_question"], "保外维修怎么收费？")
        self.assertEqual(check["history"], [])
        self.assertEqual(check["evidence"][0]["text"], DOC.text)
        self.assertNotIn("query", check)  # rewrite's invented model is not user confirmation
        repair = self.payload(client, 3)
        self.assertEqual(repair["previous_answer"], "换屏299元。")
        self.assertIn(REJECT["issues"][0], repair["repair_issues"])
        self.assertEqual(self.payload(client, 4)["answer"], GENERAL)
        self.assertNotIn("换屏299", json.dumps(self.store.load("test")[0], ensure_ascii=False))

    async def test_current_model_is_preserved_without_repair(self):
        question = "SmartWatch X1 保外换屏多少钱？"
        result, client = await self.run_classic(question, SPECIFIC, ACCEPT)
        self.assertEqual(result["answer"], SPECIFIC)
        self.assertEqual(result["usage"]["llm_calls"], 3)
        self.assertEqual(self.payload(client, 2)["user_question"], question)
        self.assertEqual(result["validation_feedback"], [])

    async def test_historical_model_and_roles_reach_validator(self):
        self.store.save_turn("test", "prior", "我的手表是SmartWatch X1。", "已了解。", {})
        history = self.store.load("test")[0]
        result, client = await self.run_classic("那保外换屏和运费呢？", SPECIFIC, ACCEPT)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(self.payload(client, 2)["history"], history)
        self.assertEqual(result["usage"]["llm_calls"], 3)

    async def test_generic_supported_answer_does_not_force_model_or_prices(self):
        result, client = await self.run_classic("保外维修怎么收费？", GENERAL, ACCEPT)
        self.assertEqual(result["answer"], GENERAL)
        self.assertEqual(client.ainvoke.await_count, 3)

    async def test_assistant_guess_remains_distinguishable_from_user_confirmation(self):
        self.store.save_turn("test", "prior", "手表坏了。", "您可能用的是X1。", {})
        result, client = await self.run_classic("换屏多少钱？", SPECIFIC, REJECT, "请问您的手表型号是什么？", ACCEPT)
        self.assertEqual(result["answer"], "请问您的手表型号是什么？")
        self.assertEqual(self.payload(client, 2)["history"], self.store.load("test")[0][:2])
        self.assertEqual(result["usage"]["llm_calls"], 5)

    async def test_freight_responsibility_correction_is_not_saved_until_accepted(self):
        issue = {**ACCEPT, "obligations_supported": False, "issues": ["不含运费不能推出所有运费由用户承担。"]}
        result, client = await self.run_classic("X1 保外换屏包含运费吗？", "运费全由您承担。", issue, SPECIFIC, ACCEPT)
        self.assertEqual(result["answer"], SPECIFIC)
        self.assertIn(issue["issues"][0], self.payload(client, 3)["repair_issues"])

    async def test_two_rejections_fail_closed_and_feedback_is_not_in_default_trace(self):
        result, client = await self.run_classic("保外收费？", SPECIFIC, REJECT, SPECIFIC, REJECT, debug=False)
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(client.ainvoke.await_count, 5)
        self.assertNotIn("validation_feedback", result)
        trace = (self.root / "traces" / (result["trace_id"] + ".json")).read_text(encoding="utf-8")
        self.assertNotIn(REJECT["issues"][0], trace)
        self.assertNotIn(SPECIFIC, json.dumps(self.store.load("test")[0], ensure_ascii=False))

    async def test_phone_and_semantic_failures_share_one_repair(self):
        result, client = await self.run_classic("保外收费？", "拨打400-XXX-XXXX", SPECIFIC, REJECT)
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(client.ainvoke.await_count, 4)
        self.assertEqual([row["source"] for row in result["validation_feedback"]], ["program", "model"])

    async def test_budget_exhaustion_before_validation_never_releases_draft(self):
        for limit in (2, 4):
            with self.subTest(limit=limit), patch("backend.config.AGENT_MAX_LLM_CALLS", limit):
                result, client = await self.run_classic("保外收费？", SPECIFIC, REJECT, GENERAL, ACCEPT)
                self.assertEqual(result["exit_reason"], "llm_budget")
                self.assertEqual(client.ainvoke.await_count, limit)
                self.assertNotIn("299", result["answer"])

    async def test_validator_transport_failure_not_retried_or_saved(self):
        result, client = await self.run_classic("X1保外收费？", SPECIFIC, ConnectionError("private"))
        self.assertEqual(result["exit_reason"], "model_error")
        self.assertEqual(client.ainvoke.await_count, 3)
        self.assertEqual(self.store.load("test"), ([], {}))
        self.assertNotIn("private", json.dumps(result))

    async def test_validator_invalid_json_gets_only_two_attempts(self):
        result, client = await self.run_classic("X1保外收费？", SPECIFIC, "not JSON", "still invalid")
        self.assertEqual(result["exit_reason"], "model_output_error")
        self.assertEqual(client.ainvoke.await_count, 4)
        self.assertEqual(self.store.load("test"), ([], {}))

    async def test_validation_uses_full_input_budget(self):
        from backend.services.llm import invoke_llm
        async def generate_then_lower_budget(messages, runtime):
            response = await invoke_llm(messages, runtime)
            # Only the newly added validation stage faces this reduced limit.
            limiter = patch("backend.config.MAX_LLM_INPUT_BYTES", 1)
            limiter.start()
            self.addCleanup(limiter.stop)
            return response
        with patch("backend.rag.qa_chain.invoke_llm", side_effect=generate_then_lower_budget):
            result, client = await self.run_classic("X1保外收费？", SPECIFIC, ACCEPT)
        self.assertEqual(result["exit_reason"], "input_budget")
        self.assertEqual(client.ainvoke.await_count, 2)

    async def test_validator_timeout_not_retried(self):
        result, client = await self.run_classic("X1保外收费？", SPECIFIC, asyncio.TimeoutError())
        self.assertEqual(result["exit_reason"], "model_timeout")
        self.assertEqual(client.ainvoke.await_count, 3)
        self.assertEqual(self.store.load("test"), ([], {}))

    async def test_general_fee_amount_is_blocked_before_model_verdict(self):
        result, client = await self.run_classic("保外维修怎么收费？", SPECIFIC, GENERAL, ACCEPT,
                                                pricing_intent="general_fees")
        self.assertEqual(result["answer"], GENERAL)
        self.assertEqual(client.ainvoke.await_count, 4)
        self.assertEqual(result["validation_feedback"][0]["source"], "program")
        self.assertIn("数字报价", self.payload(client, 2)["repair_issues"][0])

    async def test_repair_cannot_reintroduce_prices_in_general_fee_branch(self):
        rejection = {**ACCEPT, "clarification_appropriate": False}
        result, client = await self.run_classic("保外维修怎么收费？", GENERAL + "请提供型号。",
                                                rejection, SPECIFIC, pricing_intent="general_fees")
        self.assertEqual(result["exit_reason"], "validation_failed")
        self.assertEqual(client.ainvoke.await_count, 4)
        self.assertEqual([row["source"] for row in result["validation_feedback"]], ["model", "program"])

    async def test_specific_price_branch_keeps_supported_amount(self):
        result, client = await self.run_classic("X1 保外换屏多少钱？", SPECIFIC, ACCEPT,
                                                pricing_intent="specific_price")
        self.assertEqual(result["answer"], SPECIFIC)
        self.assertEqual(client.ainvoke.await_count, 3)


class ClassicVerdictContractTests(unittest.TestCase):
    def test_each_failed_check_blocks_even_without_issues(self):
        for name in ACCEPT:
            with self.subTest(check=name):
                verdict = ClassicVerdict.model_validate({**ACCEPT, name: False})
                self.assertEqual(len(verdict.failure_issues), 1)
        self.assertEqual(ClassicVerdict.model_validate(ACCEPT).failure_issues, [])

    def test_missing_check_and_non_boolean_are_rejected(self):
        for name in ACCEPT:
            for value in (None, "true", 1):
                with self.subTest(check=name, value=value), self.assertRaises(ValidationError):
                    ClassicVerdict.model_validate({**ACCEPT, name: value})
            with self.assertRaises(ValidationError):
                ClassicVerdict.model_validate({key: val for key, val in ACCEPT.items() if key != name})

    def test_total_verdict_cannot_override_failed_checks_or_issues(self):
        with self.assertRaises(ValidationError):
            ClassicVerdict.model_validate({**ACCEPT, "scope_respected": False, "supported": True})
        self.assertEqual(ClassicVerdict.model_validate({**ACCEPT, "issues": ["条件缺失"]}).failure_issues, ["条件缺失"])

    def test_pricing_intent_is_required_and_bounded(self):
        for intent in (None, "unknown", True):
            with self.subTest(intent=intent), self.assertRaises(ValidationError):
                ClassicRewrite.model_validate({"query": "维修", "pricing_intent": intent})
        with self.assertRaises(ValidationError):
            ClassicRewrite.model_validate({"query": "维修"})

    def test_currency_rule_is_product_independent_and_does_not_block_durations(self):
        for text in ("299元", "１，２００．５０元", "USD 12 美元", "￥ 80", "10至20元", "€19.99", "25 RMB"):
            with self.subTest(text=text):
                self.assertTrue(pricing_issues(text, "general_fees"))
                self.assertFalse(pricing_issues(text, "specific_price"))
        for text in ("收取配件费及人工费", "X1保修1年，续航14天", "V2.3.1"):
            self.assertFalse(pricing_issues(text, "general_fees"))


if __name__ == "__main__":
    unittest.main()
