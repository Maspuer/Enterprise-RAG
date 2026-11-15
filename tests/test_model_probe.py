import asyncio
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.eval.model_probe import cached_snapshot, main, probe_structured_model, run_probe
from backend.services.errors import ServiceFailure
from test_agent_flow import FakeModel


RESPONSES = [
    {"action": "search", "resolved_question": "QX-TEST 指示灯颜色", "queries": ["QX-TEST 指示灯"]},
    {"action": "answer"},
    {"claims": [{"text": "指示灯是蓝色。", "evidence_ids": ["probe-light"]}]},
    {"supported": True},
]


class ModelProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_four_schemas_pass_with_fixed_synthetic_data(self):
        model = FakeModel(*RESPONSES)
        report = await probe_structured_model(model=model)
        self.assertEqual(report["status"], "passed")
        self.assertEqual([row["schema"] for row in report["checks"]], ["Plan", "Assessment", "Draft", "Verdict"])
        self.assertEqual(report["usage"]["llm_calls"], 4)
        self.assertEqual(model.payloads[0]["history"], [])
        self.assertEqual(model.payloads[1]["user_question"], model.payloads[0]["question"])
        self.assertEqual(model.payloads[3]["history"], [])
        self.assertEqual(model.payloads[1]["evidence"][0]["source"], "synthetic-probe.txt")
        self.assertNotIn("指示灯", json.dumps(report, ensure_ascii=False))

    async def test_unknown_citation_stops_before_verdict(self):
        invalid = {"claims": [{"text": "指示灯是蓝色。", "evidence_ids": ["invented"]}]}
        report = await probe_structured_model(model=FakeModel(*RESPONSES[:2], invalid))
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failed_schema"], "Draft")
        self.assertEqual(report["usage"]["llm_calls"], 3)

    async def test_valid_json_with_wrong_behavior_fails(self):
        report = await probe_structured_model(model=FakeModel({"action": "greet", "resolved_question": "q"}))
        self.assertEqual(report["reason"], "unexpected_result")
        self.assertEqual(report["failed_schema"], "Plan")

    async def test_real_parser_retries_are_bounded_to_eight_attempts(self):
        client = MagicMock()
        client.bind.return_value = client
        messages = []
        for value in RESPONSES:
            messages.extend([SimpleNamespace(content="invalid", usage_metadata={"total_tokens": 2}),
                             SimpleNamespace(content=json.dumps(value), usage_metadata={"total_tokens": 2})])
        client.ainvoke = AsyncMock(side_effect=messages)
        with patch("backend.config.DEEPSEEK_API_KEY", "test-only"), \
                patch("backend.services.llm.load_llm", return_value=client), \
                patch("backend.config.AGENT_MAX_LLM_CALLS", 8):
            report = await probe_structured_model()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(client.ainvoke.await_count, 8)
        self.assertEqual(report["usage"]["total_tokens"], 16)

    async def test_probe_respects_total_timeout(self):
        model = SimpleNamespace(call=AsyncMock(side_effect=lambda *a: None))
        async def slow(*args):
            await asyncio.sleep(1)
        model.call.side_effect = slow
        with patch("backend.config.AGENT_TOTAL_TIMEOUT_SECONDS", .01):
            report = await probe_structured_model(model=model)
        self.assertEqual(report["reason"], "probe_timeout")
        self.assertEqual(report["failed_schema"], "Plan")

    async def test_failure_chain_records_types_without_secret_messages(self):
        async def fail(*args):
            try:
                raise ConnectionError("private-api-key https://private-host")
            except ConnectionError as exc:
                raise ServiceFailure("model_error") from exc
        report = await probe_structured_model(model=SimpleNamespace(call=fail))
        self.assertEqual(report["error_types"], ["ServiceFailure", "ConnectionError"])
        self.assertNotIn("private", json.dumps(report))

    async def test_default_does_not_call_remote_and_reports_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as root, \
                patch("backend.eval.model_probe.preflight", return_value={"weight_inference_verified": False}), \
                patch("backend.eval.model_probe.probe_structured_model", AsyncMock()) as live:
            first = await run_probe(report_dir=root)
            second = await run_probe(report_dir=root)
            live.assert_not_called()
            self.assertEqual(first["live_llm"]["status"], "not_run")
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(len(list(Path(root).glob("model-probe-*.json"))), 2)


class ModelProbePreflightTests(unittest.TestCase):
    def test_cache_check_is_offline_and_respects_custom_cache(self):
        with patch.dict("os.environ", {"SENTENCE_TRANSFORMERS_HOME": "custom-cache"}), \
                patch("huggingface_hub.snapshot_download", return_value="cache/snapshots/revision") as download:
            self.assertEqual(cached_snapshot("BAAI/probe")["status"], "snapshot_present")
            download.assert_called_once_with("BAAI/probe", local_files_only=True, cache_dir="custom-cache")
        from huggingface_hub.errors import LocalEntryNotFoundError
        with patch("huggingface_hub.snapshot_download", side_effect=LocalEntryNotFoundError("private")):
            self.assertEqual(cached_snapshot("BAAI/probe"), {"status": "cache_missing"})
        with tempfile.TemporaryDirectory() as root, patch("huggingface_hub.snapshot_download") as download:
            self.assertEqual(cached_snapshot(root)["status"], "local_directory_present")
            download.assert_not_called()

    def test_cli_missing_key_fails_without_client_creation(self):
        output = io.StringIO()
        with patch("backend.eval.model_probe.preflight", return_value={}), \
                patch("backend.config.DEEPSEEK_API_KEY", ""), \
                patch("backend.services.llm.load_llm") as load, contextlib.redirect_stdout(output):
            self.assertEqual(main(["--live-llm"]), 2)
            load.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["live_llm"]["reason"], "missing_api_key")


if __name__ == "__main__":
    unittest.main()
