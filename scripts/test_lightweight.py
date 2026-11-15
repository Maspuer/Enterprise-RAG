"""Explicit partial suite for work that does not load local ML models."""
from pathlib import Path
import unittest


def main():
    directory = Path(__file__).resolve().parents[1] / "tests"
    patterns = ("test_agent_flow.py", "test_foundation.py", "test_evaluation.py",
                "test_failures.py", "test_frontend.py", "test_budgets.py",
                "test_configuration.py", "test_eval_contract.py", "test_trace_retention.py",
                "test_eval_behavior.py", "test_eval_review.py", "test_evidence_coverage.py",
                "test_model_probe.py", "test_local_models.py", "test_paired_evaluation.py", "test_answer_policy.py",
                "test_classic_validation.py", "test_agent_verdict.py", "test_clarification.py",
                "test_agent_history.py", "test_session_requests.py", "test_eval_expansion.py",
                "test_access.py", "test_workers.py", "test_adversarial.py")
    print("Partial suite only: excludes test_indexing.py and test_index_management.py; use unittest discover for full validation.", flush=True)
    suite = unittest.TestSuite()
    for pattern in patterns:
        suite.addTests(unittest.defaultTestLoader.discover(str(directory), pattern=pattern))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
