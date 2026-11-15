"""Versioned, idempotent indexing into a separate v2 collection."""

import hashlib
import json
import logging
from pathlib import Path
from functools import lru_cache
from filelock import FileLock
from backend import config


def index_lock(collection_name=None):
    Path(config.PERSIST_DIR).mkdir(parents=True, exist_ok=True)
    name = collection_name or config.COLLECTION_NAME
    safe = hashlib.sha256(name.encode()).hexdigest()[:16]
    return FileLock(str(Path(config.PERSIST_DIR) / f"index-{safe}.lock"), timeout=60)


def get_vector_store(collection_name=None):
    return _cached_vector_store(str(Path(config.PERSIST_DIR).resolve()),
                                collection_name or config.COLLECTION_NAME,
                                config.EMBEDDING_MODEL)


@lru_cache(maxsize=4)
def _cached_vector_store(persist_directory, collection_name, embedding_model):
    from langchain_chroma import Chroma
    from backend.embedding.embedding import get_embedding_model
    return Chroma(persist_directory=persist_directory,
                  embedding_function=get_embedding_model(),
                  collection_name=collection_name)


def build_vector_store(file_path, collection_name=None, original_filename=None, metadata=None):
    from backend.document.loader import load_document
    from backend.document.splitter import split_documents

    path = Path(file_path)
    filename = original_filename or path.name
    filename = filename.replace("\\", "/").split("/")[-1]
    document_id = hashlib.sha256(filename.casefold().encode()).hexdigest()[:24]
    content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    allowed = {k: str(v) for k, v in (metadata or {}).items()
               if k in {"product", "model", "version", "effective_date"} and v}
    revision = hashlib.sha256(
        (f"{content_hash}:{config.CHUNK_SIZE}:{config.CHUNK_OVERLAP}:{config.EMBEDDING_MODEL}:v3:"
         + json.dumps(allowed, sort_keys=True, ensure_ascii=False)).encode()
    ).hexdigest()[:24]
    store = get_vector_store(collection_name)
    with index_lock(collection_name):
        current = store.get(where={"document_id": document_id}, include=["metadatas", "documents", "embeddings"])
        chunks = split_documents(load_document(str(path)), chunk_size=config.CHUNK_SIZE,
                                 chunk_overlap=config.CHUNK_OVERLAP)
        if not chunks:
            raise ValueError("Document has no extractable text")
        ids = [f"{document_id}:{revision}:{i}" for i in range(len(chunks))]
        if set(current["ids"]) == set(ids):
            return store
        for i, chunk in enumerate(chunks):
            page = chunk.metadata.get("page")
            chunk.metadata = {**allowed, "document_id": document_id, "chunk_id": ids[i],
                "original_filename": filename, "source": filename, "chunk_index": i,
                "revision": revision, "content_hash": content_hash}
            if isinstance(page, int):
                chunk.metadata["page"] = page + 1
            else:
                chunk.metadata["section"] = f"片段 {i + 1}"
        # Readers share this lock. Restore the snapshot if either write step fails.
        # This is exception recovery, not a database transaction or crash recovery.
        obsolete = [cid for cid in current["ids"] if cid not in ids]
        try:
            store.add_documents(chunks, ids=ids)
            if obsolete:
                store.delete(ids=obsolete)
        except Exception as original_error:
            new_ids = [cid for cid in ids if cid not in current["ids"]]
            try:
                if current["ids"]:
                    # Chroma's native upsert reuses saved embeddings; restoration
                    # must not depend on a model which may have caused the failure.
                    store._collection.upsert(ids=current["ids"], documents=current["documents"],
                        metadatas=current["metadatas"], embeddings=current["embeddings"])
                if new_ids:
                    store.delete(ids=new_ids)
            except Exception:
                logging.getLogger(__name__).error("Index recovery failed document_id=%s", document_id)
                raise RuntimeError("Index recovery failed; rebuild this document before serving it") from original_error
            raise
    return store
