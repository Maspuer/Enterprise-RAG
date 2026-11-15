"""Validate untrusted API JSON before it enters Streamlit session state."""
import math
import re

METRICS = ("avg_hit_rate", "avg_mrr", "avg_faithfulness", "avg_answer_relevance")


def mapping(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid response object")
    return value


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid response text")
    return value


def number(value, *, integer=False, minimum=0, maximum=None):
    if (type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)) or value < minimum
            or (integer and type(value) is not int) or (maximum is not None and value > maximum)):
        raise ValueError("Invalid response number")
    return value


def string_list(value):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("Invalid response list")
    return value


def chat_response(value):
    data = mapping(value)
    result = {**data, "answer": text(data.get("answer")), "status": data.get("status", "answered")}
    if result["status"] not in ("answered", "needs_clarification", "insufficient_evidence", "error"):
        raise ValueError("Invalid response status")
    session_id = data.get("session_id")
    if session_id is not None:
        if not isinstance(session_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id) is None:
            raise ValueError("Invalid response session")
        result["session_id"] = session_id
    result["sources"] = string_list(data.get("sources", []))
    result["steps"] = string_list(data.get("steps", []))
    citations = data.get("citations", [])
    if not isinstance(citations, list):
        raise ValueError("Invalid citations")
    result["citations"] = []
    for citation in citations:
        item = mapping(citation)
        page = item.get("page")
        section = item.get("section")
        excerpt = item.get("excerpt", "")
        if not isinstance(excerpt, str) or (section is not None and not isinstance(section, str)):
            raise ValueError("Invalid citation location")
        result["citations"].append({**item, "number": number(item.get("number"), integer=True, minimum=1),
            "source": text(item.get("source")), "page": number(page, integer=True, minimum=1) if page is not None else None,
            "section": section, "excerpt": excerpt})
    usage = mapping(data.get("usage", {}))
    result["usage"] = {**usage, "retrieval_rounds": number(usage.get("retrieval_rounds", 0), integer=True),
                       "elapsed_sec": number(usage.get("elapsed_sec", 0))}
    for key in ("trace_id", "exit_reason"):
        if key in data:
            result[key] = text(data[key])
    return result


def upload_response(value):
    data = mapping(value)
    if data.get("status") != "success":
        raise ValueError("Upload did not succeed")
    return text(data.get("message"))


def evaluation_response(value):
    data = mapping(value)
    if data.get("status") != "success":
        raise ValueError("Evaluation did not succeed")
    summary = mapping(data.get("summary"))
    return {key: number(summary[key], maximum=1) if summary.get(key) is not None else None for key in METRICS}
