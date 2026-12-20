"""TrackFlow — CENG413 Requirements, Sprints & Tests Tracker.

Implements all 24 functional requirements (FR-01 to FR-24) with role-based
permissions (PM, BA, QA), full traceability (Epic -> Requirement -> Test Case
-> Step -> Result), live derived statuses, and stateless DB persistence.
"""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from auth import (
    SESSION_COOKIE_NAME,
    decode_session,
    encode_session,
    make_csrf_token,
    verify_csrf,
    verify_password,
)
from db import check_db_ready, get_db, init_db
from domain import (
    VALID_PRIORITIES,
    VALID_SPRINT_STATES,
    VALID_STEP_RESULTS,
    derive_requirement_status,
    derive_test_status,
    summarize_sprint_statuses,
)

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

TEAM_MEMBERS = [
    {"name": "Ahmad Alrifai", "student_id": "220218312"},
    {"name": "Shukri Gamal", "student_id": "210218355"},
    {"name": "Moustafa Leila", "student_id": "220218353"},
    {"name": "Feras Abu Alhasan", "student_id": "220218384"},
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="TrackFlow — CENG413 Tracker", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Health & Readiness Probes (registered before any auth checks)
# ---------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return JSONResponse({"status": "ok"}, status_code=200)


@app.get("/readyz")
def readyz():
    if check_db_ready():
        return JSONResponse({"status": "ready"}, status_code=200)
    return JSONResponse({"status": "not_ready"}, status_code=503)


# ---------------------------------------------------------------------------
# Safe Global Error Handling (never expose stack traces in responses)
# ---------------------------------------------------------------------------
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    if exc.status_code == 401:
        return RedirectResponse(url="/login", status_code=303)
    return HTMLResponse(
        content=f"<h1>Error {exc.status_code}</h1><p>{exc.detail}</p><p><a href='/'>Back to Dashboard</a></p>",
        status_code=exc.status_code,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, _exc: Exception):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Internal server error"}, status_code=500)
    return HTMLResponse(
        content="<h1>500 Internal Server Error</h1><p>Something went wrong. Please try again.</p>",
        status_code=500,
    )


# ---------------------------------------------------------------------------
# Auth, Role & CSRF Helpers
# ---------------------------------------------------------------------------
def get_current_user(request: Request) -> Optional[dict]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return decode_session(token)


def require_user(request: Request) -> dict:
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def require_role(user: dict, allowed_roles: tuple[str, ...]) -> None:
    if user.get("role") not in allowed_roles:
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: role '{user.get('role')}' cannot perform this action",
        )


def check_csrf_or_403(user: dict, csrf_token: str) -> None:
    if not verify_csrf(user, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


def cookie_secure_flag() -> bool:
    return os.environ.get("COOKIE_SECURE", "false").lower() == "true"


# ---------------------------------------------------------------------------
# Derived Status & Traceability Query Helpers
# ---------------------------------------------------------------------------
def get_latest_test_case_status(db, test_case_id: int) -> str:
    row = db.fetchone(
        """
        SELECT derived_status FROM test_runs
        WHERE test_case_id = ?
        ORDER BY id DESC LIMIT 1
        """,
        (test_case_id,),
    )
    return row["derived_status"] if row else "not_run"


def get_requirement_traceability(db, requirement_id: int) -> dict:
    test_cases = db.fetchall(
        "SELECT id, title, preconditions FROM test_cases WHERE requirement_id = ? ORDER BY id ASC",
        (requirement_id,),
    )
    statuses = []
    for tc in test_cases:
        status = get_latest_test_case_status(db, tc["id"])
        tc["latest_status"] = status
        steps = db.fetchall(
            "SELECT id, step_order, action, expected_result FROM test_steps WHERE test_case_id = ? ORDER BY step_order ASC, id ASC",
            (tc["id"],),
        )
        tc["steps"] = steps
        tc["step_count"] = len(steps)
        statuses.append(status)

    derived_status = derive_requirement_status(statuses)
    return {
        "derived_status": derived_status,
        "test_cases": test_cases,
        "test_count": len(test_cases),
    }


def enrich_requirements(db, requirements: list[dict]) -> list[dict]:
    for req in requirements:
        trace = get_requirement_traceability(db, req["id"])
        req["derived_status"] = trace["derived_status"]
        req["test_count"] = trace["test_count"]
        req["test_cases"] = trace["test_cases"]
    return requirements


def recalculate_run_status(db, run_id: int) -> str:
    rows = db.fetchall(
        "SELECT result FROM test_step_results WHERE test_run_id = ?",
        (run_id,),
    )
    new_status = derive_test_status([r["result"] for r in rows])
    db.execute(
        "UPDATE test_runs SET derived_status = ? WHERE id = ?",
        (new_status, run_id),
    )
    return new_status


# ---------------------------------------------------------------------------
# Auth & About Routes
# ---------------------------------------------------------------------------
@app.get("/about", response_class=HTMLResponse)
def about_page(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse(
        request,
        "about.html",
        {"user": user, "members": TEAM_MEMBERS},
    )


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str = ""):
    if get_current_user(request):
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": error, "user": None})


@app.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    clean_user = username.strip()
    with get_db() as db:
        row = db.fetchone(
            "SELECT id, username, full_name, password_hash, role FROM users WHERE username = ?",
            (clean_user,),
        )
    if not row or not verify_password(password, row["password_hash"]):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Invalid username or password.", "user": None},
            status_code=401,
        )

    session_data = {
        "user_id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role": row["role"],
        "csrf": make_csrf_token(),
    }
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=encode_session(session_data),
        httponly=True,
        samesite="lax",
        secure=cookie_secure_flag(),
    )
    return resp


