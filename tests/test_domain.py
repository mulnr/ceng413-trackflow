"""Unit tests for the core derived-status rules (CENG413 Slide 6)."""

import unittest

from domain import (
    derive_requirement_status,
    derive_test_status,
    summarize_sprint_statuses,
)


class DerivedStatusTests(unittest.TestCase):
    def test_test_status_any_step_failed_means_failed(self):
        self.assertEqual(derive_test_status(["pass", "fail", "not_run"]), "failed")
        self.assertEqual(derive_test_status(["fail"]), "failed")

    def test_test_status_all_steps_passed_means_passed(self):
        self.assertEqual(derive_test_status(["pass", "pass"]), "passed")

    def test_test_status_incomplete_or_empty_means_not_run(self):
        self.assertEqual(derive_test_status([]), "not_run")
        self.assertEqual(derive_test_status(["pass", "not_run"]), "not_run")

    def test_requirement_all_tests_passed_means_verified(self):
        self.assertEqual(derive_requirement_status(["passed", "passed"]), "verified")

    def test_requirement_any_test_failed_means_failed(self):
        self.assertEqual(derive_requirement_status(["passed", "failed"]), "failed")
        self.assertEqual(derive_requirement_status(["not_run", "failed"]), "failed")

    def test_requirement_some_not_run_or_empty_means_waiting(self):
        self.assertEqual(derive_requirement_status([]), "waiting_for_tests")
        self.assertEqual(derive_requirement_status(["passed", "not_run"]), "waiting_for_tests")

    def test_sprint_summary_counts_and_percentage(self):
        summary = summarize_sprint_statuses(
            ["verified", "verified", "failed", "waiting_for_tests"]
        )
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["verified"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["waiting"], 1)
        self.assertEqual(summary["progress_pct"], 50)


if __name__ == "__main__":
    unittest.main()
