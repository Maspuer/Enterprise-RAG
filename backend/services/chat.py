"""One public entry point for API, classic baseline and evaluation."""

import asyncio
import hashlib
import json
import logging
import re
import time
from uuid import uuid4
from backend import config
from backend.agent.state import Runtime, BudgetExceeded
from backend.agent.nodes import insufficient
from backend.agent.tools import KnowledgeTools
from backend.services.conversation import ConversationStore
from backend.services.llm import StructuredModel
from backend.services.errors import ServiceFailure, error_result
from backend.services.execution import run_blocking
from backend.services.tracing import write_trace

logger = logging.getLogger(__name__)


async def answer_question(question, session_id=None, mode=None, *, store=None, model=None,
                          tools=None, include_debug=False, request_id=None):
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError("Question must contain 1–4000 characters")
    if request_id is not None and not session_id:
        raise ValueError("Client request IDs require an explicit session ID")
    session_id = session_id or uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise ValueError("Invalid session ID")
    mode = mode or config.RAG_MODE
    if mode not in ("classic", "agentic"):
        raise ValueError("Invalid RAG_MODE")
    if request_id is not None and (not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id)):
        raise ValueError("Invalid request ID")
    runtime = Runtime(uuid4().hex)
    store, model, tools = store or ConversationStore(), model or StructuredModel(), tools or KnowledgeTools()
    fingerprint = hashlib.sha256(json.dumps([question.strip(), mode, include_debug], ensure_ascii=False).encode()).hexdigest()
    request = {"client_key": request_id, "fingerprint": fingerprint}
    def reservation_error(code):
        response = {**error_result(code), "session_id": session_id, "trace_id": runtime.trace_id,
                    "sources": [], "mode": mode, "usage": runtime.usage(), "steps": [], "trace_status": "not_written"}
        if include_debug:
            response.update(validation_feedback=[], evidence=[], retrieval_batches=[], events=[])
        return response
    try:
        replay = await run_blocking(store.reserve_request, session_id, runtime.trace_id, request_id, fingerprint,
            time.time() + max(0, runtime.deadline - time.monotonic()),
            deadline=min(runtime.deadline, time.monotonic() + config.STORAGE_TIMEOUT_SECONDS))
    except (ServiceFailure, TimeoutError) as exc:
        code = exc.code if isinstance(exc, ServiceFailure) else "storage_timeout"
        return reservation_error(code)
    except Exception:
        return reservation_error("storage_error")
    if replay is not None:
        # Stored usage describes original inference, not a new model call.
        return {**replay, "replayed": True, "replay_usage": runtime.usage()}
    try:
        result = await _answer_question(question, session_id, mode, store, model, tools, include_debug, runtime, request)
    finally:
        if time.monotonic() < runtime.deadline:
            try:
                await run_blocking(store.release_request, session_id, runtime.trace_id,
                    deadline=min(runtime.deadline, time.monotonic() + config.STORAGE_TIMEOUT_SECONDS))
            except Exception as exc:
                logger.warning("Request release failed type=%s", type(exc).__name__)
        # Expired/crashed owners cannot save; the next reservation replaces their lease.
    result["usage"] = runtime.usage()
    return result


