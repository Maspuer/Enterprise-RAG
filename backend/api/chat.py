#聊天接口

from fastapi import APIRouter, HTTPException, Depends
from uuid import uuid4
from backend import config
from backend.services.access import authenticate, reserve_access, request_slot
from pydantic import BaseModel, Field, field_validator
from backend.services.chat import answer_question

router = APIRouter(prefix = "/api/chat", tags = ["chat"], dependencies=[Depends(request_slot)])

class Question(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")

    @field_validator("query")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("问题不能为空")
        return value.strip()

@router.post("/")
async def chat(q: Question, principal=Depends(authenticate)):
    session_id = q.session_id or uuid4().hex
    if q.request_id and not q.session_id:
        raise HTTPException(400, "请求键需要稳定的会话ID")
    reserve_access(principal, config.AGENT_MAX_LLM_CALLS, session_id)
    try:
        result = await answer_question(q.query, session_id=session_id, request_id=q.request_id)
        return result
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的问题、会话或服务配置")
