"""Real Chroma integration; deterministic embeddings avoid model downloads."""
import hashlib
import io
import tempfile
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

import chromadb
from chromadb.config import Settings
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from backend.vector.chroma import build_vector_store, get_vector_store
from backend.rag.retriever import document_context, retrieve_evidence


class LocalEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [float(b + 1) for b in hashlib.sha256(text.encode()).digest()[:8]]


class IndexingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = chromadb.EphemeralClient(Settings(anonymized_telemetry=False))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        from backend.services.conversation import ConversationStore
        access_patch = patch("backend.services.access.ConversationStore",
                             return_value=ConversationStore(Path(self.tmp.name) / "history.db"))
        access_patch.start()
        self.addCleanup(access_patch.stop)
        self.path = Path(self.tmp.name) / "policy.pdf"
        self.path.write_bytes(b"original")
        self.name = "test-" + uuid4().hex
        self.store = Chroma(client=self.client, collection_name=self.name, embedding_function=LocalEmbeddings())
        self.addCleanup(self.client.delete_collection, self.name)
        for target, value in (("backend.config.PERSIST_DIR", self.tmp.name),
                              ("backend.vector.chroma.get_vector_store", lambda *a: self.store)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def index(self, texts=("old clause",), metadata=None):
        docs = [Document(page_content=text, metadata={"page": index}) for index, text in enumerate(texts)]
        with patch("backend.document.loader.load_document", return_value=docs):
            build_vector_store(self.path, metadata=metadata)
        return self.store.get(include=["documents", "metadatas", "embeddings"])

    def test_repeat_upload_and_revision_replace(self):
        first = self.index()
        with patch.object(self.store, "add_documents", wraps=self.store.add_documents) as add:
            self.assertEqual(self.index()["ids"], first["ids"])
            add.assert_not_called()
        self.path.write_bytes(b"updated")
        second = self.index(("new clause", "exception"))
        self.assertEqual(len(second["ids"]), 2)
        self.assertFalse(set(first["ids"]) & set(second["ids"]))
        self.assertEqual(first["metadatas"][0]["document_id"], second["metadatas"][0]["document_id"])
        self.assertEqual(sorted(m["page"] for m in second["metadatas"]), [1, 2])

    def test_metadata_change_updates_filters_without_changing_content_hash(self):
        first = self.index(metadata={"product": "watch", "version": "1"})
        second = self.index(metadata={"product": "phone", "version": "2"})
        self.assertNotEqual(first["ids"], second["ids"])
        self.assertEqual(first["metadatas"][0]["content_hash"], second["metadatas"][0]["content_hash"])
        self.assertEqual(self.store.get(where={"product": "watch"})["ids"], [])
        self.assertEqual(len(self.store.get(where={"product": "phone"})["ids"]), 1)

    def test_partial_add_failure_restores_old_revision(self):
        first = self.index()
        self.path.write_bytes(b"updated")
        real_add = self.store.add_documents
        def fail_after_write(documents, ids):
            real_add(documents[:1], ids=ids[:1])
            raise RuntimeError("injected add failure")
        with patch.object(self.store, "add_documents", side_effect=fail_after_write):
            with self.assertRaisesRegex(RuntimeError, "injected add failure"):
                self.index(("new", "new second"))
        self.assertEqual(self.store.get()["ids"], first["ids"])
        self.assertEqual(self.store.get()["documents"], first["documents"])

    def test_partial_delete_failure_restores_old_embeddings_without_model(self):
        first = self.index(("old one", "old two"))
        self.path.write_bytes(b"updated")
        real_delete = self.store.delete
        calls = 0
        def fail_once(ids):
            nonlocal calls
            calls += 1
            if calls == 1:
                real_delete(ids=ids[:1])
                raise RuntimeError("injected delete failure")
            return real_delete(ids=ids)
        with patch.object(self.store, "delete", side_effect=fail_once):
            with self.assertRaisesRegex(RuntimeError, "injected delete failure"):
                self.index(("new",))
        restored = self.store.get(include=["embeddings"])
        original = dict(zip(first["ids"], first["embeddings"].tolist()))
        self.assertEqual(dict(zip(restored["ids"], restored["embeddings"].tolist())), original)

    def test_empty_revision_preserves_previous(self):
        first = self.index()
        self.path.write_bytes(b"empty")
        with self.assertRaisesRegex(ValueError, "no extractable text"):
            self.index(())
        self.assertEqual(self.store.get()["ids"], first["ids"])

    def test_context_bounds_and_unknown_id(self):
        data = self.index(("aaaa", "bbbb", "cccc", "dddd"))
        middle = next(cid for cid, meta in zip(data["ids"], data["metadatas"]) if meta["chunk_index"] == 1)
        self.assertEqual([e.text for e in document_context(middle)], ["aaaa", "bbbb", "cccc"])
        with patch("backend.config.MAX_DOCUMENT_CONTEXT_CHARS", 4):
            self.assertEqual([e.text for e in document_context(middle)], ["bbbb"])
        self.assertEqual(document_context("unknown"), [])

    def test_filter_and_citation_metadata_from_real_retrieval(self):
        self.index(metadata={"product": "watch", "model": "A"})
        with patch("backend.rag.retriever._get_reranker") as rerank:
            rerank.return_value.predict.return_value = [.7]
            result = retrieve_evidence("policy", {"product": "watch", "model": "A"})
            self.assertEqual(result[0].citation()["source"], "policy.pdf")
            self.assertEqual(result[0].page, 1)
            self.assertEqual(retrieve_evidence("policy", {"product": "phone"}), [])
            self.assertEqual(rerank.return_value.predict.call_count, 1)

    def test_cache_uses_resolved_directory_and_collection(self):
        # Imported public function remains available despite the indexing patch.
        with patch("backend.vector.chroma._cached_vector_store") as factory:
            with patch("backend.config.COLLECTION_NAME", "old-collection"):
                get_vector_store()
            with patch("backend.config.COLLECTION_NAME", "new-collection"):
                get_vector_store()
            self.assertEqual(factory.call_args_list[0].args[1], "old-collection")
            self.assertEqual(factory.call_args_list[1].args[1], "new-collection")
            self.assertEqual(factory.call_args.args[0], str(Path(self.tmp.name).resolve()))

    def test_separate_collections_allow_switch_and_rollback(self):
        first = self.index()
        alternate_name = "test-" + uuid4().hex
        alternate = Chroma(client=self.client, collection_name=alternate_name, embedding_function=LocalEmbeddings())
        try:
            self.path.write_bytes(b"alternate")
            with patch("backend.vector.chroma.get_vector_store", return_value=alternate):
                self.index(("alternate clause",))
                self.assertEqual(document_context(alternate.get()["ids"][0])[0].text, "alternate clause")
                self.assertEqual(document_context(first["ids"][0]), [])
            self.assertEqual(document_context(first["ids"][0])[0].text, "old clause")
        finally:
            self.client.delete_collection(alternate_name)

    def test_upload_parses_docx_indexes_and_keeps_originals(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.api.upload import router
        app = FastAPI()
        app.include_router(router)
        client = TestClient(app, client=("127.0.0.1", 50000))
        def document_bytes(text):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text + '</w:t></w:r></w:p></w:body></w:document>')
            return buffer.getvalue()
        original = document_bytes("旧版保修条款：需要检测。")
        updated = document_bytes("新版保修条款：进水设备先检测。")
        with patch("backend.api.upload.UPLOAD_DIR", self.tmp.name):
            for payload in (original, original, updated):
                result = client.post("/api/upload/", files={"file": ("policy.docx", payload)})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(len(self.store.get()["ids"]), 1)
        stored = self.store.get()
        self.assertIn("新版保修", stored["documents"][0])
        self.assertEqual(stored["metadatas"][0]["section"], "片段 1")
        self.assertNotIn("page", stored["metadatas"][0])
        self.assertEqual(len(list(Path(self.tmp.name).glob("uploads/*/policy.docx"))), 2)

    def test_index_uses_current_splitter_parameters(self):
        with patch("backend.config.CHUNK_SIZE", 6), patch("backend.config.CHUNK_OVERLAP", 0):
            data = self.index(("aaaaaa bbbbbb cccccc",))
        self.assertEqual(len(data["ids"]), 3)
        self.assertTrue(all(len(text) <= 6 for text in data["documents"]))

    def test_upload_real_pdf_preserves_text_pages_and_sources(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.api.upload import router
        from backend.document.loader import load_document
        source = Path(__file__).resolve().parents[1] / "knowledge" / "售后政策.pdf"
        pages = load_document(str(source))
        self.assertTrue(any(p.page_content.strip() for p in pages))
        app = FastAPI()
        app.include_router(router)
        with patch("backend.api.upload.UPLOAD_DIR", self.tmp.name):
            result = TestClient(app, client=("127.0.0.1", 50000)).post("/api/upload/", files={"file": (source.name, source.read_bytes(), "application/pdf")})
        self.assertEqual(result.status_code, 200, result.text)
        indexed = self.store.get()
        self.assertTrue(indexed["ids"])
        for text, meta in zip(indexed["documents"], indexed["metadatas"]):
            self.assertEqual(meta["original_filename"], source.name)
            self.assertIn(meta["page"], range(1, len(pages) + 1))
            # Splitting may remove separators, so compare normalized text.
            compact = lambda value: "".join(c for c in value if not c.isspace() and c not in "。！？；，")
            self.assertIn(compact(text), compact(pages[meta["page"] - 1].page_content))

    def test_persisted_pdf_reopens_in_new_process_without_reindex(self):
        worker = Path(__file__).with_name("persistence_probe.py")
        source = Path(__file__).resolve().parents[1] / "knowledge" / "售后政策.pdf"
        # Separate processes release Chroma's file handles on Windows and prove
        # this is a disk reopen, not another client sharing in-memory state.
        for phase in ("write", "read"):
            result = subprocess.run([sys.executable, str(worker), self.tmp.name, str(source), phase],
                                    capture_output=True, text=True, timeout=60,
                                    cwd=Path(__file__).resolve().parents[1])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
