# 评估接口

import logging
from typing import Literal
from fastapi import APIRouter, HTTPException, Depends
from backend import config
from backend.services.access import require_admin, reserve_access, request_slot
from backend.eval.schemas import load_dataset
from backend.eval.evaluate import run_evaluation_async

router = APIRouter(prefix="/api/eval", tags=["evaluation"], dependencies=[Depends(request_slot)])


@router.post("/")
async def run_eval(mode: Literal["classic", "agentic"] | None = None, judge: bool = True, principal=Depends(require_admin)):
    """运行 RAG 评估，返回指标汇总"""
    dataset = load_dataset()
    turns = sum(len(case.get("turns", [case])) for case in dataset)
    reserve_access(principal, turns * (config.AGENT_MAX_LLM_CALLS + (3 if judge else 0)))
    try:
        report = await run_evaluation_async(mode=mode, judge=judge)
        return {
            "status": "success",
            "run_id": report["run_id"],
            "mode": report["mode"],
            "summary": report["summary"],
            "details": report["details"],
        }
    except Exception as exc:
        logging.getLogger(__name__).error("Evaluation failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="评估失败，请查看服务端日志") from None
