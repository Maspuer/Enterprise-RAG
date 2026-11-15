#FastAPI入口

import os
import warnings

# 抑制 Windows 多进程退出时的无害警告
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore", category=ResourceWarning)

from fastapi import FastAPI
from backend.api import upload, chat, eval
from backend.vector.chroma import build_vector_store
from backend.config import UPLOAD_DIR
import glob

app = FastAPI(title="企业智能客服RAG")

app.include_router(upload.router)
app.include_router(chat.router)
app.include_router(eval.router)


@app.on_event("startup")
def startup_event():
    # Explicit indexing prevents startup from restoring superseded uploaded versions.
    print("服务启动完成。首次使用请运行 python -m scripts.reindex，或通过界面上传文档。")


@app.get("/")
def root():
    return {"message": "RAG智能客服API运行中"}
