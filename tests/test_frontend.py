from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch
import requests

from frontend.response_validation import chat_response, upload_response, evaluation_response


def valid_response():
    return {"answer": "需要检测 [1]", "status": "answered", "session_id": "session",
            "sources": ["政策.pdf"], "steps": ["search", "finalize"],
            "usage": {"elapsed_sec": 1.2, "retrieval_rounds": 1, "total_tokens": None},
            "citations": [{"number": 1, "source": "政策.pdf", "page": 1, "section": None,
                           "excerpt": "需要检测", "evidence_id": "chunk", "document_id": "doc"}]}


class ResponseValidationTests(unittest.TestCase):
    def test_full_result_and_unknown_tokens_are_preserved(self):
        data = valid_response()
        self.assertEqual(chat_response(data), data)
        self.assertEqual(chat_response({"answer": "legacy"})["citations"], [])

    def test_rejects_malformed_nested_chat_fields(self):
        mutations = {"citations": [None, {}, [None], [{"number": "1", "source": "p"}]],
                     "usage": [None, {"elapsed_sec": float("nan")}, {"retrieval_rounds": True}],
                     "sources": [None, [1]], "steps": [None, [{}]],
                     "session_id": [[], "../../bad"], "status": ["unknown"], "answer": [None, " "]}
        for key, values in mutations.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    data = valid_response()
                    data[key] = value
                    with self.assertRaises(ValueError):
                        chat_response(data)
        for value in (None, [], "text", 3):
            with self.assertRaises(ValueError):
                chat_response(value)

    def test_upload_and_evaluation_reject_invalid_shapes_and_scores(self):
        for value in (None, [], {"status": "error", "message": "bad"}, {"status": "success", "message": {}}):
            with self.assertRaises(ValueError):
                upload_response(value)
        for score in ("0.5", {}, True, float("inf"), -.1, 2):
            with self.assertRaises(ValueError):
                evaluation_response({"status": "success", "summary": {"avg_mrr": score}})
        self.assertIsNone(evaluation_response({"status": "success", "summary": {}})["avg_mrr"])


class FrontendPageTests(unittest.TestCase):
    def app(self):
        from streamlit.testing.v1 import AppTest
        return AppTest.from_file(str(Path(__file__).resolve().parents[1] / "frontend" / "app.py"), default_timeout=15)

    def test_malformed_chat_shows_fallback_and_next_turn_works(self):
        app = self.app().run()
        self.assertFalse(app.exception)
        response = MagicMock()
        response.json.return_value = {"answer": "unsafe answer", "citations": [None]}
        with patch("requests.post", return_value=response):
            app.chat_input[0].set_value("问题").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["messages"][-1]["result"]["status"], "error")
        response.json.return_value = valid_response()
        with patch("requests.post", return_value=response):
            app.chat_input[0].set_value("再问一次").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["messages"][-1]["result"]["citations"][0]["evidence_id"], "chunk")
        app.run()  # A rerun must preserve citations and status.
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["messages"][-1]["result"]["status"], "answered")
        app.sidebar.button[0].click().run()
        self.assertEqual(app.session_state["messages"], [])
        self.assertNotEqual(app.session_state["session_id"], "session")

    def test_connection_failure_keeps_answer_variable_defined(self):
        app = self.app().run()
        with patch("requests.post", side_effect=requests.ConnectionError("private details")):
            app.chat_input[0].set_value("问题").run()
        self.assertFalse(app.exception)
        self.assertNotIn("private details", app.session_state["messages"][-1]["result"]["answer"])

    def test_bad_evaluation_response_shows_error(self):
        app = self.app().run()
        response = MagicMock()
        response.json.return_value = {"status": "success", "summary": []}
        with patch("requests.post", return_value=response):
            app.sidebar.button[1].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.error)

    def test_changing_identity_clears_visible_history_and_retry_key(self):
        app = self.app().run()
        with patch("requests.post", side_effect=requests.ConnectionError("offline")):
            app.chat_input[0].set_value("用户一的问题").run()
        old_session = app.session_state["session_id"]
        self.assertTrue(app.session_state["messages"])
        self.assertTrue(app.session_state["pending_request"])
        app.sidebar.text_input[0].set_value("synthetic-user-two-token").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["messages"], [])
        self.assertNotEqual(app.session_state["session_id"], old_session)
        self.assertNotIn("pending_request", app.session_state)
        new_session = app.session_state["session_id"]
        app.run()
        self.assertEqual(app.session_state["session_id"], new_session)
