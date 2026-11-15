from typing import Literal, Annotated
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rewrite(StrictModel):
    query: ShortText


class ClassicRewrite(Rewrite):
    pricing_intent: Literal["general_fees", "specific_price", "other"]
    action: Literal["search", "clarify", "greet"] = "search"
    clarification: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def check_clarification(self):
        if self.action == "clarify" and not self.clarification.strip():
            raise ValueError("clarify needs a question")
        return self


class Plan(StrictModel):
    action: Literal["search", "clarify", "greet"]
    resolved_question: ShortText
    subquestions: list[ShortText] = Field(default_factory=list, max_length=4)
    queries: list[ShortText] = Field(default_factory=list, max_length=3)
    clarification: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def check_action(self):
        if self.action == "search" and not self.queries:
            raise ValueError("search needs queries")
        if self.action == "clarify" and not self.clarification.strip():
            raise ValueError("clarify needs a question")
        return self


class Assessment(StrictModel):
    action: Literal["answer", "search", "context", "clarify", "stop"]
    missing_information: list[ShortText] = Field(default_factory=list, max_length=5)
    queries: list[ShortText] = Field(default_factory=list, max_length=3)
    context_ids: list[ShortText] = Field(default_factory=list, max_length=2)
    clarification: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def check_action(self):
        if self.action == "search" and not self.queries:
            raise ValueError("search needs queries")
        if self.action == "context" and not self.context_ids:
            raise ValueError("context needs IDs")
        if self.action == "clarify" and not self.clarification.strip():
            raise ValueError("clarify needs a question")
        return self


class Claim(StrictModel):
    text: str = Field(min_length=1, max_length=1200)
    evidence_ids: list[ShortText] = Field(min_length=1, max_length=5)


class Draft(StrictModel):
    claims: list[Claim] = Field(min_length=1, max_length=8)


class Verdict(StrictModel):
    supported: StrictBool
    issues: list[ShortText] = Field(default_factory=list, max_length=5)

    @property
    def failure_issues(self):
        if self.issues:
            return list(self.issues)
        return [] if self.supported else ["回答缺少充分支持，请检查适用条件。"]


class ClassicVerdict(StrictModel):
    facts_supported: StrictBool = Field(description="事实、价格、期限及必要条件是否均有证据")
    scope_respected: StrictBool = Field(description="是否符合用户确认的型号与问题范围，通用问题未展开具体价目表")
    clarification_appropriate: StrictBool = Field(description="是否没有无必要的追问；通用收费已有说明时再索要型号为 false")
    obligations_supported: StrictBool = Field(description="是否没有扩大责任；仅凭不含运费推出用户承担运费为 false")
    issues: list[ShortText] = Field(default_factory=list, max_length=5)
    response_status: Literal["answered", "needs_clarification"] = "answered"

    @property
    def failure_issues(self):
        # Program owns the conjunction and supplies actionable feedback even
        # when the model flags a failed check without writing an issue.
        requirements = {
            "facts_supported": "删除缺乏证据的事实，保留准确价格、期限及必要条件。",
            "scope_respected": "按用户确认的型号与问题范围回答，通用收费不得展开具体价目表。",
            "clarification_appropriate": "删除无必要追问；通用收费已有说明时不要追加索要型号。",
            "obligations_supported": "删除无依据的责任承诺；不含运费不代表用户必须承担运费。",
        }
        failures = [message for name, message in requirements.items() if not getattr(self, name)]
        return list(dict.fromkeys(failures + self.issues))


class Evidence(StrictModel):
    chunk_id: str
    document_id: str
    text: str
    source: str
    chunk_index: int = 0
    page: int | None = None  # one-based, display-ready
    section: str | None = None
    score: float | None = None
    product: str | None = None
    model: str | None = None
    version: str | None = None
    effective_date: str | None = None

    def citation(self):
        from backend.services.answer_policy import display_excerpt
        return {"evidence_id": self.chunk_id, "document_id": self.document_id,
                "source": self.source, "page": self.page, "section": self.section,
                "excerpt": display_excerpt(self.text)[:350]}