@app.post("/logout")
def logout_submit(request: Request, csrf_token: str = Form("")):
    user = require_user(request)
    check_csrf_or_403(user, csrf_token)
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE_NAME)
    return resp


# ---------------------------------------------------------------------------
# Dashboard & Projects (FR-01 to FR-03)
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request, show_archived: int = 0):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    with get_db() as db:
        if show_archived:
            projects = db.fetchall("SELECT * FROM projects ORDER BY archived ASC, id DESC")
        else:
            projects = db.fetchall("SELECT * FROM projects WHERE archived = 0 ORDER BY id DESC")

        for proj in projects:
            proj["epic_count"] = db.fetchone(
                "SELECT COUNT(*) AS c FROM epics WHERE project_id = ? AND archived = 0",
                (proj["id"],),
            )["c"]
            proj["sprint_count"] = db.fetchone(
                "SELECT COUNT(*) AS c FROM sprints WHERE project_id = ?",
                (proj["id"],),
            )["c"]
            reqs = db.fetchall(
                """
                SELECT r.id FROM requirements r
                JOIN epics e ON r.epic_id = e.id
                WHERE e.project_id = ?
                """,
                (proj["id"],),
            )
            statuses = [get_requirement_traceability(db, r["id"])["derived_status"] for r in reqs]
            proj["summary"] = summarize_sprint_statuses(statuses)

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"user": user, "projects": projects, "show_archived": show_archived},
    )


