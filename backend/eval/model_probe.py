"""Small model preflight; remote calls require an explicit --live-llm flag."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from backend import config
from backend.agent import prompts
from backend.agent.schemas import Plan, Assessment, Draft, Verdict, Evidence
from backend.agent.state import Runtime, BudgetExceeded
from backend.services.errors import ServiceFailure
from backend.services.llm import StructuredModel


def cached_snapshot(model_name):
    """Presence only: this does not verify complete weights or load a model."""
    if Path(model_name).is_dir():
        return {"status": "local_directory_present"}
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    try:
        path = snapshot_download(model_name, local_files_only=True,
                                 cache_dir=os.environ.get("SENTENCE_TRANSFORMERS_HOME") or None)
        return {"status": "snapshot_present", "revision": Path(path).name}
    except LocalEntryNotFoundError:
        return {"status": "cache_missing"}
    except Exception as exc:
        return {"status": "check_error", "error_type": type(exc).__name__}


def preflight():
    return {"llm_key_configured": bool(config.DEEPSEEK_API_KEY and config.DEEPSEEK_API_KEY != "sk-your-key-here"),
            "endpoint_sha256": hashlib.sha256(config.DEEPSEEK_BASE_URL.encode()).hexdigest(),
            "embedding": cached_snapshot(config.EMBEDDING_MODEL),
            "reranker": cached_snapshot(config.RERANKER_MODEL),
            "weight_inference_verified": False}


def exception_types(exc):
    """Retain diagnostic categories without messages, URLs, credentials or bodies."""
    result, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        result.append(type(exc).__name__)
        exc = exc.__cause__ or exc.__context__
    return result


async def probe_structured_model(*, model=None):
    runtime = Runtime(uuid4().hex)
    runtime.deadline = min(runtime.deadline, time.monotonic() + 90)
    result = {"status": "failed", "checks": [], "usage": None}
    if model is None and not (config.DEEPSEEK_API_KEY and config.DEEPSEEK_API_KEY != "sk-your-key-here"):
        result.update(reason="missing_api_key", usage=runtime.usage())
        return result
    model = model or StructuredModel()
    question = "内部测试设备 QX-TEST 的指示灯是什么颜色？"
    evidence = Evidence(chunk_id="probe-light", document_id="probe-doc", source="synthetic-probe.txt",
                        text="这是一条合成测试资料。内部测试设备 QX-TEST 的指示灯是蓝色。")
    payload = {"question": question, "user_question": question, "history": [], "pending": {},
               "subquestions": [question], "evidence": [evidence.model_dump()],
               "missing_information": []}
    stage = "Plan"
    try:
        async with asyncio.timeout(max(0, runtime.deadline - time.monotonic())):
            plan = await model.call(Plan, prompts.PLAN, {"question": question, "history": [], "pending": {}}, runtime)
            if plan.action != "search":
                raise ValueError("Unexpected plan action")
            result["checks"].append({"schema": stage, "passed": True})
            stage = "Assessment"
            assessment = await model.call(Assessment, prompts.ASSESS, {**payload, "previous_queries": [question]}, runtime)
            if assessment.action != "answer":
                raise ValueError("Unexpected assessment action")
            result["checks"].append({"schema": stage, "passed": True})
            stage = "Draft"
            draft = await model.call(Draft, prompts.GENERATE, {**payload, "repair_issues": []}, runtime)
            if (any(cid != evidence.chunk_id for claim in draft.claims for cid in claim.evidence_ids)
                    or not any("蓝色" in claim.text for claim in draft.claims)):
                raise ValueError("Unexpected draft evidence or content")
            result["checks"].append({"schema": stage, "passed": True})
            stage = "Verdict"
            verdict = await model.call(Verdict, prompts.VALIDATE, {**payload, "draft": draft.model_dump()}, runtime)
            if verdict.failure_issues:
                raise ValueError("Unexpected verdict")
            result["checks"].append({"schema": stage, "passed": True})
            runtime.remaining()
        result["status"] = "passed"
    except Exception as exc:
        reason = (exc.code if isinstance(exc, ServiceFailure) else
                  "budget_exceeded" if isinstance(exc, BudgetExceeded) else
                  "probe_timeout" if isinstance(exc, TimeoutError) else
                  "unexpected_result" if isinstance(exc, ValueError) else "probe_error")
        result.update(reason=reason, failed_schema=stage, error_types=exception_types(exc))
    result["usage"] = runtime.usage()
    return result


async def run_probe(*, live_llm=False, report_dir=None):
    report = {"probe_schema_version": 1, "run_id": uuid4().hex,
              "created_at": datetime.now(timezone.utc).isoformat(),
              "kind": "model_preflight", "model": config.DEEPSEEK_MODEL,
              "versions": {name: version(name) for name in ("torch", "transformers", "sentence-transformers", "langchain-openai")},
              "preflight": preflight(), "live_llm": {"status": "not_run"}}
    if live_llm:
        report["live_llm"] = await probe_structured_model()
    if report_dir is not None:
        root = Path(report_dir)
        root.mkdir(parents=True, exist_ok=True)
        with (root / f"model-probe-{report['run_id']}.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-llm", action="store_true", help="Send fixed synthetic data; 4 checks, at most 8 model attempts")
    parser.add_argument("--report-dir", help="Optionally save a new uniquely named probe report")
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(run_probe(live_llm=args.live_llm, report_dir=args.report_dir))
    except Exception as exc:
        print(json.dumps({"status": "error", "error_types": exception_types(exc)}))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if args.live_llm and report["live_llm"]["status"] != "passed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
