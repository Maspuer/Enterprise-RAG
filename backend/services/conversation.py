"""Atomic turns, compatible with the original history table."""

import json
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from backend.config import HISTORY_DB, MAX_HISTORY, MAX_HISTORY_CHARS
from backend.services.execution import check_deadline
from backend.services.errors import ServiceFailure

logger = logging.getLogger(__name__)


class ConversationStore:
    def __init__(self, path=HISTORY_DB):
        self.path = str(path)

    @contextmanager
    def connection(self, *, deadline=None, cancelled=None):
        check_deadline(deadline, cancelled)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        timeout = 10 if deadline is None else max(0, min(10, deadline - time.monotonic()))
        conn = sqlite3.connect(self.path, timeout=timeout)
        if deadline is not None or cancelled is not None:
            conn.set_progress_handler(lambda: int(
                (cancelled is not None and cancelled.is_set()) or
                (deadline is not None and time.monotonic() >= deadline)), 100)
        try:
            with conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    role TEXT NOT NULL, content TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_session ON chat_history(session_id)")
                conn.execute("""CREATE TABLE IF NOT EXISTS conversation_state (
                    session_id TEXT PRIMARY KEY, pending TEXT NOT NULL)""")
                conn.execute("""CREATE TABLE IF NOT EXISTS completed_turns (
                    request_id TEXT PRIMARY KEY, session_id TEXT NOT NULL)""")
                conn.execute("""CREATE TABLE IF NOT EXISTS session_requests (
                    session_id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL)""")
                conn.execute("""CREATE TABLE IF NOT EXISTS request_results (
                    session_id TEXT NOT NULL, client_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    response TEXT, PRIMARY KEY(session_id, client_key))""")
                yield conn
                # Abort the transaction before commit when a request has expired.
                check_deadline(deadline, cancelled)
        except Exception as exc:
            check_deadline(deadline, cancelled)
            logger.error("Conversation storage failed type=%s", type(exc).__name__)
            raise
        finally:
            conn.close()

    def load(self, session_id, *, deadline=None, cancelled=None):
        with self.connection(deadline=deadline, cancelled=cancelled) as conn:
            rows = conn.execute(
                "SELECT role, content FROM chat_history WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (session_id, MAX_HISTORY),
            ).fetchall()
            pending = conn.execute(
                "SELECT pending FROM conversation_state WHERE session_id=?", (session_id,)
            ).fetchone()
        history, remaining = [], MAX_HISTORY_CHARS
        for role, content in rows:
            if remaining <= 0:
                break
            content = content[-remaining:]
            remaining -= len(content)
            history.append({"role": {"用户": "user", "客服": "assistant"}.get(role, role), "content": content})
        return list(reversed(history)), json.loads(pending[0]) if pending else {}

    def reserve_request(self, session_id, owner, client_key, fingerprint, expires, *, deadline=None, cancelled=None):
        """Cross-process exclusion on one local SQLite DB; never hold a transaction during inference."""
        with self.connection(deadline=deadline, cancelled=cancelled) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if client_key:
                row = conn.execute("SELECT fingerprint, response FROM request_results WHERE session_id=? AND client_key=?",
                                   (session_id, client_key)).fetchone()
                if row and row[0] != fingerprint:
                    raise ServiceFailure("idempotency_conflict")
                if row and row[1] is not None:
                    return json.loads(row[1])
            lease = conn.execute("SELECT owner, expires FROM session_requests WHERE session_id=?", (session_id,)).fetchone()
            if lease and lease[1] > time.time():
                raise ServiceFailure("session_busy")
            conn.execute("INSERT OR REPLACE INTO session_requests VALUES (?, ?, ?)", (session_id, owner, expires))
            if client_key:
                conn.execute("INSERT OR IGNORE INTO request_results VALUES (?, ?, ?, NULL)",
                             (session_id, client_key, fingerprint))
        return None

    def release_request(self, session_id, owner, *, deadline=None, cancelled=None):
        with self.connection(deadline=deadline, cancelled=cancelled) as conn:
            conn.execute("DELETE FROM session_requests WHERE session_id=? AND owner=?", (session_id, owner))

    def save_turn(self, session_id, request_id, question, answer, pending=None, request=None, *, deadline=None, cancelled=None):
        with self.connection(deadline=deadline, cancelled=cancelled) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if request:
                lease = conn.execute("SELECT owner, expires FROM session_requests WHERE session_id=?", (session_id,)).fetchone()
                if not lease or lease[0] != request_id or lease[1] <= time.time():
                    raise ServiceFailure("session_conflict")
            inserted = conn.execute(
                "INSERT OR IGNORE INTO completed_turns VALUES (?, ?)", (request_id, session_id)
            ).rowcount
            if not inserted:
                return
            conn.executemany(
                "INSERT INTO chat_history(session_id, role, content) VALUES (?, ?, ?)",
                [(session_id, "user", question), (session_id, "assistant", answer)],
            )
            conn.execute(
                "INSERT OR REPLACE INTO conversation_state VALUES (?, ?)",
                (session_id, json.dumps(pending or {}, ensure_ascii=False)),
            )
            if request and request.get("client_key"):
                updated = conn.execute("UPDATE request_results SET response=? WHERE session_id=? AND client_key=? AND fingerprint=?",
                    (json.dumps(request["response"], ensure_ascii=False), session_id,
                     request["client_key"], request["fingerprint"])).rowcount
                if updated != 1:
                    raise ServiceFailure("idempotency_conflict")
