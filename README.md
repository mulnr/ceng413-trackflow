# TrackFlow — Requirements, Sprints & Tests Tracker (CENG413)

TrackFlow is a stateless web application built for **CENG413 Software Quality Standards** at Okan University. It tracks **projects, epics, functional requirements, test cases, ordered test steps, sprints, test runs, and live derived statuses** with role-based permissions for **PM**, **Business Analyst (BA)**, and **QA Analyst**.

## Team Members
- **Ahmad Alrifai** — `220218312`
- **Shukri Gamal** — `210218355`
- **Moustafa Leila** — `220218353`
- **Feras Abu Alhasan** — `220218384`

## Features Implemented (FR-01 to FR-24)
- **Project & Epic (FR-01 to FR-04):** Create, edit, and archive projects; create, edit, and archive epics with priority (`critical`, `high`, `medium`, `low`).
- **Functional Requirements (FR-05 to FR-08):** Create and edit requirements with acceptance criteria, filter by epic/priority/derived status/search text, and view linked test cases.
- **Test Cases & Steps (FR-09 to FR-13):** Link test cases to requirements, add/remove ordered test steps, and copy test cases (with all steps) to the same or another requirement.
- **Sprints (FR-14 to FR-17):** Create sprints, add/remove requirements, and manage sprint lifecycle states (`planned`, `active`, `closed`).
- **Execution & Live Status (FR-18 to FR-24):** Run tests, record per-step results (`pass`, `fail`, `not_run`) with evidence notes, compute derived test and requirement statuses automatically (`domain.py`), display a live 3-column Sprint Board (`Waiting for Tests`, `Failed`, `Verified`), and retain full execution history.
- **Role-Based Permissions (Bonus):** Three roles (`pm`, `ba`, `qa`). A QA analyst cannot delete a requirement (`DELETE /api/requirements/{id}` and form delete return **HTTP 403**).

## Default Role Accounts (Local / Demo)
When `SEED_DEMO_USERS=true` (default), three role accounts are created idempotently on startup:

| Role | Username | Default Password (override via env) |
|---|---|---|
| Manager / PM | `pm` | `ceng413-demo` (`PM_ACCESS_KEY`) |
| Business Analyst | `ba` | `ceng413-demo` (`BA_ACCESS_KEY`) |
| QA Analyst | `qa` | `ceng413-demo` (`QA_ACCESS_KEY`) |

> In production on VibeHub, set `SECRET_KEY`, `PM_ACCESS_KEY`, `BA_ACCESS_KEY`, and `QA_ACCESS_KEY` as environment variables (never commit secrets).

## Run Locally
```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt httpx

# Run unit & integration tests
python -m unittest discover -s tests -v

# Start the server (default port 8080)
uvicorn app:app --host 127.0.0.1 --port 8080
```

Check health probes:
```bash
curl http://127.0.0.1:8080/healthz
curl http://127.0.0.1:8080/readyz
```

## Run with Docker
```bash
docker build -t ceng413-trackflow:local .
docker run --rm -p 8080:8080 \
  -e SECRET_KEY="local-dev-secret-change-me" \
  ceng413-trackflow:local
```

## Deploy on VibeHub (Stateless + Managed Database)
1. Push this repository to GitHub and connect it to your VibeHub project.
2. In VibeHub **Overview -> Topology**, click **+ Add component** and attach a **PostgreSQL** database so VibeHub injects `DATABASE_URL` automatically.
3. In VibeHub **Configuration -> Environment Variables**, add:
   - `SECRET_KEY`: a strong random string
   - `COOKIE_SECURE`: `true`
   - `PORT`: `8080` (match the service port in VibeHub)
   - Optional: `PM_ACCESS_KEY`, `BA_ACCESS_KEY`, `QA_ACCESS_KEY`
4. Configure probes to `/healthz` (liveness) and `/readyz` (readiness).
5. Trigger a build and verify Secret Scan, SAST, SCA, Image Scan, SBOM, and Build Gate all pass before approving deployment.

## Demo Walkthrough (60 Seconds)
1. Log in as `pm`, create a project (`DEMO`), add an epic (`Authentication`), and create `Sprint 1` (set state to `active`).
2. Log in as `ba`, add requirement `REQ-01` under the epic with acceptance criteria.
3. Log in as `pm`, open `Sprint 1` and add `REQ-01` (board shows it under **Waiting for Tests**).
4. Log in as `qa`, open `REQ-01`, add a test case with 2 steps, and start a test run linked to `Sprint 1`.
5. Mark Step 1 `pass` and Step 2 `fail` -> refresh the Sprint Board to see `REQ-01` immediately move to **Failed**.
6. Update Step 2 to `pass` -> refresh the Sprint Board to see `REQ-01` move to **Verified** (100%).

## AI Use Log
In accordance with CENG413 course rules on AI assistance:

| Tool | Task | What We Changed / Reviewed | One Mistake It Made & How We Fixed It |
|---|---|---|---|
| Gemini | Designing the relational schema (`db.py`) and dual PostgreSQL/SQLite adapter | Reviewed all foreign keys and cascade deletes, added `PRAGMA foreign_keys = ON` for SQLite, and verified `ON CONFLICT DO NOTHING` vs `INSERT OR IGNORE` idempotency across multi-worker startups. | Initially suggested storing session state only in an in-memory Python dictionary, which breaks stateless multi-worker deployments (`--workers 2`). We replaced it with HMAC-signed stateless `HttpOnly` cookies (`auth.py`). |
| Gemini | Writing derived-status rules (`domain.py`), FastAPI routes, and `tests/test_app.py` | Audited every role permission (`pm`/`ba`/`qa`), added CSRF token validation on all `POST` forms, removed verbose error traces from exception handlers, and ran all unit/integration tests locally. | Initial template draft linked to an external CDN font/CSS stylesheet. We removed all external CDN links and self-contained the CSS inside `templates/base.html`. |
