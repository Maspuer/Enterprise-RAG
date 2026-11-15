"""Explicit offline BGE inference and isolated persistent index acceptance.

Run in a fresh process. No remote LLM calls; optional knowledge files are read only.
"""
import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from scripts.prepare_local_models import MANIFEST, model_directory, no_links, prepare, save_report

QUESTION = "智能手表如何充电？"
PASSAGES = ["智能手表使用磁吸充电底座充电。", "西红柿炒鸡蛋需要准备鸡蛋和西红柿。"]


def validate_inference(vectors, scores):
    """Finite, normalized, consistent vectors and a minimal ranking smoke check."""
    if len(vectors) != 3 or not vectors[0]:
        raise ValueError("Invalid embedding count")
    dimension = len(vectors[0])
    if any(len(row) != dimension or not all(math.isfinite(v) for v in row)
           or abs(sum(v * v for v in row) - 1) > .002 for row in vectors):
        raise ValueError("Invalid embedding values")
    similarities = [sum(a * b for a, b in zip(vectors[0], row)) for row in vectors[1:]]
    if len(scores) != 2 or not all(math.isfinite(s) for s in scores):
        raise ValueError("Invalid reranker values")
    if similarities[0] <= similarities[1] or scores[0] <= scores[1]:
        raise ValueError("Unexpected synthetic ranking")
    return {"status": "passed", "dimension": dimension, "normalized": True,
            "cosine_similarities": similarities, "reranker_scores": list(scores)}


def isolated_environment(directory, models, run_id):
    """Explicit process-only overrides take precedence over .env defaults."""
    return {"EMBEDDING_MODEL": str(models["embedding"]), "RERANKER_MODEL": str(models["reranker"]),
            "PERSIST_DIR": str(directory / "chroma"), "COLLECTION_NAME": "acceptance_" + run_id,
            "HISTORY_DB": str(directory / "history-unused.sqlite3"), "TRACE_DIR": str(directory / "traces-unused"),
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
            "ANONYMIZED_TELEMETRY": "False", "HF_HOME": str(directory / "hf-unused"),
            "HF_HUB_DISABLE_PROGRESS_BARS": "1", "TOKENIZERS_PARALLELISM": "false"}


