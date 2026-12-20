"""End-to-end integration tests for TrackFlow (FR-01 to FR-24, RBAC, Security)."""

import os
import re
import tempfile
import unittest

from fastapi.testclient import TestClient

import app as trackflow_app
import db as trackflow_db


class TrackFlowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.fd)
        os.environ["DB_PATH"] = self.db_path
        os.environ.pop("DATABASE_URL", None)
        os.environ["SECRET_KEY"] = "test-only-signing-key"
        os.environ["DEMO_DEFAULT_KEY"] = "ceng413-demo"
        trackflow_db.init_db()
        self.client = TestClient(trackflow_app.app)

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _login(self, username: str, password: str = "ceng413-demo") -> str:
        resp = self.client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        match = re.search(r'name="csrf_token" value="([^"]+)"', resp.text)
        self.assertIsNotNone(match, "CSRF token should be present in rendered HTML")
        return match.group(1)

    def test_health_and_readiness_without_auth(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        ready = self.client.get("/readyz")
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.json()["status"], "ready")

    def test_about_page_shows_team_members(self):
        resp = self.client.get("/about")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Ahmad Alrifai", resp.text)
        self.assertIn("220218312", resp.text)
        self.assertIn("Shukri Gamal", resp.text)
        self.assertIn("Moustafa Leila", resp.text)
        self.assertIn("Feras Abu Alhasan", resp.text)

    def test_unauthenticated_redirects_to_login(self):
        resp = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp.status_code, 303)
        self.assertEqual(resp.headers["location"], "/login")

    def test_full_demo_workflow_and_live_board_updates(self):
        # 1. PM creates project, epic, and sprint
        pm_csrf = self._login("pm")
        r = self.client.post(
            "/projects",
            data={"code": "DEMO", "name": "CENG413 Demo", "description": "Tracker", "csrf_token": pm_csrf},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        proj_id = int(r.headers["location"].rsplit("/", 1)[-1])

        r = self.client.post(
            f"/projects/{proj_id}/epics",
            data={"title": "Authentication", "priority": "high", "csrf_token": pm_csrf},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)

        r = self.client.post(
            f"/projects/{proj_id}/sprints",
            data={"name": "Sprint 1", "goal": "Core flow", "csrf_token": pm_csrf},
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        sprint_id = int(r.headers["location"].rsplit("/", 1)[-1])

        # Activate sprint
        self.client.post(
            f"/sprints/{sprint_id}/state",
            data={"state": "active", "csrf_token": pm_csrf},
        )

        # 2. BA creates requirement with acceptance criteria
        ba_csrf = self._login("ba")
        with trackflow_db.get_db() as db:
            epic_id = db.fetchone("SELECT id FROM epics WHERE project_id = ?", (proj_id,))["id"]

        r = self.client.post(
            f"/projects/{proj_id}/requirements",
            data={
                "epic_id": epic_id,
                "code": "REQ-01",
                "title": "User login with <script>alert(1)</script>",
                "acceptance_criteria": "Given valid credentials, user sees dashboard.",
                "priority": "critical",
                "csrf_token": ba_csrf,
            },
            follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        req_id = int(r.headers["location"].rsplit("/", 1)[-1])

        # Verify XSS escaping on requirement page
        req_page = self.client.get(f"/requirements/{req_id}")
        self.assertNotIn("<script>alert(1)</script>", req_page.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", req_page.text)

        # 3. PM adds requirement to sprint -> board shows waiting_for_tests
        pm_csrf = self._login("pm")
        self.client.post(
            f"/sprints/{sprint_id}/requirements/add",
            data={"requirement_id": req_id, "csrf_token": pm_csrf},
        )
        board = self.client.get(f"/api/sprints/{sprint_id}/board").json()
        self.assertEqual(board["summary"]["waiting"], 1)
        self.assertEqual(board["requirements"][0]["derived_status"], "waiting_for_tests")

        # 4. QA creates test case, adds 2 steps, copies test case, and cannot delete requirement (403!)
        qa_csrf = self._login("qa")
        del_api = self.client.delete(f"/api/requirements/{req_id}")
        self.assertEqual(del_api.status_code, 403)

        del_form = self.client.post(
            f"/requirements/{req_id}/delete",
            data={"csrf_token": qa_csrf},
        )
        self.assertEqual(del_form.status_code, 403)

        r = self.client.post(
            f"/requirements/{req_id}/test-cases",
            data={"title": "Verify login", "preconditions": "User seeded", "csrf_token": qa_csrf},
            follow_redirects=False,
        )
        tc_id = int(r.headers["location"].rsplit("/", 1)[-1])

        self.client.post(
            f"/test-cases/{tc_id}/steps",
            data={"action": "Open /login", "expected_result": "Form renders", "csrf_token": qa_csrf},
        )
        self.client.post(
            f"/test-cases/{tc_id}/steps",
            data={"action": "Submit valid creds", "expected_result": "Redirect to /", "csrf_token": qa_csrf},
        )

        # Copy test case (FR-13) and verify steps are copied
        copy_resp = self.client.post(
            f"/test-cases/{tc_id}/copy",
            data={"target_requirement_id": req_id, "csrf_token": qa_csrf},
            follow_redirects=False,
        )
        self.assertEqual(copy_resp.status_code, 303)
        copied_tc_id = int(copy_resp.headers["location"].rsplit("/", 1)[-1])
        with trackflow_db.get_db() as db:
            copied_steps = db.fetchall("SELECT * FROM test_steps WHERE test_case_id = ?", (copied_tc_id,))
            self.assertEqual(len(copied_steps), 2)
            # Remove copied test case so single test case controls REQ-01 cleanly
            db.execute("DELETE FROM test_cases WHERE id = ?", (copied_tc_id,))

        # 5. QA starts test run and fails step 2 -> live board flips to FAILED immediately
        run_resp = self.client.post(
            f"/test-cases/{tc_id}/runs",
            data={"sprint_id": str(sprint_id), "notes": "Demo run", "csrf_token": qa_csrf},
            follow_redirects=False,
        )
        run_id = int(run_resp.headers["location"].rsplit("/", 1)[-1])

        with trackflow_db.get_db() as db:
            step_res = db.fetchall(
                "SELECT id FROM test_step_results WHERE test_run_id = ? ORDER BY id ASC",
                (run_id,),
            )
        self.assertEqual(len(step_res), 2)

        self.client.post(
            f"/runs/{run_id}/steps/{step_res[0]['id']}",
            data={"result": "pass", "evidence_note": "OK", "csrf_token": qa_csrf},
        )
        self.client.post(
            f"/runs/{run_id}/steps/{step_res[1]['id']}",
            data={"result": "fail", "evidence_note": "500 on submit", "csrf_token": qa_csrf},
        )

        board = self.client.get(f"/api/sprints/{sprint_id}/board").json()
        self.assertEqual(board["summary"]["failed"], 1)
        self.assertEqual(board["requirements"][0]["derived_status"], "failed")

        # 6. QA updates step 2 to pass -> live board flips to VERIFIED (100%)
        self.client.post(
            f"/runs/{run_id}/steps/{step_res[1]['id']}",
            data={"result": "pass", "evidence_note": "Fixed and retested", "csrf_token": qa_csrf},
        )
        board = self.client.get(f"/api/sprints/{sprint_id}/board").json()
        self.assertEqual(board["summary"]["verified"], 1)
        self.assertEqual(board["summary"]["progress_pct"], 100)
        self.assertEqual(board["requirements"][0]["derived_status"], "verified")

        # 7. Filter requirements by derived status (FR-07)
        filtered = self.client.get(f"/projects/{proj_id}?status=verified")
        self.assertEqual(filtered.status_code, 200)
        self.assertIn("REQ-01", filtered.text)

    def test_csrf_rejection_on_post(self):
        self._login("pm")
        resp = self.client.post(
            "/projects",
            data={"code": "BAD", "name": "No CSRF", "csrf_token": "wrong-token"},
        )
        self.assertEqual(resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
