"""Bearer identity, session ownership and conservative API call reservations."""
import hashlib
import hmac
import ipaddress
import json
from pathlib import Path
import re
import time
import threading
from dataclasses import dataclass
from fastapi import Depends, HTTPException, Request
from backend import config
from backend.services.conversation import ConversationStore
_request_slots = threading.BoundedSemaphore(8)


async def request_slot():
    if not _request_slots.acquire(blocking=False):
        raise HTTPException(429, "服务并发已满，请稍后重试", headers={"Retry-After": "5"})
    try:
        yield
    finally:
        _request_slots.release()


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str


def authenticate(request: Request):
    if config.API_AUTH_MODE == "local":
        try:
            if request.client and ipaddress.ip_address(request.client.host).is_loopback:
                return Principal("local-operator", "admin")
        except ValueError:
            pass
        raise HTTPException(403, "本地模式仅允许回环连接；共享部署必须启用身份认证")
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer ") or len(header) > 512:
        raise HTTPException(401, "需要身份凭据", headers={"WWW-Authenticate": "Bearer"})
    token = header[7:]
    try:
        path = Path(config.API_AUTH_FILE)
        if not config.API_AUTH_FILE or path.stat().st_size > 65536:
            raise ValueError()
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not rows:
            raise ValueError()
        users, digests = set(), set()
        for row in rows:
            if (set(row) != {"user_id", "role", "token_sha256"} or
                not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", row["user_id"]) or
                row["role"] not in ("user", "admin") or
                not re.fullmatch(r"[0-9a-f]{64}", row["token_sha256"]) or
                row["user_id"] in users or row["token_sha256"] in digests):
                raise ValueError()
            users.add(row["user_id"])
            digests.add(row["token_sha256"])
    except Exception:
        raise HTTPException(503, "身份配置不可用") from None
    digest = hashlib.sha256(token.encode()).hexdigest()
    for row in rows:
        if hmac.compare_digest(digest, row["token_sha256"]):
            return Principal(row["user_id"], row["role"])
    raise HTTPException(401, "无效的身份凭据", headers={"WWW-Authenticate": "Bearer"})


def require_admin(principal: Principal = Depends(authenticate)):
    if principal.role != "admin":
        raise HTTPException(403, "此操作需要管理员权限")
    return principal


def reserve_access(principal, call_upper_bound, session_id=None):
    """SQLite transactions coordinate API workers; upper-bound reservation is not a bill."""
    store = ConversationStore()
    now = time.time()
    minute, day = int(now // 60), int(now // 86400)  # fixed UTC windows
    with store.connection(deadline=time.monotonic() + config.STORAGE_TIMEOUT_SECONDS) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS session_owners (session_id TEXT PRIMARY KEY, user_id TEXT NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS principal_limits (
            user_id TEXT PRIMARY KEY, minute INTEGER, requests INTEGER, day INTEGER, calls INTEGER)""")
        conn.execute("BEGIN IMMEDIATE")
        if session_id:
            owner = conn.execute("SELECT user_id FROM session_owners WHERE session_id=?", (session_id,)).fetchone()
            if owner and owner[0] != principal.user_id:
                raise HTTPException(403, "无权访问此会话")
            if not owner:
                legacy = conn.execute("SELECT 1 FROM chat_history WHERE session_id=? LIMIT 1", (session_id,)).fetchone()
                if legacy:
                    raise HTTPException(403, "旧会话尚未分配归属，请新建会话或由运维迁移")
                conn.execute("INSERT INTO session_owners VALUES (?,?)", (session_id, principal.user_id))
        row = conn.execute("SELECT minute, requests, day, calls FROM principal_limits WHERE user_id=?",
                           (principal.user_id,)).fetchone()
        requests = row[1] if row and row[0] == minute else 0
        calls = row[3] if row and row[2] == day else 0
        if requests >= config.API_REQUESTS_PER_MINUTE or calls + call_upper_bound > config.API_DAILY_LLM_CALLS:
            raise HTTPException(429, "请求频率或当日调用预算已用完", headers={"Retry-After": "60"})
        conn.execute("INSERT OR REPLACE INTO principal_limits VALUES (?,?,?,?,?)",
                     (principal.user_id, minute, requests + 1, day, calls + call_upper_bound))
