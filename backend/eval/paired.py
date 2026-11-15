"""Preflight a small frozen comparison; --live sends selected business evidence to the configured LLM."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4

from backend.eval.local_acceptance import isolated_environment
from backend.eval.schemas import load_dataset
from backend.eval.review import check_review
from scripts.prepare_local_models import MANIFEST, model_directory, no_links, prepare, save_report

ROOT = Path(__file__).resolve().parents[2]
CASES = (1, 2, 3, 41, 42, 44)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select_cases(dataset, review, indices=CASES):
    if not indices or len(set(indices)) != len(indices):
        raise ValueError("Invalid selection")
    reviewed = {(row["case_index"], row["turn_index"]): row["status"] for row in review["turns"]}
    selected, mapping = [], []
    for subset_index, index in enumerate(indices):
        if type(index) is not int or not 0 <= index < len(dataset):
            raise ValueError("Invalid case index")
        item = dataset[index]
        for turn_index, _ in enumerate(item.get("turns", [item])):
            status = reviewed.get((index, turn_index))
            if status not in {"source_checked", "behavior_only"}:
                raise ValueError("Selection contains unreviewed or pending turns")
            mapping.append({"subset_case_index": subset_index, "original_case_index": index,
                            "turn_index": turn_index, "review_status": status})
        selected.append(item)
    return selected, mapping


def verify_acceptance(acceptance, index_dir, files, knowledge_dir):
    run_id = acceptance.get("run_id", "")
    index = acceptance.get("index", {})
    if (acceptance.get("kind") != "local_model_acceptance" or acceptance.get("status") != "passed"
            or not re.fullmatch("[0-9a-f]{32}", run_id)
            or acceptance.get("inference", {}).get("status") != "passed"
            or index.get("status") != "passed" or not index.get("reopened_in_separate_process")
            or index.get("collection") != "acceptance_" + run_id):
        raise ValueError("Invalid acceptance record")
    index_dir = no_links(index_dir)
    if (index_dir.name != "chroma" or index_dir.parent.name != run_id
            or not (index_dir / "chroma.sqlite3").is_file()):
        raise ValueError("Expected existing isolated acceptance index")
    recorded = acceptance.get("model_files", {})
    if (files.get("status") != "verified" or recorded.get("manifest_sha256") != files["manifest_sha256"]
            or recorded.get("models") != files["models"]):
        raise ValueError("Model files differ from acceptance")
    source_root = no_links(knowledge_dir)
    inputs = acceptance.get("inputs", [])
    names = [row["name"] for row in inputs]
    if not names or len(names) != len(set(names)):
        raise ValueError("Invalid accepted inputs")
    for row in inputs:
        if Path(row["name"]).name != row["name"] or "/" in row["name"] or "\\" in row["name"]:
            raise ValueError("Invalid input filename")
        if sha256(no_links(source_root / row["name"])) != row["sha256"]:
            raise ValueError("Knowledge source changed")
    return index_dir


def require_snapshot(actual, expected):
    if (actual.get("status") != "ready" or not actual.get("versioned")
            or actual.get("sha256") != expected.get("sha256")
            or actual.get("chunk_count") != expected.get("chunk_count")):
        raise ValueError("Acceptance index changed or unavailable")


async def evaluate_pair(dataset_path, directory, verify, *, runner=None, comparator=None, repetitions=1, first_mode="classic"):
    # Dependencies are deferred so preflight never loads the model client.
    if runner is None:
        from backend.eval.evaluate import run_evaluation_async
        runner = run_evaluation_async
    if comparator is None:
        from backend.eval.compare import compare_reports
        comparator = compare_reports
    if type(repetitions) is not int or not 1 <= repetitions <= 5 or first_mode not in ("classic", "agentic"):
        raise ValueError("Invalid run schedule")
    reports, comparisons, pairs = [], [], []
    for repetition in range(repetitions):
        order = (first_mode, "agentic" if first_mode == "classic" else "classic")
        if repetition % 2:
            order = order[::-1]
        pair = {}
        for mode in order:
            verify()
            report = await runner(dataset_path, mode=mode, judge=False, report_dir=directory)
            reports.append(report)
            pair[mode] = report
            verify()
        comparison = comparator(pair["classic"], pair["agentic"])
        comparisons.append(comparison)
        pairs.append({"repetition": repetition + 1, "order": list(order),
                      "reports": {mode: f"{mode}-{report['run_id']}.json" for mode, report in pair.items()},
                      "comparison": comparison})
    comparison = comparisons[0] if repetitions == 1 else {"comparable": all(c["comparable"] for c in comparisons), "pairs": comparisons}
    failures = {mode: sum(row["status"] == "error" for r in reports if r["mode"] == mode for row in r["details"])
                for mode in ("classic", "agentic")}
    rows = [row for r in reports for row in r["details"]]
    costs = {}
    for key in ("llm_calls", "tool_calls", "total_tokens"):
        values = [row.get("usage", {}).get(key) for row in rows]
        costs[key] = sum(values) if all(value is not None for value in values) else None
    return {"reports": pairs[0]["reports"], "pairs": pairs, "qa_cost_totals": costs,
            "semantic_quality_passed": None, "complex_task_completed": None,
            "comparison": comparison, "error_turns": failures,
            "status": "completed" if comparison["comparable"] and not any(failures.values()) else "completed_with_errors"}


def run_pair(*, model_root, acceptance_report, index_dir, output_root, knowledge_dir=ROOT / "knowledge", live=False, selection=None):
    if "backend.config" in sys.modules:
        raise RuntimeError("Run paired evaluation in a fresh process")
    run_id = uuid4().hex
    directory = no_links(Path(output_root) / run_id)
    directory.mkdir(parents=True, exist_ok=False)
    result = {"kind": "paired_evaluation", "schema_version": 1, "run_id": run_id,
              "created_at": datetime.now(timezone.utc).isoformat(), "status": "failed", "live_requested": live}
    stage = "preflight"
    try:
        dataset_path = ROOT / "backend/eval/dataset.json"
        review_path = ROOT / "backend/eval/dataset_review.json"
        acceptance = json.loads(Path(acceptance_report).read_bytes())
        files = prepare(model_root)
        index_dir = verify_acceptance(acceptance, index_dir, files, knowledge_dir)
        review_check = check_review(dataset_path, review_path, knowledge_dir)
        if not review_check["consistent"]:
            raise ValueError("Dataset source review is inconsistent")
        from backend.eval.selection import load_selection, run_budget
        choice = load_selection(selection) if selection else None
        if choice and choice.dataset_sha256 != sha256(dataset_path):
            raise ValueError("Selection dataset changed")
        selected, mapping = select_cases(load_dataset(dataset_path), json.loads(review_path.read_bytes()),
                                         choice.case_indices if choice else CASES)
        subset_path = directory / "dataset.json"
        with subset_path.open("x", encoding="utf-8") as stream:
            json.dump(selected, stream, ensure_ascii=False, indent=2, allow_nan=False)
        result.update(selection=mapping, dataset_sha256=sha256(dataset_path), review_sha256=sha256(review_path),
                      subset_sha256=sha256(subset_path), model_files=files,
                      acceptance_report_sha256=sha256(acceptance_report), index=acceptance["index"]["snapshot"],
                      timing_scope="warm_local_models; classic_then_agentic; no_judge")
        manifest = json.loads(MANIFEST.read_bytes())
        models = {role: model_directory(model_root, spec) for role, spec in manifest["models"].items()}
        env = isolated_environment(directory, models, run_id)
        env.update(PERSIST_DIR=str(index_dir), COLLECTION_NAME=acceptance["index"]["collection"],
                   TRACE_DIR=str(directory / "traces"))
        os.environ.update(env)
        from backend.eval.provenance import index_snapshot, run_identity
        from backend import config
        budget = run_budget(len(mapping), choice.repetitions if choice else 1,
                            config.AGENT_MAX_LLM_CALLS, config.LLM_MAX_OUTPUT_TOKENS, config.AGENT_TOTAL_TIMEOUT_SECONDS)
        if choice and budget["qa_calls_upper_bound"] > choice.max_qa_calls:
            raise ValueError("Selection call budget too small for configured worst case")
        result.update(budget=budget, selection_manifest=choice.model_dump() if choice else None,
                      timing_scope="warm_local_models; alternating_pair_order; no_judge")
        require_snapshot(index_snapshot(), result["index"])
        result["identity"] = run_identity(False)
        result["status"] = "preflight_passed"
        if live:
            from backend import config
            if not config.DEEPSEEK_API_KEY or config.DEEPSEEK_API_KEY == "sk-your-key-here":
                raise ValueError("Missing API key")
            stage = "warmup"
            start = time.monotonic()
            from backend.embedding.embedding import get_embedding_model
            from backend.rag.retriever import _get_reranker
            get_embedding_model().embed_query("合成预热问题")
            _get_reranker().predict([["合成预热问题", "合成预热资料"]])
            result["warmup_seconds"] = round(time.monotonic() - start, 3)

            def verify():
                current = prepare(model_root)
                verify_acceptance(acceptance, index_dir, current, knowledge_dir)
                require_snapshot(index_snapshot(), result["index"])
                if (sha256(dataset_path) != result["dataset_sha256"] or sha256(review_path) != result["review_sha256"]
                        or sha256(subset_path) != result["subset_sha256"] or run_identity(False) != result["identity"]):
                    raise ValueError("Comparison inputs changed")

            stage = "evaluate"
            result.update(asyncio.run(evaluate_pair(subset_path, directory, verify,
                repetitions=choice.repetitions if choice else 1, first_mode=choice.first_mode if choice else "classic")))
    except Exception as exc:
        result.update(status="failed", failed_stage=stage, error_type=type(exc).__name__)
    save_report(result, directory)
    return result, directory


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", required=True)
    parser.add_argument("--acceptance-report", required=True)
    parser.add_argument("--index-dir", required=True)
    parser.add_argument("--output-root", default="backend/eval/reports/paired")
    parser.add_argument("--knowledge-dir", default=str(ROOT / "knowledge"))
    parser.add_argument("--live", action="store_true", help="Send selected questions and retrieved business evidence to configured LLM")
    parser.add_argument("--selection", help="Reviewed JSON case list, dataset hash, repeats and conservative call cap")
    args = parser.parse_args(argv)
    try:
        report, directory = run_pair(**vars(args))
        print(json.dumps({"status": report["status"], "directory": str(directory),
                          "failed_stage": report.get("failed_stage"), "error_type": report.get("error_type")}, ensure_ascii=False))
        return 0 if report["status"] in {"preflight_passed", "completed"} else 2
    except Exception as exc:
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
