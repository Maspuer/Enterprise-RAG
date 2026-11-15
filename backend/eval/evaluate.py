"""Evaluate the public chat flow with isolated sessions and immutable reports."""
import argparse
import asyncio
import json
import math
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from backend import config
from backend.eval.metrics import hit_rate, mrr, keyword_coverage, faithfulness, answer_relevance
from backend.eval.metrics import evidence_requirement_scores, REQUIREMENT_METRICS
from backend.services.chat import answer_question
from backend.services.conversation import ConversationStore
from backend.eval.schemas import load_dataset, DATASET_PATH, REPORT_SCHEMA_VERSION
from backend.eval.behavior import score_behavior, BEHAVIOR_METRICS
from backend.eval.provenance import fingerprint, run_identity, index_snapshot, comparison_reasons
from backend.eval.judge import judge_answer

REPORT_DIR = Path(__file__).with_name("reports")


async def evaluate_one(item, *, mode, store, session_id, judge=True):
    start = time.monotonic()
    response = await answer_question(item["question"], session_id, mode, store=store, include_debug=True)
    elapsed = time.monotonic() - start
    evidence = response.get("evidence", [])
    batches = response.get("retrieval_batches", [])
    ranked = [e for batch in batches if batch["kind"] == "search" for e in batch["results"]]
    sources = list(dict.fromkeys(e["source"] for e in ranked))
    documents = list(dict.fromkeys(e["document_id"] for e in ranked))
    chunks = list(dict.fromkeys(e["chunk_id"] for e in ranked))
    context_chunks = {e["chunk_id"] for e in evidence}
    context_documents = list(dict.fromkeys(e["document_id"] for e in evidence))
    context_sources = list(dict.fromkeys(e["source"] for e in evidence))
    expected = item.get("expected_document_ids", item.get("expected_sources", []))
    normalize = "expected_document_ids" not in item
    retrieved = documents if "expected_document_ids" in item else sources
    answer = response["answer"]
    citations = response.get("citations", [])
    result = {
        "question": item["question"], "expected_answer": item.get("expected_answer"),
        "actual_answer": answer, "status": response["status"],
        "execution_success": response["status"] != "error",
        "validation_rejected": response.get("exit_reason") == "validation_failed",
        "semantic_correctness": None, "complex_task_completed": None,
        "exit_reason": response.get("exit_reason"), "trace_id": response["trace_id"],
        "session_id": session_id, "retrieved_sources": sources,
        "retrieved_document_ids": documents, "retrieved_chunk_ids": chunks,
        "expected_sources": item.get("expected_sources", []),
        "expected_document_ids": item.get("expected_document_ids", []),
        "expected_chunk_ids": item.get("expected_chunk_ids", []),
        "retrieval_batches": batches,
        "retrieval_metric_scope": "search_call_order_first_occurrence",
        "context_document_ids": context_documents,
        "context_hit_rate": hit_rate(context_documents if "expected_document_ids" in item else context_sources,
                                     expected, normalize=normalize) if expected else None,
        "document_metric_key": "document_id" if "expected_document_ids" in item else "filename",
        "hit_rate": hit_rate(retrieved, expected, normalize=normalize) if expected else None,
        "mrr": mrr(retrieved, expected, normalize=normalize) if expected else None,
        "chunk_hit_rate": hit_rate(chunks, item["expected_chunk_ids"], normalize=False) if item.get("expected_chunk_ids") else None,
        "keyword_coverage": keyword_coverage(answer, item["keywords"]) if item.get("keywords") else None,
        **score_behavior(item, response),
        **evidence_requirement_scores(item.get("required_evidence_groups", []), ranked, evidence),
        # ID existence does not establish semantic support.
        "citation_id_validity": sum(c["evidence_id"] in context_chunks for c in citations) / len(citations) if citations else None,
        "citations": citations, "evidence": evidence, "usage": response.get("usage", {}),
        "validation_feedback": response.get("validation_feedback", []),
        "elapsed_sec": round(elapsed, 4), "faithfulness": None, "answer_relevance": None, "judge_errors": [],
    }
    result.update(reference_correctness=None, judge_usage={"llm_calls": 0, "total_tokens": None, "elapsed_sec": 0}, judge_elapsed_sec=0)
    if judge and response["status"] != "error":
        result.update(await judge_answer(item["question"], answer, evidence, item.get("expected_answer")))
    return result


