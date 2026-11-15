import os
import math
from urllib.parse import urlsplit
from dotenv import load_dotenv

load_dotenv()


def env_number(name, default, *, integer=True, minimum=1):
    try:
        value = (int if integer else float)(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        raise ValueError(f"Invalid configuration: {name} must be a number") from None
    if (not integer and not math.isfinite(value)) or value < minimum:
        raise ValueError(f"Invalid configuration: {name} must be finite and >= {minimum}")
    return value

# HuggingFace 镜像（国内加速，必须在模型加载前设置）
if os.environ.get("HF_ENDPOINT") is None:
    os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

# 模型已缓存时强制离线，避免每次启动都联网检查
os.environ.setdefault("HF_HUB_OFFLINE", "0")

# DeepSeek API
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

# Embedding
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-zh")
EMBEDDING_DEVICE = "cpu"

# Reranker
RERANKER_MODEL = os.environ.get("RERANKER_MODEL", "BAAI/bge-reranker-base")

# 文本切片
CHUNK_SIZE = env_number("CHUNK_SIZE", 500)
CHUNK_OVERLAP = env_number("CHUNK_OVERLAP", 100, minimum=0)

# ChromaDB
PERSIST_DIR = os.environ.get("PERSIST_DIR", "./database")
COLLECTION_NAME = os.environ.get("COLLECTION_NAME", "knowledge_base_v2")

# 会话历史（SQLite，无需额外服务）
HISTORY_DB = os.environ.get("HISTORY_DB", "./database/chat_history.db")
MAX_HISTORY = env_number("MAX_HISTORY", 20)

# 文件上传
UPLOAD_DIR = "./knowledge"
ALLOWED_EXTENSIONS = {".pdf", ".docx"}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB

# Keep classic as rollout default until the live comparison is accepted.
RAG_MODE = os.environ.get("RAG_MODE", "classic")
AGENT_MAX_RETRIEVAL_ROUNDS = env_number("AGENT_MAX_RETRIEVAL_ROUNDS", 3)
AGENT_MAX_TOOL_CALLS = env_number("AGENT_MAX_TOOL_CALLS", 8)
AGENT_MAX_LLM_CALLS = env_number("AGENT_MAX_LLM_CALLS", 10)
AGENT_TOTAL_TIMEOUT_SECONDS = env_number("AGENT_TOTAL_TIMEOUT_SECONDS", 90, integer=False, minimum=.001)
LLM_TIMEOUT_SECONDS = env_number("LLM_TIMEOUT_SECONDS", 25, integer=False, minimum=.001)
STORAGE_TIMEOUT_SECONDS = env_number("STORAGE_TIMEOUT_SECONDS", 5, integer=False, minimum=.001)
TRACE_TIMEOUT_SECONDS = env_number("TRACE_TIMEOUT_SECONDS", 1, integer=False, minimum=.001)
MAX_LLM_INPUT_BYTES = env_number("MAX_LLM_INPUT_BYTES", 64000)
LLM_MAX_OUTPUT_TOKENS = env_number("LLM_MAX_OUTPUT_TOKENS", 1800)
TOOL_TIMEOUT_SECONDS = env_number("TOOL_TIMEOUT_SECONDS", 30, integer=False, minimum=.001)
RETRIEVAL_TOP_K = env_number("RETRIEVAL_TOP_K", 50)
RERANK_FINAL_K = env_number("RERANK_FINAL_K", 5)
MAX_CONTEXT_TOKENS = env_number("MAX_CONTEXT_TOKENS", 6000)
MAX_DOCUMENT_CONTEXT_CHARS = env_number("MAX_DOCUMENT_CONTEXT_CHARS", 2000)
MAX_HISTORY_CHARS = env_number("MAX_HISTORY_CHARS", 12000)
TRACE_DIR = os.environ.get("TRACE_DIR", "./logs/traces")
API_AUTH_MODE = os.environ.get("API_AUTH_MODE", "local")
API_AUTH_FILE = os.environ.get("API_AUTH_FILE", "")
API_REQUESTS_PER_MINUTE = env_number("API_REQUESTS_PER_MINUTE", 60)
API_DAILY_LLM_CALLS = env_number("API_DAILY_LLM_CALLS", 1000)
UPLOAD_TIMEOUT_SECONDS = env_number("UPLOAD_TIMEOUT_SECONDS", 120, integer=False, minimum=.001)


def validate_config():
    if API_AUTH_MODE not in ("local", "required"):
        raise ValueError("Invalid API_AUTH_MODE")
    if RAG_MODE not in ("classic", "agentic"):
        raise ValueError("Invalid configuration: RAG_MODE must be classic or agentic")
    if CHUNK_OVERLAP >= CHUNK_SIZE:
        raise ValueError("Invalid configuration: CHUNK_OVERLAP must be less than CHUNK_SIZE")
    if RERANK_FINAL_K > RETRIEVAL_TOP_K:
        raise ValueError("Invalid configuration: RERANK_FINAL_K must not exceed RETRIEVAL_TOP_K")
    for name in ("DEEPSEEK_MODEL", "EMBEDDING_MODEL", "RERANKER_MODEL", "COLLECTION_NAME", "PERSIST_DIR", "HISTORY_DB", "TRACE_DIR"):
        if not isinstance(globals()[name], str) or not globals()[name].strip():
            raise ValueError(f"Invalid configuration: {name} must not be blank")
    try:
        url = urlsplit(DEEPSEEK_BASE_URL)
        valid = (url.scheme in ("http", "https") and url.hostname and not url.username
                 and not url.password and not url.query and not url.fragment)
        url.port  # Validate malformed port numbers as well.
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Invalid configuration: DEEPSEEK_BASE_URL must be an HTTP(S) URL without credentials, query or fragment")


validate_config()
