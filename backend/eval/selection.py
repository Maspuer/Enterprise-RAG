"""Reviewable paired-run selection and conservative call/output budgets; no config import."""
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from backend.eval.schemas import read_json


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case_indices: list[int] = Field(min_length=1, max_length=1000)
    repetitions: int = Field(default=1, ge=1, le=5)
    first_mode: Literal["classic", "agentic"] = "classic"
    max_qa_calls: int = Field(ge=1)
    dataset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    notes: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def unique_indices(self):
        if len(set(self.case_indices)) != len(self.case_indices) or min(self.case_indices) < 0:
            raise ValueError("Invalid case selection")
        return self


def load_selection(path):
    return Selection.model_validate(read_json(path))


def run_budget(turns, repetitions, llm_limit, output_limit, request_seconds):
    answers = turns * repetitions * 2
    return {"qa_turns": answers, "qa_calls_upper_bound": answers * llm_limit,
            "qa_output_tokens_upper_bound": answers * llm_limit * output_limit,
            "qa_request_seconds_upper_bound": answers * request_seconds,
            "judge_calls_upper_bound": 0, "judge_enabled": False,
            "input_tokens": None, "total_tokens": None, "currency_cost": None}