async def _answer_question(question, session_id, mode, store, model, tools, include_debug, runtime, request):
    pending = {}
    request_timed_out = False
    try:
        async with asyncio.timeout(max(0, runtime.deadline - time.monotonic())) as request_scope:
            try:
                history, pending = await run_blocking(store.load, session_id,
                    deadline=min(runtime.deadline, time.monotonic() + config.STORAGE_TIMEOUT_SECONDS))
            except TimeoutError:
                runtime.event("storage_failure", operation="load", error_type="TimeoutError")
                raise ServiceFailure("storage_timeout") from None
            except Exception as exc:
                runtime.event("storage_failure", operation="load", error_type=type(exc).__name__)
                raise ServiceFailure("storage_error") from None
            if mode == "agentic":
                from backend.agent.graph import build_graph
                graph = build_graph(model, tools, runtime)
                state = await graph.ainvoke({"question": question.strip(), "history": history, "pending": pending},
                    config={"recursion_limit": 4 * config.AGENT_MAX_RETRIEVAL_ROUNDS + 12})
                if request_scope.expired():
                    raise TimeoutError
                result = state["result"]
            else:
                from backend.rag.qa_chain import run_classic
                result = await run_classic(question.strip(), history, runtime, tools, model, pending=pending)
    except BudgetExceeded as exc:
        if str(exc) == "deadline":
            request_timed_out = True
            result = error_result("request_timeout")
        else:
            result = insufficient(str(exc))
    except TimeoutError:
        request_timed_out = True
        result = error_result("request_timeout")
    except ServiceFailure as exc:
        logger.error("Chat failed trace=%s code=%s", runtime.trace_id, exc.code)
        result = error_result(exc.code)
    except Exception as exc:
        if request_scope.expired():
            # A dependency can swallow cancellation and then return partial state.
            request_timed_out = True
            result = error_result("request_timeout")
        else:
            # Exception class only: upstream messages may contain sensitive request data.
            logger.error("Chat failed trace=%s type=%s", runtime.trace_id, type(exc).__name__)
            result = error_result("internal_error")
    next_pending = result.pop("pending", {})
    cached_sources = list(dict.fromkeys(c["source"] for c in result["citations"]))
    if mode == "classic" and result["status"] == "answered":
        cached_sources = list(dict.fromkeys(e.source for e in runtime.evidence))
    request["response"] = {**result, "session_id": session_id, "trace_id": runtime.trace_id,
        "sources": cached_sources, "mode": mode, "usage": runtime.usage(),
        "steps": list(dict.fromkeys([e["node"] for e in runtime.events] + ["finalize"])),
        "trace_status": "unknown", "usage_scope": "through_generation_before_storage"}
    if include_debug:
        request["response"].update(validation_feedback=runtime.validation_feedback,
            evidence=[e.model_dump() for e in runtime.evidence], retrieval_batches=runtime.retrieval_batches,
            events=runtime.events)
    if result["status"] != "error":
        save_deadline = min(runtime.deadline, time.monotonic() + config.STORAGE_TIMEOUT_SECONDS)
        try:
            await run_blocking(store.save_turn, session_id, runtime.trace_id, question,
                               result["answer"], next_pending, request,
                               deadline=save_deadline)
        except TimeoutError:
            request_timed_out = save_deadline == runtime.deadline
            runtime.event("storage_failure", operation="save", error_type="TimeoutError")
            result = error_result("storage_timeout")
        except ServiceFailure as exc:
            result = error_result(exc.code)
        except Exception as exc:
            runtime.event("storage_failure", operation="save", error_type=type(exc).__name__)
            logger.error("Chat failed trace=%s code=storage_error", runtime.trace_id)
            result = error_result("storage_error")
    sources = list(dict.fromkeys(c["source"] for c in result["citations"]))
    if mode == "classic" and result["status"] == "answered":
        sources = list(dict.fromkeys(e.source for e in runtime.evidence))
    runtime.event("finalize", status=result["status"], exit_reason=result["exit_reason"])
    result.update(session_id=session_id, trace_id=runtime.trace_id, sources=sources, mode=mode,
                  usage=runtime.usage(), steps=list(dict.fromkeys(e["node"] for e in runtime.events)))
    result["trace_status"] = "skipped_deadline"
    if not request_timed_out and time.monotonic() < runtime.deadline:
        try:
            content = json.dumps({"trace_id": runtime.trace_id, "mode": mode,
                "events": runtime.events, "usage": result["usage"]}, ensure_ascii=False, indent=2)
            await run_blocking(write_trace, config.TRACE_DIR, runtime.trace_id, content,
                deadline=min(runtime.deadline, time.monotonic() + config.TRACE_TIMEOUT_SECONDS))
            result["trace_status"] = "written"
        except TimeoutError:
            result["trace_status"] = "timeout"
            logger.warning("Trace write timed out trace=%s", runtime.trace_id)
        except Exception as exc:
            result["trace_status"] = "error"
            logger.warning("Trace write failed trace=%s type=%s", runtime.trace_id, type(exc).__name__)
    # Response duration includes waiting for finalization; the trace snapshot
    # necessarily measures only the work before its own write.
    result["usage"] = runtime.usage()
    if include_debug:
        result["validation_feedback"] = runtime.validation_feedback
        result["evidence"] = [e.model_dump() for e in runtime.evidence]
        result["retrieval_batches"] = runtime.retrieval_batches
        result["events"] = runtime.events
    return result
