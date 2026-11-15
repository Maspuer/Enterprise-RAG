"""Non-secret run fingerprints and snapshots of an existing Chroma collection."""
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import platform
from backend import config


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def run_identity(judge):
    # Explicit allowlist; do not serialize config.__dict__, credentials or paths.
    names = ("AGENT_MAX_RETRIEVAL_ROUNDS", "AGENT_MAX_TOOL_CALLS", "AGENT_MAX_LLM_CALLS",
             "AGENT_TOTAL_TIMEOUT_SECONDS", "LLM_TIMEOUT_SECONDS", "TOOL_TIMEOUT_SECONDS",
             "STORAGE_TIMEOUT_SECONDS", "TRACE_TIMEOUT_SECONDS", "MAX_LLM_INPUT_BYTES",
             "LLM_MAX_OUTPUT_TOKENS", "MAX_CONTEXT_TOKENS", "MAX_DOCUMENT_CONTEXT_CHARS",
             "MAX_HISTORY", "MAX_HISTORY_CHARS", "CHUNK_SIZE", "CHUNK_OVERLAP")
    settings = {"model": config.DEEPSEEK_MODEL, "collection": config.COLLECTION_NAME,
                "embedding_model": config.EMBEDDING_MODEL, "embedding_device": config.EMBEDDING_DEVICE,
                "reranker_model": config.RERANKER_MODEL,
                "retrieval_top_k": config.RETRIEVAL_TOP_K, "rerank_final_k": config.RERANK_FINAL_K,
                "judge_enabled": judge, "endpoint_sha256": fingerprint(config.DEEPSEEK_BASE_URL),
                "limits": {name: getattr(config, name) for name in names}}
    packages = {}
    for name in ("langgraph", "langchain-core", "langchain-openai", "langchain-chroma", "chromadb",
                 "langchain-community", "langchain-text-splitters", "langchain-huggingface", "openai",
                 "sentence-transformers", "transformers", "torch", "numpy", "huggingface-hub",
                 "filelock", "pydantic", "pypdf", "docx2txt"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    environment = {"python": platform.python_version(), "platform": platform.system(), "packages": packages}
    root = Path(__file__).resolve().parents[1]
    sources = {str(path.relative_to(root)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
               for path in sorted(root.rglob("*.py"))}
    return {"configuration": settings, "configuration_sha256": fingerprint(settings),
            "environment": environment, "environment_sha256": fingerprint(environment),
            "code_sha256": fingerprint(sources)}


def collection_snapshot(collection):
    """Hash every chunk's text, metadata and vector without reporting their bodies."""
    rows, documents, versioned = [], set(), True
    offset = 0
    while True:
        data = collection.get(limit=256, offset=offset, include=["metadatas", "documents", "embeddings"])
        if not data["ids"]:
            break
        for cid, metadata, text, vector in zip(data["ids"], data["metadatas"], data["documents"], data["embeddings"]):
            metadata = metadata or {}
            complete = all(metadata.get(k) for k in ("document_id", "revision", "content_hash"))
            versioned = versioned and bool(complete)
            if complete:
                documents.add((metadata["document_id"], metadata["revision"], metadata["content_hash"]))
            values = vector.tolist() if hasattr(vector, "tolist") else list(vector)
            rows.append((cid, fingerprint({"metadata": metadata, "text": text, "vector": values})))
        offset += len(data["ids"])
    return {"status": "ready" if rows else "empty", "sha256": fingerprint(sorted(rows)),
            "chunk_count": len(rows), "versioned": versioned,
            "documents": [{"document_id": doc, "revision": revision, "content_hash": digest}
                          for doc, revision, digest in sorted(documents)]}


def index_snapshot():
    # Do not create a new index just to record a baseline; no embedding model loads.
    if not (Path(config.PERSIST_DIR) / "chroma.sqlite3").is_file():
        return {"status": "missing", "sha256": None}
    try:
        import chromadb
        from backend.vector.chroma import index_lock
        with index_lock():
            client = chromadb.PersistentClient(path=str(Path(config.PERSIST_DIR).resolve()))
            collection = client.get_collection(config.COLLECTION_NAME, embedding_function=None)
            return collection_snapshot(collection)
    except Exception as exc:
        return {"status": "unavailable", "sha256": None, "error_type": type(exc).__name__}


def comparison_reasons(before, after, identity_before, identity_after):
    reasons = []
    if before.get("status") != "ready" or after.get("status") != "ready":
        reasons.append("index_not_ready")
    if not before.get("versioned") or not after.get("versioned"):
        reasons.append("index_metadata_incomplete")
    if before.get("sha256") != after.get("sha256"):
        reasons.append("index_changed_during_run")
    for key in ("configuration_sha256", "environment_sha256", "code_sha256"):
        if identity_before[key] != identity_after[key]:
            reasons.append(key + "_changed_during_run")
    return reasons
