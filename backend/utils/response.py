from pydantic import BaseModel
from typing import Any, Optional


class ApiResponse(BaseModel):
    status: str = "success"
    message: str = ""
    data: Optional[Any] = None


class ErrorResponse(BaseModel):
    status: str = "error"
    message: str
    detail: Optional[str] = None


def success(message: str = "", data: Any = None) -> dict:
    return {"status": "success", "message": message, "data": data}


def error(message: str, detail: str = None) -> dict:
    return {"status": "error", "message": message, "detail": detail}