def run_acceptance(model_root, output_root, knowledge_dir=None):
    if "backend.config" in sys.modules:
        raise RuntimeError("Run acceptance in a fresh process")
    run_id = uuid4().hex
    directory = no_links(Path(output_root) / run_id)
    directory.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    report = {"kind": "local_model_acceptance", "schema_version": 1, "run_id": run_id,
              "created_at": datetime.now(timezone.utc).isoformat(), "status": "failed",
              "inference": {"status": "not_run"}, "index": {"status": "not_run"}}
    stage = "verify_files"
    try:
        files = prepare(model_root)
        report["model_files"] = files
        if files["status"] != "verified":
            raise ValueError("Unverified weights")
        manifest = json.loads(MANIFEST.read_bytes())
        models = {role: model_directory(model_root, spec) for role, spec in manifest["models"].items()}
        environment = isolated_environment(directory, models, run_id)
        os.environ.update(environment)
        report["versions"] = {name: version(name) for name in
                              ("torch", "sentence-transformers", "transformers", "chromadb", "huggingface-hub")}
        stage = "inference"
        # Exercise the same loaders and normalization used by the application.
        from backend.embedding.embedding import get_embedding_model
        from backend.rag.retriever import _get_reranker, retrieve_evidence
        embedding = get_embedding_model()
        reranker = _get_reranker()
        vectors = [embedding.embed_query(QUESTION), *embedding.embed_documents(PASSAGES)]
        scores = [float(s) for s in reranker.predict([[QUESTION, text] for text in PASSAGES])]
        report["inference"] = validate_inference(vectors, scores)
        stage = "index"
        from backend import config
        from backend.vector.chroma import build_vector_store, get_vector_store
        from backend.eval.provenance import collection_snapshot
        from langchain_core.documents import Document
        synthetic_name = "synthetic_" + run_id
        synthetic = get_vector_store(synthetic_name)
        ids = ["synthetic-charge", "synthetic-food"]
        synthetic.add_documents([Document(page_content=text, metadata={"source": "synthetic.txt"})
                                 for text in PASSAGES], ids=ids)
        hits = synthetic.similarity_search(QUESTION, k=2)
        if len(hits) != 2 or hits[0].page_content != PASSAGES[0]:
            raise ValueError("Synthetic index retrieval failed")
        synthetic_snapshot = collection_snapshot(synthetic._collection)
        report["index"] = {"status": "in_progress", "synthetic_sha256": synthetic_snapshot["sha256"],
                           "synthetic_collection": synthetic_name}
        report["inputs"] = []
        if knowledge_dir is not None:
            source_root = no_links(knowledge_dir)
            if not source_root.is_dir():
                raise ValueError("Knowledge directory missing")
            paths = sorted(p for p in source_root.iterdir() if p.suffix.lower() in {".pdf", ".docx"})
            if not paths:
                raise ValueError("No knowledge documents")
            for path in paths:
                no_links(path)
                before = hashlib.sha256(path.read_bytes()).hexdigest()
                build_vector_store(path)
                if hashlib.sha256(path.read_bytes()).hexdigest() != before:
                    raise ValueError("Input changed during indexing")
                report["inputs"].append({"name": path.name, "sha256": before})
            snapshot = collection_snapshot(get_vector_store()._collection)
            evidence = retrieve_evidence("智能手表的典型续航时间是多久？", top_k=5, final_k=3)
            if not evidence or not snapshot["versioned"] or snapshot["status"] != "ready":
                raise ValueError("Business index not ready")
            report["index"].update(collection=config.COLLECTION_NAME, snapshot=snapshot,
                                    retrieval_smoke={"returned": len(evidence),
                                                     "chunk_ids": [e.chunk_id for e in evidence],
                                                     "sources": [e.source for e in evidence]})
        # A separate process opens disk data with no embedding loader. The hash
        # covers texts, metadata and vectors; not only the collection count.
        stage = "reopen"
        expected = {synthetic_name: synthetic_snapshot["sha256"]}
        if knowledge_dir is not None:
            expected[config.COLLECTION_NAME] = report["index"]["snapshot"]["sha256"]
        code = ("import json,chromadb; from backend.eval.provenance import collection_snapshot; "
                "from backend import config; c=chromadb.PersistentClient(path=config.PERSIST_DIR); "
                "print(json.dumps({n:collection_snapshot(c.get_collection(n,embedding_function=None))['sha256'] "
                "for n in json.loads(__import__('sys').argv[1])}))")
        child = subprocess.run([sys.executable, "-c", code, json.dumps(list(expected))],
                               capture_output=True, text=True, encoding="utf-8", timeout=60)
        if child.returncode or json.loads(child.stdout) != expected:
            raise ValueError("Reopened index differs")
        after = prepare(model_root)
        if after["status"] != "verified" or after["models"] != files["models"]:
            raise ValueError("Model files changed during acceptance")
        report["index"].update(status="passed", reopened_in_separate_process=True)
        report["status"] = "passed"
    except Exception as exc:
        report.update(failed_stage=stage, error_type=type(exc).__name__)
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    save_report(report, directory)
    return report, directory


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-root", required=True)
    parser.add_argument("--output-root", required=True, help="Always creates a new UUID child directory")
    parser.add_argument("--knowledge-dir", help="Optional root PDF/DOCX files; read only, no recursive uploads")
    args = parser.parse_args(argv)
    try:
        report, directory = run_acceptance(args.model_root, args.output_root, args.knowledge_dir)
        print(json.dumps({"status": report["status"], "run_directory": str(directory),
                          "failed_stage": report.get("failed_stage"), "error_type": report.get("error_type")},
                         ensure_ascii=False))
        return 0 if report["status"] == "passed" else 2
    except Exception as exc:
        print(json.dumps({"status": "error", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
