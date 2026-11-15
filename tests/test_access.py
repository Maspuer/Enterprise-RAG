import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.api import chat, upload, eval
from backend.services.conversation import ConversationStore


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = ConversationStore(root / "history.db")
        self.auth = root / "auth.json"
        self.auth.write_text(json.dumps([{"user_id":name,"role":role,
            "token_sha256":hashlib.sha256((name+"-test-token").encode()).hexdigest()}
            for name,role in (("alice","user"),("bob","user"),("admin","admin"))]),encoding="utf-8")
        for target,value in (("backend.config.API_AUTH_MODE","required"),("backend.config.API_AUTH_FILE",str(self.auth)),
                             ("backend.services.access.ConversationStore",lambda:self.store)):
            p=patch(target,value); p.start(); self.addCleanup(p.stop)
        self.app=FastAPI()
        for router in (chat.router,upload.router,eval.router):
            self.app.include_router(router)
        self.client=TestClient(self.app)
        self.fake=AsyncMock(return_value={"status":"answered","answer":"ok"})
        p=patch("backend.api.chat.answer_question",self.fake);p.start();self.addCleanup(p.stop)

    def headers(self,name):
        return {"Authorization":"Bearer "+name+"-test-token"}

    def ask(self,name="alice",session="session"):
        return self.client.post("/api/chat/",json={"query":"q","session_id":session},headers=self.headers(name))

    def test_missing_and_invalid_identity_never_call_model(self):
        for headers in ({},{"Authorization":"Bearer wrong"}):
            r=self.client.post("/api/chat/",json={"query":"q"},headers=headers)
            self.assertEqual(r.status_code,401)
        self.fake.assert_not_awaited()

    def test_owner_can_continue_but_other_user_cannot_claim_session(self):
        self.assertEqual(self.ask().status_code,200)
        self.assertEqual(self.ask().status_code,200)
        self.assertEqual(self.ask("bob").status_code,403)
        self.assertEqual(self.ask("bob","new").status_code,200)
        self.assertEqual(self.fake.await_count,3)

    def test_legacy_history_cannot_be_claimed(self):
        self.store.save_turn("legacy","r","q","a")
        self.assertEqual(self.ask(session="legacy").status_code,403)
        self.fake.assert_not_awaited()

    def test_regular_user_cannot_upload_or_evaluate(self):
        self.assertEqual(self.client.post("/api/upload/",files={"file":("a.pdf",b"pdf")},
                         headers=self.headers("alice")).status_code,403)
        self.assertEqual(self.client.post("/api/eval/",headers=self.headers("alice")).status_code,403)
        report={"run_id":"id","mode":"classic","summary":{},"details":[]}
        with patch("backend.api.eval.run_evaluation_async",AsyncMock(return_value=report)):
            self.assertEqual(self.client.post("/api/eval/?judge=false",headers=self.headers("admin")).status_code,200)

    def test_request_and_cost_caps_reject_before_generation(self):
        with patch("backend.config.API_REQUESTS_PER_MINUTE",1):
            self.assertEqual(self.ask().status_code,200)
            self.assertEqual(self.ask().status_code,429)
        with patch("backend.config.API_DAILY_LLM_CALLS",1):
            self.assertEqual(self.ask("bob","other").status_code,429)
        self.assertEqual(self.fake.await_count,1)

    def test_local_mode_rejects_remote_peer_and_forwarded_identity(self):
        with patch("backend.config.API_AUTH_MODE","local"):
            remote=TestClient(self.app,client=("192.0.2.5",123))
            r=remote.post("/api/chat/",json={"query":"q"},headers={"X-Forwarded-For":"127.0.0.1"})
            self.assertEqual(r.status_code,403)
            local=TestClient(self.app,client=("127.0.0.1",123))
            self.assertEqual(local.post("/api/chat/",json={"query":"q","session_id":"local"}).status_code,200)

    def test_bad_identity_configuration_fails_closed_without_secret_echo(self):
        self.auth.write_text("private-secret",encoding="utf-8")
        r=self.ask()
        self.assertEqual(r.status_code,503)
        self.assertNotIn("private-secret",r.text)
        self.fake.assert_not_awaited()

    def test_request_capacity_rejects_and_recovers(self):
        import threading
        slot = threading.BoundedSemaphore(1)
        with patch("backend.services.access._request_slots", slot):
            slot.acquire()
            self.assertEqual(self.ask().status_code,429)
            self.fake.assert_not_awaited()
            slot.release()
            self.assertEqual(self.ask().status_code,200)
            self.assertEqual(self.ask().status_code,200)

    def test_admin_upload_metadata_reaches_index_and_invalid_metadata_is_rejected(self):
        with patch("backend.api.upload.UPLOAD_DIR",self.tmp.name), \
                patch("backend.vector.chroma.build_vector_store") as build:
            response=self.client.post("/api/upload/",files={"file":("policy.pdf",b"fixture")},
                data={"metadata_json":json.dumps({"model":"X1","effective_date":"2026-10-21"})},
                headers=self.headers("admin"))
            self.assertEqual(response.status_code,200)
            self.assertEqual(build.call_args.kwargs["metadata"]["model"],"X1")
            response=self.client.post("/api/upload/",files={"file":("policy.pdf",b"fixture")},
                data={"metadata_json":json.dumps({"permission":"admin"})},headers=self.headers("admin"))
            self.assertEqual(response.status_code,400)
            self.assertEqual(build.call_count,1)
