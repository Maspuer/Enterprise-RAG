import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from langchain_core.documents import Document
from backend.services.conversation import ConversationStore
from backend.rag.retriever import as_evidence, retrieve_evidence
from backend.eval.metrics import mrr, hit_rate


class FoundationTests(unittest.TestCase):
    def test_atomic_idempotent_turn(self):
        with tempfile.TemporaryDirectory() as root:
            store = ConversationStore(Path(root) / "history.db")
            for _ in range(2):
                store.save_turn("a", "request", "question", "answer", {"question": "original"})
            self.assertEqual(len(store.load("a")[0]), 2)
            self.assertEqual(store.load("a")[1]["question"], "original")
            self.assertEqual(store.load("b"), ([], {}))

    def test_empty_retrieval_does_not_load_reranker(self):
        store = MagicMock()
        store.similarity_search.return_value = []
        with patch("backend.vector.chroma.get_vector_store", return_value=store), \
             patch("backend.vector.chroma.index_lock"), patch("backend.rag.retriever._get_reranker") as reranker:
            self.assertEqual(retrieve_evidence("missing"), [])
            reranker.assert_not_called()

    def test_source_and_page_compatibility(self):
        old = as_evidence(Document(page_content="x", metadata={"source": r"C:\secret\政策.pdf", "page": 0}))
        self.assertEqual(old.source, "政策.pdf")
        self.assertEqual(old.page, 1)
        new = as_evidence(Document(page_content="x", metadata={"source": "政策.pdf", "page": 1, "chunk_id": "v2"}))
        self.assertEqual(new.page, 1)

    def test_document_rank_and_cross_platform_sources(self):
        self.assertEqual(mrr(["错误.pdf", "政策.pdf"], [r"C:\docs\政策.pdf"]), .5)
        self.assertEqual(hit_rate(["./knowledge/政策.pdf"], ["政策.pdf"]), 1)

    def test_rewrite_receives_history_before_generation(self):
        from backend.rag.qa_chain import rewrite_query
        llm = MagicMock()
        llm.invoke.return_value.content = "手表如何充电"
        with patch("backend.rag.qa_chain.load_llm", return_value=llm):
            result = rewrite_query("那怎么充电", [{"role": "user", "content": "手表续航多久"}])
        self.assertEqual(result, "手表如何充电")
        self.assertIn("手表续航多久", llm.invoke.call_args.args[0][1][1])


if __name__ == "__main__":
    unittest.main()
