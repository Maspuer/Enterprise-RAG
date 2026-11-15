"""Strict evaluation inputs; validate the whole dataset before making calls."""
from typing import Annotated, Literal
import json
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError, model_validator

Label = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)]
REPORT_SCHEMA_VERSION = 4
DATASET_PATH = str(Path(__file__).with_name("dataset.json"))


class RequiredEvidenceGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["source", "document_id", "chunk_id"]
    any_of: list[Label] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def unique_alternatives(self):
        if len(set(self.any_of)) != len(self.any_of):
            raise ValueError("Duplicate evidence alternatives")
        return self


class EvaluationTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    expected_answer: Annotated[str, StringConstraints(min_length=1, max_length=12000)] | None = None
    expected_sources: list[Label] = Field(default_factory=list, max_length=100)
    expected_document_ids: list[Label] = Field(default_factory=list, max_length=100)
    expected_chunk_ids: list[Label] = Field(default_factory=list, max_length=100)
    keywords: list[Label] = Field(default_factory=list, max_length=100)
    expected_status: Literal["answered", "needs_clarification", "insufficient_evidence", "error"] | None = None
    expected_retrieval: bool | None = None
    expected_citations: bool | None = None
    required_evidence_groups: list[RequiredEvidenceGroup] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unambiguous_document_labels(self):
        if "expected_sources" in self.model_fields_set and "expected_document_ids" in self.model_fields_set:
            raise ValueError("Choose source filenames or document IDs")
        groups = [(group.kind, tuple(sorted(group.any_of))) for group in self.required_evidence_groups]
        if len(set(groups)) != len(groups):
            raise ValueError("Duplicate evidence groups")
        return self


class MultiTurnCase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turns: list[EvaluationTurn] = Field(min_length=1, max_length=20)


DATASET = TypeAdapter(Annotated[list[dict], Field(min_length=1, max_length=1000)])


def validate_dataset(value):
    index = None
    try:
        cases = DATASET.validate_python(value, strict=True)
        result = []
        for index, case in enumerate(cases):
            model = MultiTurnCase if "turns" in case else EvaluationTurn
            result.append(model.model_validate(case).model_dump(exclude_unset=True, exclude_none=True))
    except ValidationError as exc:
        # Exclude supplied input and validator exception messages from diagnostics.
        error = exc.errors(include_input=False, include_url=False)[0]
        location = ".".join(str(part) for part in ((index,) if index is not None else ()) + error["loc"])
        raise ValueError(f"Invalid evaluation dataset at {location or 'root'}: {error['type']}") from None
    return result


def parse_json(text):
    def invalid_constant(value):
        raise ValueError("JSON contains a nonfinite number")
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("JSON contains duplicate fields")
            result[key] = value
        return result
    return json.loads(text, parse_constant=invalid_constant,
                      object_pairs_hook=unique_fields)


def read_json(path):
    return parse_json(Path(path).read_text(encoding="utf-8"))


def load_dataset(path=DATASET_PATH):
    return validate_dataset(read_json(path))
