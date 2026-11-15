"""Per-run counters are program-owned, never accepted from model output."""

import hashlib
import time
from dataclasses import dataclass, field
from typing import TypedDict
from backend import config


class BudgetExceeded(Exception):
    pass


class AgentState(TypedDict, total=False):
    question: str
    history: list[dict]
    pending: dict
    resolved_question: str
    subquestions: list[str]
    queries: list[str]
    context_ids: list[str]
    missing_information: list[str]
    next_action: str
    draft: dict
    repair_issues: list[str]
    result: dict


@dataclass
class Runtime:
    trace_id: str
    started: float = field(default_factory=time.monotonic)
    llm_calls: int = 0
    tool_calls: int = 0
    retrieval_rounds: int = 0
    repairs: int = 0
    known_tokens: int = 0
    usage_complete: bool = True
    usage_responses: int = 0
    deadline: float = field(init=False)
    max_input_bytes: int = 0
    evidence: list = field(default_factory=list)
    retrieval_batches: list = field(default_factory=list)
    seen_queries: set = field(default_factory=set)
    seen_context: set = field(default_factory=set)
    events: list = field(default_factory=list)
    validation_feedback: list = field(default_factory=list)  # debug/evaluation only; never default traces

    def __post_init__(self):
        self.deadline = self.started + config.AGENT_TOTAL_TIMEOUT_SECONDS

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BudgetExceeded("deadline")
        return remaining

    def consume_llm(self):
        self.remaining()
        if self.llm_calls >= config.AGENT_MAX_LLM_CALLS:
            raise BudgetExceeded("llm_budget")
        self.llm_calls += 1

    def consume_tool(self):
        self.remaining()
        if self.tool_calls >= config.AGENT_MAX_TOOL_CALLS:
            raise BudgetExceeded("tool_budget")
        self.tool_calls += 1

    def record_usage(self, usage):
        self.usage_responses += 1
        if usage and isinstance(usage.get("total_tokens"), int):
            self.known_tokens += usage["total_tokens"]
        else:
            self.usage_complete = False

    def bound_evidence(self, evidence):
        # UTF-8 byte count is a conservative upper bound for byte-level tokenizers.
        # Leave room for instructions, history and schema; this budget covers evidence only.
        remaining = config.MAX_CONTEXT_TOKENS
        result, seen = [], set()
        for item in evidence:
            if item.chunk_id in seen:
                continue
            cost = len(item.model_dump_json().encode("utf-8"))
            if cost > remaining:
                continue
            result.append(item)
            seen.add(item.chunk_id)
            remaining -= cost
        return result

    def record_retrieval(self, kind, evidence, query=None):
        """Keep tool rank before context pruning; no document text or raw query."""
        batch = {"kind": kind, "round": self.retrieval_rounds,
                 "tool_call": self.tool_calls,
                 "results": [{"chunk_id": e.chunk_id, "document_id": e.document_id,
                              "source": e.source, "rank": rank}
                             for rank, e in enumerate(evidence, 1)]}
        if query is not None:
            batch["query_hash"] = hashlib.sha256(query.encode()).hexdigest()[:16]
        self.retrieval_batches.append(batch)

    def event(self, node, **fields):
        # Do not persist plaintext questions/queries or model reasoning by default.
        if "query" in fields:
            fields["query_hash"] = hashlib.sha256(fields.pop("query").encode()).hexdigest()[:16]
        self.events.append({"node": node, "elapsed_sec": round(time.monotonic() - self.started, 3), **fields})

    def usage(self):
        return {"llm_calls": self.llm_calls, "tool_calls": self.tool_calls,
                "retrieval_rounds": self.retrieval_rounds,
                "max_input_bytes": self.max_input_bytes,
                "total_tokens": self.known_tokens if self.usage_complete and self.usage_responses == self.llm_calls else None,
                "elapsed_sec": round(time.monotonic() - self.started, 3)}
