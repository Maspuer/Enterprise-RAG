"""Retrieval keeps rank, scores and stable evidence IDs."""

import hashlib
import threading
from backend import config
from backend.agent.schemas import Evidence

_reranker = None
_model_lock = threading.Lock()


def _get_reranker():
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder(config.RERANKER_MODEL)
    return _reranker


def as_evidence(doc, score=None):
    meta = doc.metadata
    source = str(meta.get("original_filename", meta.get("source", "未知"))).replace("\\", "/").split("/")[-1]
    document_id = meta.get("document_id") or hashlib.sha256(source.casefold().encode()).hexdigest()[:24]
    chunk_id = meta.get("chunk_id") or document_id + ":" + hashlib.sha256(doc.page_content.encode()).hexdigest()[:24]
    page = meta.get("page")
    # Old loader metadata uses zero-based pages; v2 IDs signal display-ready pages.
    if isinstance(page, int) and not meta.get("chunk_id"):
        page += 1
    return Evidence(chunk_id=chunk_id, document_id=document_id, text=doc.page_content,
        source=source, page=page if isinstance(page, int) else None,
        chunk_index=meta.get("chunk_index", 0), section=meta.get("section"), score=score,
        **{k: meta.get(k) for k in ("product", "model", "version", "effective_date")})


def retrieve_documents(query, k=3):
    from backend.vector.chroma import get_vector_store, index_lock
    with index_lock():
        return get_vector_store().similarity_search(query, k=k)


def retrieve_evidence(query, filters=None, top_k=None, final_k=None):
    from backend.vector.chroma import get_vector_store, index_lock
    filters = filters or {}
    if set(filters) - {"product", "model", "version"}:
        raise ValueError("Unsupported retrieval filter")
    where = ({"$and": [{k: v} for k, v in filters.items()]} if len(filters) > 1 else filters) or None
    with index_lock():
        candidates = get_vector_store().similarity_search(query, k=top_k or config.RETRIEVAL_TOP_K, filter=where)
    if not candidates:
        return []
    with _model_lock:
        scores = _get_reranker().predict([[query, doc.page_content] for doc in candidates])
    ranked = sorted(zip(candidates, scores), key=lambda pair: float(pair[1]), reverse=True)
    return [as_evidence(doc, float(score)) for doc, score in ranked[:final_k or config.RERANK_FINAL_K]]


def retrieve_with_rerank(query, top_k=50, final_k=5):
    """Compatibility adapter for callers expecting LangChain Documents."""
    from langchain_core.documents import Document
    return [Document(page_content=e.text, metadata={"source": e.source, "chunk_id": e.chunk_id,
            "document_id": e.document_id, "score": e.score})
            for e in retrieve_evidence(query, top_k=top_k, final_k=final_k)]


def document_context(chunk_id):
    from langchain_core.documents import Document
    from backend.vector.chroma import get_vector_store, index_lock
    with index_lock():
        store = get_vector_store()
        found = store.get(ids=[chunk_id], include=["metadatas"])
        if not found["ids"]:
            return []
        meta = found["metadatas"][0]
        if "revision" not in meta:
            return []  # legacy index cannot safely supply adjacent chunks
        result = store.get(where={"$and": [{"document_id": meta["document_id"]},
            {"revision": meta["revision"]}, {"chunk_index": {"$gte": max(0, meta["chunk_index"] - 1)}},
            {"chunk_index": {"$lte": meta["chunk_index"] + 1}}]}, include=["metadatas", "documents"])
    docs = [Document(page_content=text, metadata=metadata)
            for text, metadata in zip(result["documents"], result["metadatas"])]
    # Keep complete chunks so a citation never silently loses an exception clause.
    # Prefer the requested chunk when only some neighbors fit the tool budget.
    remaining = config.MAX_DOCUMENT_CONTEXT_CHARS
    selected = []
    for doc in sorted(docs, key=lambda d: (abs(d.metadata["chunk_index"] - meta["chunk_index"]),
                                           d.metadata["chunk_index"])):
        if len(doc.page_content) <= remaining:
            selected.append(doc)
            remaining -= len(doc.page_content)
    return [as_evidence(doc) for doc in sorted(selected, key=lambda d: d.metadata["chunk_index"])]
