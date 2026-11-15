import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch
from pydantic import ValidationError
from backend.eval.selection import Selection, run_budget
from backend.eval.paired import evaluate_pair
from backend.eval.judge import judge_answer


class ExpandedEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_alternating_repetitions_keep_all_failures_and_unknown_costs(self):
        count = 0
        async def runner(*args, mode, **kwargs):
            nonlocal count
            count += 1
            return {"mode": mode, "run_id": str(count), "details": [{"status": "error" if count == 2 else "answered",
                    "usage": {"llm_calls": 2, "tool_calls": 1, "total_tokens": None if count==2 else 10}}]}
        verify = Mock()
        result = await evaluate_pair("d", "out", verify, runner=runner,
            comparator=Mock(return_value={"comparable":True}), repetitions=2)
        self.assertEqual([row["order"] for row in result["pairs"]], [["classic","agentic"],["agentic","classic"]])
        self.assertEqual(result["error_turns"]["agentic"], 1)
        self.assertEqual(result["status"], "completed_with_errors")
        self.assertEqual(result["qa_cost_totals"]["llm_calls"], 8)
        self.assertIsNone(result["qa_cost_totals"]["total_tokens"])
        self.assertIsNone(result["semantic_quality_passed"])
        self.assertEqual(verify.call_count, 8)

    def test_selection_and_budget_are_strict_and_do_not_guess_tokens(self):
        base = {"case_indices":[1,2],"max_qa_calls":80,"dataset_sha256":"a"*64,"notes":"local"}
        for values in ({"case_indices":[1,1]},{"case_indices":[True]},{"repetitions":0},{"first_mode":"other"}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Selection.model_validate({**base,**values})
        budget=run_budget(2,2,10,1800,90)
        self.assertEqual(budget["qa_calls_upper_bound"],80)
        self.assertIsNone(budget["total_tokens"])

    async def test_judge_counts_reference_check_and_failed_attempt_separately(self):
        client=MagicMock()
        client.ainvoke=AsyncMock(side_effect=[SimpleNamespace(content="1",usage_metadata={"total_tokens":7}),
            SimpleNamespace(content="invalid",usage_metadata={"total_tokens":5}),
            SimpleNamespace(content="0.5",usage_metadata={"total_tokens":9})])
        with patch("backend.services.llm.load_llm",return_value=client):
            result=await judge_answer("q","a",[{"text":"source"}],"reference with conditions")
        self.assertEqual(result["judge_usage"]["llm_calls"],3)
        self.assertEqual(result["judge_usage"]["total_tokens"],21)
        self.assertEqual(result["reference_correctness"],.5)
        self.assertIsNone(result["answer_relevance"])
        self.assertEqual(len(result["judge_errors"]),1)
        self.assertIn("reference with conditions",client.ainvoke.call_args.args[0][1][1])

    async def test_judge_input_budget_and_timeout_keep_unknown_usage(self):
        with patch("backend.config.MAX_LLM_INPUT_BYTES",1), patch("backend.services.llm.load_llm") as load:
            result=await judge_answer("q","a",[],"r")
        load.assert_not_called()
        self.assertEqual(result["judge_usage"]["llm_calls"],0)
        self.assertEqual(len(result["judge_errors"]),3)
        client=MagicMock()
        client.ainvoke=AsyncMock(side_effect=TimeoutError())
        with patch("backend.services.llm.load_llm",return_value=client):
            result=await judge_answer("q","a",[])
        self.assertEqual(result["judge_usage"]["llm_calls"],2)
        self.assertIsNone(result["judge_usage"]["total_tokens"])
