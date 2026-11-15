"""Observable behavior only: these scores do not assess answer semantics."""

BEHAVIOR_METRICS = ("status_correct", "retrieval_behavior_correct", "citation_presence_correct",
                    "clarification_status_correct", "insufficient_evidence_status_correct", "behavior_correct")


def score_behavior(item, response):
    expected_status = item.get("expected_status")
    calls = response.get("usage", {}).get("tool_calls")
    # The current tools are knowledge search and neighboring context reads.
    # Count attempts (including errors), not only successful retrieval batches.
    retrieved = calls > 0 if type(calls) is int and calls >= 0 else None
    cited = bool(response["citations"]) if isinstance(response.get("citations"), list) else None
    scores = {"expected_status": expected_status,
              "expected_retrieval": item.get("expected_retrieval"),
              "expected_citations": item.get("expected_citations"),
              "actual_retrieval": retrieved, "actual_citations": cited}
    annotated = []
    for label, metric, actual in (
        ("expected_status", "status_correct", response.get("status")),
        ("expected_retrieval", "retrieval_behavior_correct", retrieved),
        ("expected_citations", "citation_presence_correct", cited),
    ):
        expected = item.get(label)
        scores[metric] = float(actual == expected) if expected is not None and actual is not None else None
        if expected is not None:
            annotated.append(scores[metric])
    for status, metric in (("needs_clarification", "clarification_status_correct"),
                           ("insufficient_evidence", "insufficient_evidence_status_correct")):
        scores[metric] = scores["status_correct"] if expected_status == status else None
    scores["behavior_correct"] = (float(all(annotated))
        if annotated and all(value is not None for value in annotated) else None)
    return scores
