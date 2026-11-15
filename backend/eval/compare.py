"""Compare saved reports only when their captured inputs are compatible."""
import argparse
import json
import math
import re
from pathlib import Path
from backend.eval.schemas import REPORT_SCHEMA_VERSION


def _samples(summary, metric):
    count = summary.get("scored_counts", {}).get(metric)
    samples = summary.get("scored_samples", {}).get(metric)
    if (type(count) is not int or count <= 0 or not isinstance(samples, list)
            or len(samples) != count or any(not isinstance(sample, str) or
                re.fullmatch(r"(?:0|[1-9][0-9]*):(?:0|[1-9][0-9]*)", sample) is None for sample in samples)
            or len(set(samples)) != count):
        return None
    return set(samples)


def compare_reports(classic, agentic):
    reasons = []
    if classic.get("mode") != "classic" or agentic.get("mode") != "agentic":
        reasons.append("expected_classic_and_agentic_modes")
    for report in (classic, agentic):
        if report.get("report_schema_version") != REPORT_SCHEMA_VERSION:
            reasons.append("report_schema_mismatch")
        if not report.get("baseline", {}).get("comparison_ready"):
            reasons.append("baseline_not_ready")
        baseline = report.get("baseline", {})
        required = [report.get("dataset_sha256")]
        for side in ("before", "after"):
            required.extend(baseline.get(side, {}).get(key) for key in
                            ("configuration_sha256", "environment_sha256", "code_sha256"))
        required.extend(baseline.get(side, {}).get("sha256") for side in ("index_before", "index_after"))
        if any(not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None for value in required):
            reasons.append("missing_or_invalid_fingerprints")
        for key in ("configuration_sha256", "environment_sha256", "code_sha256"):
            if baseline.get("before", {}).get(key) != baseline.get("after", {}).get(key):
                reasons.append("run_changed")
        if baseline.get("index_before", {}).get("sha256") != baseline.get("index_after", {}).get("sha256"):
            reasons.append("run_changed")
        if any(baseline.get(side, {}).get("status") != "ready" or not baseline.get(side, {}).get("versioned")
               for side in ("index_before", "index_after")):
            reasons.append("index_not_ready")
    if classic.get("dataset_sha256") != agentic.get("dataset_sha256"):
        reasons.append("dataset_mismatch")
    left, right = classic.get("baseline", {}), agentic.get("baseline", {})
    for key in ("configuration_sha256", "environment_sha256", "code_sha256"):
        if left.get("before", {}).get(key) != right.get("before", {}).get(key):
            reasons.append(key + "_mismatch")
    if left.get("index_before", {}).get("sha256") != right.get("index_before", {}).get("sha256"):
        reasons.append("index_mismatch")
    deltas, warnings = {}, []
    if not reasons:
        for key, value in classic["summary"].items():
            other = agentic["summary"].get(key)
            if (key.startswith("avg_") or key in ("failure_rate", "p95_elapsed_sec")) and type(value) in (int, float) and type(other) in (int, float):
                metric = key.removeprefix("avg_")
                left_samples = _samples(classic["summary"], metric)
                right_samples = _samples(agentic["summary"], metric)
                if left_samples is None or right_samples is None or left_samples != right_samples:
                    warnings.append(key + "_different_or_invalid_scored_samples")
                elif not math.isfinite(value) or not math.isfinite(other):
                    warnings.append(key + "_invalid_score")
                else:
                    deltas[key] = other - value
    return {"comparable": not reasons, "reasons": list(dict.fromkeys(reasons)),
            "metric_warnings": warnings,
            "delta_agentic_minus_classic": deltas}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("classic_report")
    parser.add_argument("agentic_report")
    args = parser.parse_args()
    result = compare_reports(json.loads(Path(args.classic_report).read_text(encoding="utf-8")),
                             json.loads(Path(args.agentic_report).read_text(encoding="utf-8")))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    raise SystemExit(0 if result["comparable"] else 2)


if __name__ == "__main__":
    main()
