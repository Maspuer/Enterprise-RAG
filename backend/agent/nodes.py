import re
from backend import config
from backend.agent import prompts
from backend.agent.schemas import Plan, Assessment, Draft, Verdict
from backend.agent.tools import call_knowledge
from backend.services.answer_policy import answer_issues


def insufficient(reason, missing=None):
    answer = "现有资料不足以可靠回答这个问题，建议补充产品信息或联系人工客服。"
    if missing:
        answer += "待确认事项：" + "；".join(missing[:3]) + "。"
    return {"answer": answer, "status": "insufficient_evidence", "citations": [], "exit_reason": reason}


class Nodes:
    def __init__(self, model, tools, runtime):
        self.model, self.tools, self.runtime = model, tools, runtime

    def payload(self, state):
        return {"question": state.get("resolved_question", state["question"]),
                "user_question": state["question"],
                "history": state.get("history", []),
                "pending": state.get("pending", {}),
                "subquestions": state.get("subquestions", []),
                "evidence": [e.model_dump() for e in self.runtime.evidence],
                "missing_information": state.get("missing_information", [])}

    async def understand(self, state):
        plan = await self.model.call(Plan, prompts.PLAN, {
            "question": state["question"], "history": state["history"], "pending": state["pending"],
        }, self.runtime)
        self.runtime.event("understand", action=plan.action)
        update = {"resolved_question": plan.resolved_question, "subquestions": plan.subquestions,
                  "queries": plan.queries, "next_action": "retrieve"}
        if plan.action == "greet":
            update.update(next_action="end", result={"answer": "您好！请告诉我您想了解的产品或售后问题。",
                          "status": "answered", "citations": [], "exit_reason": "greeting"})
        elif plan.action == "clarify":
            update.update(next_action="end", result=self.clarification(plan.clarification, plan.resolved_question))
        return update

    @staticmethod
    def clarification(question, resolved_question):
        return {"answer": question, "status": "needs_clarification", "citations": [],
                "exit_reason": "clarification", "pending": {"question": resolved_question, "clarification": question}}

    async def retrieve(self, state):
        runtime = self.runtime
        if runtime.retrieval_rounds >= config.AGENT_MAX_RETRIEVAL_ROUNDS:
            return {"next_action": "end", "result": insufficient("retrieval_budget", state.get("missing_information"))}
        runtime.retrieval_rounds += 1
        old_ids = {e.chunk_id for e in runtime.evidence}
        additions, executed = [], 0
        for query in state.get("queries", []):
            normalized = re.sub(r"\s+", "", query).casefold()
            if normalized in runtime.seen_queries:
                continue
            runtime.seen_queries.add(normalized)
            runtime.consume_tool()
            docs = await call_knowledge(self.tools.search_knowledge, runtime, query, {})
            additions.extend(docs)
            executed += 1
            runtime.record_retrieval("search", docs, query)
            runtime.event("search", query=query, evidence_ids=[e.chunk_id for e in docs])
        for chunk_id in state.get("context_ids", []):
            if chunk_id not in old_ids or chunk_id in runtime.seen_context:
                continue
            runtime.seen_context.add(chunk_id)
            runtime.consume_tool()
            docs = await call_knowledge(self.tools.get_document_context, runtime, chunk_id)
            additions.extend(docs)
            executed += 1
            runtime.record_retrieval("context", docs)
            runtime.event("context", evidence_ids=[e.chunk_id for e in docs])
        # New evidence gets room first, then retained earlier evidence.
        runtime.evidence = runtime.bound_evidence(additions + runtime.evidence)
        new_ids = {e.chunk_id for e in runtime.evidence} - old_ids
        if not executed or (runtime.retrieval_rounds > 1 and not new_ids):
            return {"next_action": "end", "result": insufficient("no_progress", state.get("missing_information"))}
        return {"next_action": "assess"}

    async def assess(self, state):
        payload = self.payload(state)
        payload["previous_queries"] = sorted(self.runtime.seen_queries)
        assessment = await self.model.call(Assessment, prompts.ASSESS, payload, self.runtime)
        self.runtime.event("assess", action=assessment.action)
        update = {"missing_information": assessment.missing_information,
                  "queries": assessment.queries if assessment.action == "search" else [],
                  "context_ids": assessment.context_ids if assessment.action == "context" else []}
        if assessment.action == "answer" and self.runtime.evidence:
            update["next_action"] = "generate"
        elif assessment.action in ("search", "context"):
            update["next_action"] = "retrieve"
        elif assessment.action == "clarify":
            update.update(next_action="end", result=self.clarification(
                assessment.clarification, state["resolved_question"]))
        else:
            update.update(next_action="end", result=insufficient("insufficient_evidence", assessment.missing_information))
        return update

    async def generate(self, state):
        payload = self.payload(state)
        payload["repair_issues"] = state.get("repair_issues", [])
        draft = await self.model.call(Draft, prompts.GENERATE, payload, self.runtime)
        self.runtime.event("generate")
        return {"draft": draft.model_dump()}

    async def validate(self, state):
        draft = Draft.model_validate(state["draft"])
        evidence = {e.chunk_id: e for e in self.runtime.evidence}
        issues = answer_issues("\n".join(claim.text for claim in draft.claims))
        if any(cid not in evidence for claim in draft.claims for cid in claim.evidence_ids):
            issues.append("引用不存在，必须仅使用提供的证据 ID。")
        issue_source = "program" if issues else "model"
        if not issues:
            verdict = await self.model.call(Verdict, prompts.VALIDATE,
                {**self.payload(state), "draft": draft.model_dump()}, self.runtime)
            issues = verdict.failure_issues
        if issues:
            self.runtime.validation_feedback.append({"source": issue_source, "repair_attempt": self.runtime.repairs,
                                                     "issues": list(issues)})
            self.runtime.event("validate", supported=False, issue_source=issue_source, issue_count=len(issues))
            if self.runtime.repairs < 1:
                self.runtime.repairs += 1
                return {"next_action": "generate", "repair_issues": issues}
            return {"next_action": "end", "result": insufficient("validation_failed")}
        ids = list(dict.fromkeys(cid for c in draft.claims for cid in c.evidence_ids))
        labels = {cid: i + 1 for i, cid in enumerate(ids)}
        answer = "\n\n".join(c.text + " " + "".join(f"[{labels[cid]}]" for cid in dict.fromkeys(c.evidence_ids))
                               for c in draft.claims)
        self.runtime.event("validate", supported=True)
        return {"next_action": "end", "result": {"answer": answer, "status": "answered",
            "citations": [{**evidence[cid].citation(), "number": labels[cid]} for cid in ids],
            "exit_reason": "validated"}}