@app.post("/projects")
def create_project(
    request: Request,
    code: str = Form(...),
    name: str = Form(...),
    description: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    clean_code = code.strip().upper()[:20]
    clean_name = name.strip()[:120]
    if not clean_code or not clean_name:
        raise HTTPException(status_code=400, detail="Project code and name are required")

    with get_db() as db:
        existing = db.fetchone("SELECT id FROM projects WHERE code = ?", (clean_code,))
        if existing:
            raise HTTPException(status_code=409, detail="Project code already exists")
        proj_id = db.insert_and_get_id(
            "INSERT INTO projects (code, name, description, created_by) VALUES (?, ?, ?, ?)",
            (clean_code, clean_name, description.strip()[:500], user["user_id"]),
        )
    return RedirectResponse(url=f"/projects/{proj_id}", status_code=303)


@app.post("/projects/{project_id}/edit")
def edit_project(
    request: Request,
    project_id: int,
    name: str = Form(...),
    description: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        db.execute(
            "UPDATE projects SET name = ?, description = ? WHERE id = ?",
            (name.strip()[:120], description.strip()[:500], project_id),
        )
    return RedirectResponse(url=f"/projects/{project_id}", status_code=303)


@app.post("/projects/{project_id}/archive")
def toggle_archive_project(
    request: Request,
    project_id: int,
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        proj = db.fetchone("SELECT archived FROM projects WHERE id = ?", (project_id,))
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        new_val = 0 if proj["archived"] else 1
        db.execute("UPDATE projects SET archived = ? WHERE id = ?", (new_val, project_id))
    return RedirectResponse(url="/", status_code=303)


# ---------------------------------------------------------------------------
# Project Detail: Epics (FR-04), Requirements & Filters (FR-05 to FR-08), Sprints (FR-14)
# ---------------------------------------------------------------------------
@app.get("/projects/{project_id}", response_class=HTMLResponse)
def project_detail(
    request: Request,
    project_id: int,
    epic_id: str = "",
    priority: str = "",
    status: str = "",
    q: str = "",
):
    user = require_user(request)
    with get_db() as db:
        project = db.fetchone("SELECT * FROM projects WHERE id = ?", (project_id,))
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")

        epics = db.fetchall(
            "SELECT * FROM epics WHERE project_id = ? ORDER BY archived ASC, id DESC",
            (project_id,),
        )
        sprints = db.fetchall(
            "SELECT * FROM sprints WHERE project_id = ? ORDER BY id DESC",
            (project_id,),
        )

        sql = """
            SELECT r.*, e.title AS epic_title, e.priority AS epic_priority
            FROM requirements r
            JOIN epics e ON r.epic_id = e.id
            WHERE e.project_id = ?
        """
        params: list = [project_id]
        if epic_id.isdigit():
            sql += " AND r.epic_id = ?"
            params.append(int(epic_id))
        if priority in VALID_PRIORITIES:
            sql += " AND r.priority = ?"
            params.append(priority)
        if q.strip():
            sql += " AND (r.title LIKE ? OR r.code LIKE ? OR r.acceptance_criteria LIKE ?)"
            like = f"%{q.strip()}%"
            params.extend([like, like, like])
        sql += " ORDER BY r.id DESC"

        requirements = enrich_requirements(db, db.fetchall(sql, tuple(params)))
        if status in ("verified", "failed", "waiting_for_tests"):
            requirements = [r for r in requirements if r["derived_status"] == status]

        for sp in sprints:
            sp_reqs = db.fetchall(
                "SELECT requirement_id FROM sprint_requirements WHERE sprint_id = ?",
                (sp["id"],),
            )
            sp_statuses = [
                get_requirement_traceability(db, r["requirement_id"])["derived_status"]
                for r in sp_reqs
            ]
            sp["summary"] = summarize_sprint_statuses(sp_statuses)

    return templates.TemplateResponse(
        request,
        "project_detail.html",
        {
            "user": user,
            "project": project,
            "epics": epics,
            "requirements": requirements,
            "sprints": sprints,
            "filters": {"epic_id": epic_id, "priority": priority, "status": status, "q": q},
            "priorities": VALID_PRIORITIES,
        },
    )


@app.post("/projects/{project_id}/epics")
def create_epic(
    request: Request,
    project_id: int,
    title: str = Form(...),
    description: str = Form(""),
    priority: str = Form("medium"),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    clean_priority = priority if priority in VALID_PRIORITIES else "medium"
    with get_db() as db:
        db.execute(
            "INSERT INTO epics (project_id, title, description, priority) VALUES (?, ?, ?, ?)",
            (project_id, title.strip()[:140], description.strip()[:500], clean_priority),
        )
    return RedirectResponse(url=f"/projects/{project_id}", status_code=303)


@app.post("/epics/{epic_id}/edit")
def edit_epic(
    request: Request,
    epic_id: int,
    title: str = Form(...),
    priority: str = Form("medium"),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    clean_priority = priority if priority in VALID_PRIORITIES else "medium"
    with get_db() as db:
        epic = db.fetchone("SELECT project_id FROM epics WHERE id = ?", (epic_id,))
        if not epic:
            raise HTTPException(status_code=404, detail="Epic not found")
        db.execute(
            "UPDATE epics SET title = ?, priority = ? WHERE id = ?",
            (title.strip()[:140], clean_priority, epic_id),
        )
    return RedirectResponse(url=f"/projects/{epic['project_id']}", status_code=303)


@app.post("/epics/{epic_id}/archive")
def toggle_archive_epic(
    request: Request,
    epic_id: int,
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        epic = db.fetchone("SELECT project_id, archived FROM epics WHERE id = ?", (epic_id,))
        if not epic:
            raise HTTPException(status_code=404, detail="Epic not found")
        db.execute(
            "UPDATE epics SET archived = ? WHERE id = ?",
            (0 if epic["archived"] else 1, epic_id),
        )
    return RedirectResponse(url=f"/projects/{epic['project_id']}", status_code=303)


# ---------------------------------------------------------------------------
# Functional Requirements (FR-05 to FR-08)
# ---------------------------------------------------------------------------
@app.post("/projects/{project_id}/requirements")
def create_requirement(
    request: Request,
    project_id: int,
    epic_id: int = Form(...),
    code: str = Form(...),
    title: str = Form(...),
    description: str = Form(""),
    acceptance_criteria: str = Form(""),
    priority: str = Form("medium"),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm", "ba"))
    check_csrf_or_403(user, csrf_token)

    clean_priority = priority if priority in VALID_PRIORITIES else "medium"
    with get_db() as db:
        req_id = db.insert_and_get_id(
            """
            INSERT INTO requirements (epic_id, code, title, description, acceptance_criteria, priority)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                epic_id,
                code.strip().upper()[:24],
                title.strip()[:160],
                description.strip()[:1000],
                acceptance_criteria.strip()[:1000],
                clean_priority,
            ),
        )
    return RedirectResponse(url=f"/requirements/{req_id}", status_code=303)


@app.get("/requirements/{req_id}", response_class=HTMLResponse)
def requirement_detail(request: Request, req_id: int):
    user = require_user(request)
    with get_db() as db:
        req = db.fetchone(
            """
            SELECT r.*, e.title AS epic_title, e.project_id, p.name AS project_name, p.code AS project_code
            FROM requirements r
            JOIN epics e ON r.epic_id = e.id
            JOIN projects p ON e.project_id = p.id
            WHERE r.id = ?
            """,
            (req_id,),
        )
        if not req:
            raise HTTPException(status_code=404, detail="Requirement not found")

        trace = get_requirement_traceability(db, req_id)
        req["derived_status"] = trace["derived_status"]
        sprints = db.fetchall(
            """
            SELECT s.* FROM sprints s
            JOIN sprint_requirements sr ON sr.sprint_id = s.id
            WHERE sr.requirement_id = ?
            """,
            (req_id,),
        )
        all_project_reqs = db.fetchall(
            """
            SELECT r.id, r.code, r.title FROM requirements r
            JOIN epics e ON r.epic_id = e.id
            WHERE e.project_id = ?
            ORDER BY r.id ASC
            """,
            (req["project_id"],),
        )

    return templates.TemplateResponse(
        request,
        "requirement_detail.html",
        {
            "user": user,
            "req": req,
            "test_cases": trace["test_cases"],
            "sprints": sprints,
            "all_project_reqs": all_project_reqs,
            "priorities": VALID_PRIORITIES,
        },
    )


@app.post("/requirements/{req_id}/edit")
def edit_requirement(
    request: Request,
    req_id: int,
    title: str = Form(...),
    description: str = Form(""),
    acceptance_criteria: str = Form(""),
    priority: str = Form("medium"),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm", "ba"))
    check_csrf_or_403(user, csrf_token)

    clean_priority = priority if priority in VALID_PRIORITIES else "medium"
    with get_db() as db:
        db.execute(
            """
            UPDATE requirements
            SET title = ?, description = ?, acceptance_criteria = ?, priority = ?
            WHERE id = ?
            """,
            (
                title.strip()[:160],
                description.strip()[:1000],
                acceptance_criteria.strip()[:1000],
                clean_priority,
                req_id,
            ),
        )
    return RedirectResponse(url=f"/requirements/{req_id}", status_code=303)


@app.post("/requirements/{req_id}/delete")
def delete_requirement_form(
    request: Request,
    req_id: int,
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm", "ba"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        row = db.fetchone(
            """
            SELECT e.project_id FROM requirements r
            JOIN epics e ON r.epic_id = e.id
            WHERE r.id = ?
            """,
            (req_id,),
        )
        if not row:
            raise HTTPException(status_code=404, detail="Requirement not found")
        db.execute("DELETE FROM requirements WHERE id = ?", (req_id,))
    return RedirectResponse(url=f"/projects/{row['project_id']}", status_code=303)


# ---------------------------------------------------------------------------
# Test Cases, Ordered Steps & Copy (FR-09 to FR-13)
# ---------------------------------------------------------------------------
@app.post("/requirements/{req_id}/test-cases")
def create_test_case(
    request: Request,
    req_id: int,
    title: str = Form(...),
    preconditions: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        tc_id = db.insert_and_get_id(
            "INSERT INTO test_cases (requirement_id, title, preconditions) VALUES (?, ?, ?)",
            (req_id, title.strip()[:160], preconditions.strip()[:500]),
        )
    return RedirectResponse(url=f"/test-cases/{tc_id}", status_code=303)


@app.get("/test-cases/{tc_id}", response_class=HTMLResponse)
def test_case_detail(request: Request, tc_id: int):
    user = require_user(request)
    with get_db() as db:
        tc = db.fetchone(
            """
            SELECT tc.*, r.code AS req_code, r.title AS req_title, e.project_id
            FROM test_cases tc
            JOIN requirements r ON tc.requirement_id = r.id
            JOIN epics e ON r.epic_id = e.id
            WHERE tc.id = ?
            """,
            (tc_id,),
        )
        if not tc:
            raise HTTPException(status_code=404, detail="Test case not found")

        steps = db.fetchall(
            "SELECT * FROM test_steps WHERE test_case_id = ? ORDER BY step_order ASC, id ASC",
            (tc_id,),
        )
        runs = db.fetchall(
            """
            SELECT tr.*, u.username AS executor_name, s.name AS sprint_name
            FROM test_runs tr
            JOIN users u ON tr.executed_by = u.id
            LEFT JOIN sprints s ON tr.sprint_id = s.id
            WHERE tr.test_case_id = ?
            ORDER BY tr.id DESC
            """,
            (tc_id,),
        )
        sprints = db.fetchall(
            "SELECT id, name, state FROM sprints WHERE project_id = ? ORDER BY id DESC",
            (tc["project_id"],),
        )
        project_reqs = db.fetchall(
            """
            SELECT r.id, r.code, r.title FROM requirements r
            JOIN epics e ON r.epic_id = e.id
            WHERE e.project_id = ?
            ORDER BY r.id ASC
            """,
            (tc["project_id"],),
        )
        tc["latest_status"] = get_latest_test_case_status(db, tc_id)

    return templates.TemplateResponse(
        request,
        "testcase_detail.html",
        {
            "user": user,
            "tc": tc,
            "steps": steps,
            "runs": runs,
            "sprints": sprints,
            "project_reqs": project_reqs,
        },
    )


@app.post("/test-cases/{tc_id}/edit")
def edit_test_case(
    request: Request,
    tc_id: int,
    title: str = Form(...),
    preconditions: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        db.execute(
            "UPDATE test_cases SET title = ?, preconditions = ? WHERE id = ?",
            (title.strip()[:160], preconditions.strip()[:500], tc_id),
        )
    return RedirectResponse(url=f"/test-cases/{tc_id}", status_code=303)


@app.post("/test-cases/{tc_id}/steps")
def add_test_step(
    request: Request,
    tc_id: int,
    action: str = Form(...),
    expected_result: str = Form(...),
    step_order: Optional[int] = Form(None),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        if step_order is None or step_order < 1:
            row = db.fetchone(
                "SELECT COALESCE(MAX(step_order), 0) AS max_ord FROM test_steps WHERE test_case_id = ?",
                (tc_id,),
            )
            step_order = int(row["max_ord"]) + 1
        db.execute(
            "INSERT INTO test_steps (test_case_id, step_order, action, expected_result) VALUES (?, ?, ?, ?)",
            (tc_id, step_order, action.strip()[:500], expected_result.strip()[:500]),
        )
    return RedirectResponse(url=f"/test-cases/{tc_id}", status_code=303)


@app.post("/steps/{step_id}/delete")
def delete_test_step(
    request: Request,
    step_id: int,
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        row = db.fetchone("SELECT test_case_id FROM test_steps WHERE id = ?", (step_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Step not found")
        db.execute("DELETE FROM test_steps WHERE id = ?", (step_id,))
    return RedirectResponse(url=f"/test-cases/{row['test_case_id']}", status_code=303)


@app.post("/test-cases/{tc_id}/copy")
def copy_test_case(
    request: Request,
    tc_id: int,
    target_requirement_id: Optional[int] = Form(None),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        orig = db.fetchone("SELECT * FROM test_cases WHERE id = ?", (tc_id,))
        if not orig:
            raise HTTPException(status_code=404, detail="Test case not found")

        req_id = target_requirement_id or orig["requirement_id"]
        new_tc_id = db.insert_and_get_id(
            "INSERT INTO test_cases (requirement_id, title, preconditions) VALUES (?, ?, ?)",
            (req_id, f"{orig['title']} (Copy)"[:160], orig["preconditions"]),
        )
        steps = db.fetchall(
            "SELECT step_order, action, expected_result FROM test_steps WHERE test_case_id = ? ORDER BY step_order ASC",
            (tc_id,),
        )
        for st in steps:
            db.execute(
                "INSERT INTO test_steps (test_case_id, step_order, action, expected_result) VALUES (?, ?, ?, ?)",
                (new_tc_id, st["step_order"], st["action"], st["expected_result"]),
            )
    return RedirectResponse(url=f"/test-cases/{new_tc_id}", status_code=303)


# ---------------------------------------------------------------------------
# Sprints & Live Sprint Board (FR-14 to FR-17, FR-22)
# ---------------------------------------------------------------------------
@app.post("/projects/{project_id}/sprints")
def create_sprint(
    request: Request,
    project_id: int,
    name: str = Form(...),
    goal: str = Form(""),
    start_date: str = Form(""),
    end_date: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        sprint_id = db.insert_and_get_id(
            """
            INSERT INTO sprints (project_id, name, goal, state, start_date, end_date)
            VALUES (?, ?, ?, 'planned', ?, ?)
            """,
            (project_id, name.strip()[:120], goal.strip()[:400], start_date.strip()[:20], end_date.strip()[:20]),
        )
    return RedirectResponse(url=f"/sprints/{sprint_id}", status_code=303)


@app.get("/sprints/{sprint_id}", response_class=HTMLResponse)
def sprint_board(request: Request, sprint_id: int):
    user = require_user(request)
    with get_db() as db:
        sprint = db.fetchone(
            """
            SELECT s.*, p.name AS project_name, p.code AS project_code
            FROM sprints s
            JOIN projects p ON s.project_id = p.id
            WHERE s.id = ?
            """,
            (sprint_id,),
        )
        if not sprint:
            raise HTTPException(status_code=404, detail="Sprint not found")

        in_sprint = enrich_requirements(
            db,
            db.fetchall(
                """
                SELECT r.*, e.title AS epic_title
                FROM sprint_requirements sr
                JOIN requirements r ON sr.requirement_id = r.id
                JOIN epics e ON r.epic_id = e.id
                WHERE sr.sprint_id = ?
                ORDER BY r.id ASC
                """,
                (sprint_id,),
            ),
        )
        in_sprint_ids = {r["id"] for r in in_sprint}

        available_reqs = [
            r
            for r in db.fetchall(
                """
                SELECT r.id, r.code, r.title, e.title AS epic_title
                FROM requirements r
                JOIN epics e ON r.epic_id = e.id
                WHERE e.project_id = ?
                ORDER BY r.id ASC
                """,
                (sprint["project_id"],),
            )
            if r["id"] not in in_sprint_ids
        ]

        summary = summarize_sprint_statuses([r["derived_status"] for r in in_sprint])
        columns = {
            "waiting_for_tests": [r for r in in_sprint if r["derived_status"] == "waiting_for_tests"],
            "failed": [r for r in in_sprint if r["derived_status"] == "failed"],
            "verified": [r for r in in_sprint if r["derived_status"] == "verified"],
        }

        recent_runs = db.fetchall(
            """
            SELECT tr.*, tc.title AS tc_title, r.code AS req_code, u.username AS executor_name
            FROM test_runs tr
            JOIN test_cases tc ON tr.test_case_id = tc.id
            JOIN requirements r ON tc.requirement_id = r.id
            JOIN sprint_requirements sr ON sr.requirement_id = r.id AND sr.sprint_id = ?
            JOIN users u ON tr.executed_by = u.id
            ORDER BY tr.id DESC LIMIT 15
            """,
            (sprint_id,),
        )

    return templates.TemplateResponse(
        request,
        "sprint_board.html",
        {
            "user": user,
            "sprint": sprint,
            "summary": summary,
            "columns": columns,
            "available_reqs": available_reqs,
            "recent_runs": recent_runs,
            "states": VALID_SPRINT_STATES,
        },
    )


@app.post("/sprints/{sprint_id}/state")
def update_sprint_state(
    request: Request,
    sprint_id: int,
    state: str = Form(...),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    if state not in VALID_SPRINT_STATES:
        raise HTTPException(status_code=400, detail="Invalid sprint state")
    with get_db() as db:
        db.execute("UPDATE sprints SET state = ? WHERE id = ?", (state, sprint_id))
    return RedirectResponse(url=f"/sprints/{sprint_id}", status_code=303)


@app.post("/sprints/{sprint_id}/requirements/add")
def add_requirement_to_sprint(
    request: Request,
    sprint_id: int,
    requirement_id: int = Form(...),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        if db.postgres:
            db.execute(
                "INSERT INTO sprint_requirements (sprint_id, requirement_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (sprint_id, requirement_id),
            )
        else:
            db.execute(
                "INSERT OR IGNORE INTO sprint_requirements (sprint_id, requirement_id) VALUES (?, ?)",
                (sprint_id, requirement_id),
            )
    return RedirectResponse(url=f"/sprints/{sprint_id}", status_code=303)


@app.post("/sprints/{sprint_id}/requirements/{req_id}/remove")
def remove_requirement_from_sprint(
    request: Request,
    sprint_id: int,
    req_id: int,
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("pm",))
    check_csrf_or_403(user, csrf_token)

    with get_db() as db:
        db.execute(
            "DELETE FROM sprint_requirements WHERE sprint_id = ? AND requirement_id = ?",
            (sprint_id, req_id),
        )
    return RedirectResponse(url=f"/sprints/{sprint_id}", status_code=303)


# ---------------------------------------------------------------------------
# Test Execution, Step Results & History (FR-18 to FR-24)
# ---------------------------------------------------------------------------
@app.post("/test-cases/{tc_id}/runs")
def start_test_run(
    request: Request,
    tc_id: int,
    sprint_id: str = Form(""),
    notes: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    parsed_sprint_id = int(sprint_id) if sprint_id.isdigit() else None
    with get_db() as db:
        tc = db.fetchone("SELECT id FROM test_cases WHERE id = ?", (tc_id,))
        if not tc:
            raise HTTPException(status_code=404, detail="Test case not found")
        steps = db.fetchall(
            "SELECT id FROM test_steps WHERE test_case_id = ? ORDER BY step_order ASC, id ASC",
            (tc_id,),
        )
        run_id = db.insert_and_get_id(
            """
            INSERT INTO test_runs (test_case_id, sprint_id, executed_by, derived_status, notes)
            VALUES (?, ?, ?, 'not_run', ?)
            """,
            (tc_id, parsed_sprint_id, user["user_id"], notes.strip()[:500]),
        )
        for st in steps:
            db.execute(
                "INSERT INTO test_step_results (test_run_id, test_step_id, result) VALUES (?, ?, 'not_run')",
                (run_id, st["id"]),
            )
    return RedirectResponse(url=f"/runs/{run_id}", status_code=303)


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def run_detail(request: Request, run_id: int):
    user = require_user(request)
    with get_db() as db:
        run = db.fetchone(
            """
            SELECT tr.*, tc.title AS tc_title, tc.requirement_id,
                   r.code AS req_code, r.title AS req_title,
                   u.username AS executor_name, s.name AS sprint_name
            FROM test_runs tr
            JOIN test_cases tc ON tr.test_case_id = tc.id
            JOIN requirements r ON tc.requirement_id = r.id
            JOIN users u ON tr.executed_by = u.id
            LEFT JOIN sprints s ON tr.sprint_id = s.id
            WHERE tr.id = ?
            """,
            (run_id,),
        )
        if not run:
            raise HTTPException(status_code=404, detail="Test run not found")

        step_results = db.fetchall(
            """
            SELECT tsr.*, ts.step_order, ts.action, ts.expected_result
            FROM test_step_results tsr
            JOIN test_steps ts ON tsr.test_step_id = ts.id
            WHERE tsr.test_run_id = ?
            ORDER BY ts.step_order ASC, ts.id ASC
            """,
            (run_id,),
        )
        req_status = get_requirement_traceability(db, run["requirement_id"])["derived_status"]

    return templates.TemplateResponse(
        request,
        "run_detail.html",
        {
            "user": user,
            "run": run,
            "step_results": step_results,
            "req_status": req_status,
            "valid_results": VALID_STEP_RESULTS,
        },
    )


@app.post("/runs/{run_id}/steps/{step_result_id}")
def update_step_result(
    request: Request,
    run_id: int,
    step_result_id: int,
    result: str = Form(...),
    evidence_note: str = Form(""),
    csrf_token: str = Form(""),
):
    user = require_user(request)
    require_role(user, ("qa", "pm"))
    check_csrf_or_403(user, csrf_token)

    if result not in VALID_STEP_RESULTS:
        raise HTTPException(status_code=400, detail="Invalid step result")

    with get_db() as db:
        db.execute(
            """
            UPDATE test_step_results
            SET result = ?, evidence_note = ?
            WHERE id = ? AND test_run_id = ?
            """,
            (result, evidence_note.strip()[:400], step_result_id, run_id),
        )
        recalculate_run_status(db, run_id)
    return RedirectResponse(url=f"/runs/{run_id}", status_code=303)


# ---------------------------------------------------------------------------
# JSON REST API Endpoints (for automation, integration tests & RBAC 403 checks)
# ---------------------------------------------------------------------------
@app.delete("/api/requirements/{req_id}")
def api_delete_requirement(request: Request, req_id: int):
    user = require_user(request)
    require_role(user, ("pm", "ba"))  # QA gets 403 Forbidden
    with get_db() as db:
        existing = db.fetchone("SELECT id FROM requirements WHERE id = ?", (req_id,))
        if not existing:
            raise HTTPException(status_code=404, detail="Requirement not found")
        db.execute("DELETE FROM requirements WHERE id = ?", (req_id,))
    return JSONResponse({"deleted": req_id}, status_code=200)


@app.get("/api/sprints/{sprint_id}/board")
def api_sprint_board(request: Request, sprint_id: int):
    require_user(request)
    with get_db() as db:
        sprint = db.fetchone("SELECT * FROM sprints WHERE id = ?", (sprint_id,))
        if not sprint:
            raise HTTPException(status_code=404, detail="Sprint not found")
        reqs = enrich_requirements(
            db,
            db.fetchall(
                """
                SELECT r.id, r.code, r.title, r.priority
                FROM sprint_requirements sr
                JOIN requirements r ON sr.requirement_id = r.id
                WHERE sr.sprint_id = ?
                ORDER BY r.id ASC
                """,
                (sprint_id,),
            ),
        )
        summary = summarize_sprint_statuses([r["derived_status"] for r in reqs])
    return JSONResponse(
        {
            "sprint": {"id": sprint["id"], "name": sprint["name"], "state": sprint["state"]},
            "summary": summary,
            "requirements": [
                {
                    "id": r["id"],
                    "code": r["code"],
                    "title": r["title"],
                    "derived_status": r["derived_status"],
                    "test_count": r["test_count"],
                }
                for r in reqs
            ],
        }
    )


if __name__ == "__main__":
    import uvicorn

    init_db()
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("app:app", host="127.0.0.1", port=port, reload=False)
