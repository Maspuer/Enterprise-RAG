"""Subprocess helper for persistent-index integration tests; never uses live models."""
import hashlib
import json
from pathlib import Path
import sys
import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from langchain_core.embeddings import Embeddings
from backend import config


class LocalEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [float(b + 1) for b in hashlib.sha256(text.encode()).digest()[:8]]


def main():
    root, source, phase = sys.argv[1:]
    config.PERSIST_DIR = str(Path(root) / "index")
    config.COLLECTION_NAME = "persistence-test"
    # Replace only model construction; exercise the real cached Chroma factory.
    module = types.ModuleType("backend.embedding.embedding")
    module.get_embedding_model = LocalEmbeddings
    sys.modules["backend.embedding.embedding"] = module
    from backend.vector.chroma import build_vector_store, get_vector_store
    from backend.rag.retriever import document_context, retrieve_documents
    if phase == "write":
        build_vector_store(source)
    store = get_vector_store()
    data = store.get(include=["documents", "metadatas", "embeddings"])
    records = {cid: {"text": text, "metadata": meta, "vector": vector.tolist()}
               for cid, text, meta, vector in zip(data["ids"], data["documents"], data["metadatas"], data["embeddings"])}
    snapshot = Path(root) / "snapshot.json"
    if phase == "write":
        assert records
        snapshot.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    else:
        assert records == json.loads(snapshot.read_text(encoding="utf-8"))
        assert retrieve_documents("保修", k=1)
        assert document_context(data["ids"][0])


if __name__ == "__main__":
    main()
