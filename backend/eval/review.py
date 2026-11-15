"""Read-only checks for recorded source reviews, without models or live indexes."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from backend.eval.schemas import DATASET_PATH, parse_json, read_json, validate_dataset

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class StrictRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Source(StrictRecord):
    filename: Text
    sha256: Digest

    @model_validator(mode="after")
    def plain_filename(self):
        if any(char in self.filename for char in '/\\:') or not self.filename.endswith(".pdf"):
            raise ValueError("Expected a PDF basename")
        return self


class Reference(StrictRecord):
    source: Text
    page: int = Field(ge=1)
    quote: Text


class TurnReview(StrictRecord):
    case_index: int = Field(ge=0)
    turn_index: int = Field(ge=0)
    status: Literal["source_checked", "needs_business_review", "behavior_only"]
    notes: Text
    references: list[Reference] = Field(default_factory=list, max_length=20)
    case_sha256: Digest | None = None

    @model_validator(mode="after")
    def source_review_needs_references(self):
        if self.status != "behavior_only" and not self.references:
            raise ValueError("Source reviews require references")
        return self


class ReviewManifest(StrictRecord):
    review_schema_version: int = Field(ge=1, le=2)
    dataset_sha256: Digest
    sources: list[Source] = Field(max_length=1000)
    turns: list[TurnReview] = Field(max_length=20000)

    @model_validator(mode="after")
    def unique_and_known_references(self):
        names = [source.filename for source in self.sources]
        positions = [(turn.case_index, turn.turn_index) for turn in self.turns]
        if len(set(names)) != len(names) or len(set(positions)) != len(positions):
            raise ValueError("Duplicate source or turn")
        if any(ref.source not in names for turn in self.turns for ref in turn.references):
            raise ValueError("Unknown reference source")
        if self.review_schema_version == 2 and any(turn.case_sha256 is None for turn in self.turns):
            raise ValueError("Version 2 requires a case fingerprint for every reviewed turn")
        return self


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def case_sha256(case):
    """Bind the whole validated case, including all turns and annotations.

    A change to any turn invalidates every review in that case; this deliberate
    conservative rule protects the historical context of multi-turn questions.
    It detects stale records, not whether a human actually reviewed new content.
    """
    content = json.dumps(case, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def check_review(dataset_path, manifest_path, knowledge_dir):
    dataset_bytes = Path(dataset_path).read_bytes()
    dataset = validate_dataset(parse_json(dataset_bytes.decode("utf-8")))
    manifest = ReviewManifest.model_validate(read_json(manifest_path))
    actual_turns = {(i, j) for i, case in enumerate(dataset)
                    for j, _ in enumerate(case.get("turns", [case]))}
    issues, pages = [], {}
    if hashlib.sha256(dataset_bytes).hexdigest() != manifest.dataset_sha256:
        issues.append({"code": "dataset_changed"})
    root = Path(knowledge_dir).resolve()
    from pypdf import PdfReader
    for source in manifest.sources:
        path = (root / source.filename).resolve()
        if not path.is_relative_to(root):
            issues.append({"code": "source_outside_directory", "source": source.filename})
            continue
        try:
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != source.sha256:
                issues.append({"code": "source_changed", "source": source.filename})
                continue
            pages[source.filename] = [page.extract_text() or "" for page in PdfReader(BytesIO(content)).pages]
        except Exception as exc:
            issues.append({"code": "source_unreadable", "source": source.filename, "type": type(exc).__name__})
    counts = {key: 0 for key in ("source_checked", "needs_business_review", "behavior_only")}
    recorded = set()
    for turn in manifest.turns:
        position = (turn.case_index, turn.turn_index)
        location = {"case_index": turn.case_index, "turn_index": turn.turn_index}
        if position not in actual_turns:
            issues.append({"code": "unknown_turn", **location})
            continue
        recorded.add(position)
        counts[turn.status] += 1
        if turn.case_sha256 is not None and turn.case_sha256 != case_sha256(dataset[turn.case_index]):
            issues.append({"code": "reviewed_case_changed", **location})
        for ref in turn.references:
            if ref.source not in pages:
                continue  # The source error is already recorded.
            if ref.page > len(pages[ref.source]):
                issues.append({"code": "page_missing", **location, "source": ref.source, "page": ref.page})
            elif re.sub(r"\s+", "", ref.quote) not in re.sub(r"\s+", "", pages[ref.source][ref.page - 1]):
                issues.append({"code": "quote_missing", **location, "source": ref.source, "page": ref.page})
    return {"consistent": not issues, "total_turns": len(actual_turns),
            "review_schema_version": manifest.review_schema_version,
            "case_binding_complete": all(turn.case_sha256 is not None for turn in manifest.turns),
            "recorded_review_counts": counts, "unreviewed_turns": len(actual_turns - recorded),
            "unreviewed_positions": [{"case_index": i, "turn_index": j} for i, j in sorted(actual_turns - recorded)],
            "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=DATASET_PATH)
    parser.add_argument("--manifest", default=str(Path(__file__).with_name("dataset_review.json")))
    parser.add_argument("--knowledge-dir", default=str(Path(__file__).resolve().parents[2] / "knowledge"))
    args = parser.parse_args(argv)
    try:
        result = check_review(args.dataset, args.manifest, args.knowledge_dir)
    except Exception as exc:
        result = {"consistent": False, "issues": [{"code": "invalid_review_input", "type": type(exc).__name__}]}
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0 if result["consistent"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