def summarize(results):
    summary = {"total": len(results), "scored_counts": {}, "scored_samples": {}}
    def record_samples(key, rows):
        summary["scored_counts"][key] = len(rows)
        summary["scored_samples"][key] = sorted(
            f"{r.get('case_index', index)}:{r.get('turn_index', 0)}" for index, r in rows)

    for key in ("hit_rate", "mrr", "chunk_hit_rate", "context_hit_rate", "keyword_coverage", "faithfulness",
                "answer_relevance", "reference_correctness", "elapsed_sec", "judge_elapsed_sec", "citation_id_validity",
                *BEHAVIOR_METRICS, *REQUIREMENT_METRICS):
        rows = [(i, r) for i, r in enumerate(results) if r.get(key) is not None]
        values = [r[key] for _, r in rows]
        summary["avg_" + key] = sum(values) / len(values) if values else None
        record_samples(key, rows)
    latencies = sorted(r["elapsed_sec"] for r in results)
    summary["p95_elapsed_sec"] = latencies[math.ceil(len(latencies) * .95) - 1]
    summary["failure_rate"] = sum(r["status"] == "error" for r in results) / len(results)
    summary["status_counts"] = {status: sum(r["status"] == status for r in results)
                                for status in ("answered", "needs_clarification", "insufficient_evidence", "error")}
    summary["validation_rejections"] = sum(r.get("exit_reason") == "validation_failed" for r in results)
    summary["judge_failures"] = sum(len(r.get("judge_errors", [])) for r in results)
    for key in ("llm_calls", "total_tokens"):
        values = [r.get("judge_usage", {}).get(key) for r in results]
        summary["judge_total_" + key] = sum(values) if all(v is not None for v in values) else None
    for key in ("p95_elapsed_sec", "failure_rate"):
        record_samples(key, list(enumerate(results)))
    for key in ("llm_calls", "tool_calls", "total_tokens"):
        values = [r["usage"].get(key) for r in results]
        summary["avg_" + key] = sum(values) / len(values) if all(v is not None for v in values) else None
        record_samples(key, [(i, r) for i, r in enumerate(results) if r["usage"].get(key) is not None])
    return summary


async def run_evaluation_async(dataset_path=DATASET_PATH, *, mode=None, judge=True, report_dir=REPORT_DIR):
    mode = mode or config.RAG_MODE
    if mode not in ("classic", "agentic"):
        raise ValueError("Invalid evaluation mode")
    dataset = load_dataset(dataset_path)
    identity_before = run_identity(judge)
    index_before = await asyncio.to_thread(index_snapshot)
    run_id, results = uuid4().hex, []
    with tempfile.TemporaryDirectory(prefix="rag-eval-") as root:
        store = ConversationStore(Path(root) / "history.db")
        for index, item in enumerate(dataset):
            session_id = f"eval-{run_id}-{index}"
            for turn_index, turn in enumerate(item.get("turns", [item])):
                result = await evaluate_one(turn, mode=mode, store=store, session_id=session_id, judge=judge)
                result.update(case_index=index, turn_index=turn_index)
                results.append(result)
    identity_after = run_identity(judge)
    index_after = await asyncio.to_thread(index_snapshot)
    reasons = comparison_reasons(index_before, index_after, identity_before, identity_after)
    report = {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "run_id": run_id, "mode": mode, "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "configuration": identity_before["configuration"],
        "dataset_sha256": fingerprint(dataset),
        "baseline": {"comparison_ready": not reasons, "reasons": reasons,
                     "before": identity_before, "after": identity_after,
                     "index_before": index_before, "index_after": index_after},
        "summary": summarize(results), "details": results,
    }
    output = Path(report_dir)
    output.mkdir(parents=True, exist_ok=True)
    with (output / f"{mode}-{run_id}.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return report


def run_evaluation(dataset_path=DATASET_PATH, **kwargs):
    return asyncio.run(run_evaluation_async(dataset_path, **kwargs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=DATASET_PATH)
    parser.add_argument("--mode", choices=("classic", "agentic"), default=config.RAG_MODE)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--report-dir", default=str(REPORT_DIR))
    args = parser.parse_args()
    report = run_evaluation(args.dataset, mode=args.mode, judge=not args.no_judge, report_dir=args.report_dir)
    print(json.dumps({"run_id": report["run_id"], "summary": report["summary"]}, ensure_ascii=False, indent=2))
