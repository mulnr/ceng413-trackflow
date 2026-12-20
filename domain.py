"""Core domain logic for derived test and requirement statuses.

Rules from CENG413 Term Project specification:
- Test case status from its step results:
    * Any step failed          -> 'failed'
    * All steps passed (>0)    -> 'passed'
    * Otherwise                -> 'not_run'
- Requirement status from its linked test cases' latest statuses:
    * Any test failed          -> 'failed'
    * All tests passed (>0)    -> 'verified'
    * Otherwise                -> 'waiting_for_tests'
"""

from typing import Iterable

VALID_PRIORITIES = ("critical", "high", "medium", "low")
VALID_SPRINT_STATES = ("planned", "active", "closed")
VALID_STEP_RESULTS = ("pass", "fail", "not_run")
VALID_ROLES = ("pm", "ba", "qa")


def derive_test_status(step_results: Iterable[str]) -> str:
    """Compute a test run / test case status from its step results."""
    results = list(step_results)
    if not results:
        return "not_run"
    if any(r == "fail" for r in results):
        return "failed"
    if all(r == "pass" for r in results):
        return "passed"
    return "not_run"


def derive_requirement_status(test_statuses: Iterable[str]) -> str:
    """Compute a requirement's derived status from its linked test statuses."""
    statuses = list(test_statuses)
    if not statuses:
        return "waiting_for_tests"
    if any(s == "failed" for s in statuses):
        return "failed"
    if all(s == "passed" for s in statuses):
        return "verified"
    return "waiting_for_tests"


def summarize_sprint_statuses(requirement_statuses: Iterable[str]) -> dict:
    """Summarize counts for a sprint board."""
    statuses = list(requirement_statuses)
    total = len(statuses)
    verified = sum(1 for s in statuses if s == "verified")
    failed = sum(1 for s in statuses if s == "failed")
    waiting = sum(1 for s in statuses if s == "waiting_for_tests")
    progress_pct = round((verified / total) * 100) if total else 0
    return {
        "total": total,
        "verified": verified,
        "failed": failed,
        "waiting": waiting,
        "progress_pct": progress_pct,
    }
