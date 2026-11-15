"""Lazy model construction and budgeted JSON output."""

import asyncio
import json
from pydantic import ValidationError
from backend import config
from backend.services.errors import ServiceFailure
from backend.agent.state import BudgetExceeded


def load_llm(*, timeout=None, max_tokens=None):
    from langchain_openai import ChatOpenAI
    if not config.DEEPSEEK_API_KEY or config.DEEPSEEK_API_KEY == "sk-your-key-here":
        raise RuntimeError("DEEPSEEK_API_KEY is not configured")
    return ChatOpenAI(
        model=config.DEEPSEEK_MODEL, api_key=config.DEEPSEEK_API_KEY,
        base_url=config.DEEPSEEK_BASE_URL, temperature=0,
        max_tokens=max_tokens if max_tokens is not None else config.LLM_MAX_OUTPUT_TOKENS,
        timeout=timeout or config.LLM_TIMEOUT_SECONDS, max_retries=0,
    )


async def invoke_llm(messages, runtime, *, json_mode=False):
    # Includes instruction, history, question, schema and evidence. This is an
    # explicit UTF-8 budget, not a claimed count from the provider's tokenizer.
    payload = {"messages": messages}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    runtime.max_input_bytes = max(runtime.max_input_bytes, size)
    if size > config.MAX_LLM_INPUT_BYTES:
        runtime.event("input_budget", input_bytes=size, limit_bytes=config.MAX_LLM_INPUT_BYTES)
        raise BudgetExceeded("input_budget")
    from openai import APITimeoutError
    runtime.consume_llm()
    timeout = min(config.LLM_TIMEOUT_SECONDS, runtime.remaining())
    try:
        model = load_llm(timeout=timeout)
        if json_mode:
            model = model.bind(response_format={"type": "json_object"})
        response = await asyncio.wait_for(model.ainvoke(messages), timeout=timeout)
    except (TimeoutError, APITimeoutError) as exc:
        runtime.event("model_failure", error_type=type(exc).__name__)
        raise ServiceFailure("model_timeout") from None
    except Exception as exc:
        runtime.event("model_failure", error_type=type(exc).__name__)
        raise ServiceFailure("model_error") from None
    runtime.record_usage(getattr(response, "usage_metadata", None))
    return response


class StructuredModel:
    async def call(self, schema, instruction, payload, runtime):
        for attempt in range(2):
            messages = [
                ("system", instruction + "\n只返回满足以下 schema 的 JSON 对象。\n"
                 + json.dumps(schema.model_json_schema(), ensure_ascii=False)
                 + ("\n上次 JSON 无效，请严格遵守字段类型与约束。" if attempt else "")),
                ("human", json.dumps(payload, ensure_ascii=False)),
            ]
            response = await invoke_llm(messages, runtime, json_mode=True)
            try:
                return schema.model_validate_json(response.content)
            except (ValidationError, ValueError, TypeError) as exc:
                runtime.event("model_output_invalid", attempt=attempt + 1, error_type=type(exc).__name__)
        raise ServiceFailure("model_output_error")
