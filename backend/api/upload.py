"""Content-addressed originals, explicit filename metadata and bounded reads."""

import asyncio
import hashlib
import logging
import json
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Form
from backend.vector.management import validate_metadata
from backend.services.access import require_admin, reserve_access, request_slot
from backend.services.workers import BoundedWorkers
from backend.services.errors import ServiceFailure
from backend import config
from backend.config import UPLOAD_DIR, ALLOWED_EXTENSIONS, MAX_FILE_SIZE

router = APIRouter(prefix="/api/upload", tags=["upload"], dependencies=[Depends(request_slot)])
logger = logging.getLogger(__name__)
_workers = BoundedWorkers(1, 2, "upload")


def _sanitize_filename(filename):
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if (not name or name.startswith(".") or len(name) > 180
            or any(c in name for c in '<>:"|?*') or any(ord(c) < 32 for c in name)
            or name.endswith((".", " "))):
        raise HTTPException(400, "无效的文件名")
    if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, "仅支持 PDF 和 DOCX")
    if Path(name).stem.upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(10)], *[f"LPT{i}" for i in range(10)]}:
        raise HTTPException(400, "无效的文件名")
    return name


@router.post("/")
async def upload_file(file: UploadFile = File(...), metadata_json: str = Form("{}"), principal=Depends(require_admin)):
    reserve_access(principal, 0)
    try:
        if len(metadata_json)>4096:
            raise ValueError()
        metadata=validate_metadata(json.loads(metadata_json))
    except (ValueError, TypeError):
        raise HTTPException(400,"无效的文档元数据") from None
    name = _sanitize_filename(file.filename)
    content = await file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(413, "文件大小超过 20MB 限制")
    if not content:
        raise HTTPException(400, "文件为空")
    digest = hashlib.sha256(content).hexdigest()
    path = Path(UPLOAD_DIR) / "uploads" / digest / name
    def index():
        from backend.vector.chroma import build_vector_store
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(content)
        build_vector_store(str(path), original_filename=name, metadata=metadata)
    try:
        await asyncio.wait_for(_workers.run(index), timeout=config.UPLOAD_TIMEOUT_SECONDS)
    except ServiceFailure:
        raise HTTPException(429, "上传任务已满，请稍后重试", headers={"Retry-After": "5"}) from None
    except TimeoutError:
        raise HTTPException(504, "上传处理超时，运行中的索引可能仍在收尾；请先核对文档状态") from None
    except Exception as exc:
        logger.error("Indexing failed type=%s", type(exc).__name__)
        raise HTTPException(500, "索引失败，原文件已保留，请检查文档或模型配置后重试")
    return {"status": "success", "message": f"文件 {name} 已上传并索引"}
