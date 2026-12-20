"""Database layer supporting PostgreSQL (VibeHub) and SQLite (local/tests).

When DATABASE_URL starts with postgres:// or postgresql://, the app uses
PostgreSQL so the container remains completely stateless. Otherwise it uses
SQLite at DB_PATH for local development and unit tests.
"""

from contextlib import contextmanager
import os
import sqlite3
from typing import Any, Optional

from auth import hash_password


def get_database_url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


def is_postgres() -> bool:
    url = get_database_url()
    return url.startswith("postgres://") or url.startswith("postgresql://")


def get_sqlite_path() -> str:
    return os.environ.get("DB_PATH", "/tmp/trackflow.db").strip() or "/tmp/trackflow.db"


class DBWrapper:
    """Thin adapter normalizing placeholder syntax and dict-like row access."""

    def __init__(self, conn: Any, postgres: bool):
        self.conn = conn
        self.postgres = postgres

    def _adapt_sql(self, sql: str) -> str:
        if self.postgres:
            return sql.replace("?", "%s")
        return sql

    def execute(self, sql: str, params: tuple = ()) -> Any:
        adapted = self._adapt_sql(sql)
        cur = self.conn.cursor()
        cur.execute(adapted, params)
        return cur

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[dict]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        if self.postgres:
            cols = [desc[0] for desc in cur.description]
            return dict(zip(cols, row))
        return dict(row)

    def fetchall(self, sql: str, params: tuple = ()) -> list[dict]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        if self.postgres:
            cols = [desc[0] for desc in cur.description]
            return [dict(zip(cols, r)) for r in rows]
        return [dict(r) for r in rows]

    def insert_and_get_id(self, sql: str, params: tuple = ()) -> int:
        if self.postgres:
            row = self.fetchone(sql + " RETURNING id", params)
            return int(row["id"])
        cur = self.execute(sql, params)
        return int(cur.lastrowid)

    def commit(self) -> None:
        self.conn.commit()


@contextmanager
def get_db():
    """Yield a DBWrapper and ensure commit/rollback and clean close."""
    if is_postgres():
        import psycopg

        conn = psycopg.connect(get_database_url())
        db = DBWrapper(conn, postgres=True)
    else:
        db_path = get_sqlite_path()
        if db_path != ":memory:":
            parent = os.path.dirname(db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        db = DBWrapper(conn, postgres=False)

    try:
        yield db
        db.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _pk_col(postgres: bool) -> str:
    return "SERIAL PRIMARY KEY" if postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"


def init_db() -> None:
    """Create schema tables idempotently and seed default role accounts."""
    with get_db() as db:
        pk = _pk_col(db.postgres)
        ts = "TIMESTAMP DEFAULT CURRENT_TIMESTAMP" if db.postgres else "TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP"

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS users (
                id {pk},
                username TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS projects (
                id {pk},
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                archived INTEGER NOT NULL DEFAULT 0,
                created_by INTEGER NOT NULL REFERENCES users(id),
                created_at {ts}
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS epics (
                id {pk},
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                priority TEXT NOT NULL DEFAULT 'medium',
                archived INTEGER NOT NULL DEFAULT 0,
                created_at {ts}
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS requirements (
                id {pk},
                epic_id INTEGER NOT NULL REFERENCES epics(id) ON DELETE CASCADE,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                acceptance_criteria TEXT NOT NULL DEFAULT '',
                priority TEXT NOT NULL DEFAULT 'medium',
                created_at {ts}
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS test_cases (
                id {pk},
                requirement_id INTEGER NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                preconditions TEXT NOT NULL DEFAULT '',
                created_at {ts}
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS test_steps (
                id {pk},
                test_case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
                step_order INTEGER NOT NULL,
                action TEXT NOT NULL,
                expected_result TEXT NOT NULL
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS sprints (
                id {pk},
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                goal TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'planned',
                start_date TEXT NOT NULL DEFAULT '',
                end_date TEXT NOT NULL DEFAULT '',
                created_at {ts}
            )
            """
        )

        db.execute(
            """
            CREATE TABLE IF NOT EXISTS sprint_requirements (
                sprint_id INTEGER NOT NULL REFERENCES sprints(id) ON DELETE CASCADE,
                requirement_id INTEGER NOT NULL REFERENCES requirements(id) ON DELETE CASCADE,
                PRIMARY KEY (sprint_id, requirement_id)
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS test_runs (
                id {pk},
                test_case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
                sprint_id INTEGER REFERENCES sprints(id) ON DELETE SET NULL,
                executed_by INTEGER NOT NULL REFERENCES users(id),
                derived_status TEXT NOT NULL DEFAULT 'not_run',
                notes TEXT NOT NULL DEFAULT '',
                executed_at {ts}
            )
            """
        )

        db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS test_step_results (
                id {pk},
                test_run_id INTEGER NOT NULL REFERENCES test_runs(id) ON DELETE CASCADE,
                test_step_id INTEGER NOT NULL REFERENCES test_steps(id) ON DELETE CASCADE,
                result TEXT NOT NULL DEFAULT 'not_run',
                evidence_note TEXT NOT NULL DEFAULT ''
            )
            """
        )

        # Seed default accounts for the three required roles (PM, BA, QA).
        # Passwords come from environment variables in production.
        if os.environ.get("SEED_DEMO_USERS", "true").lower() == "true":
            default_demo_key = os.environ.get("DEMO_DEFAULT_KEY", "ceng413-demo")
            seed_accounts = [
                ("pm", "Project Manager", os.environ.get("PM_ACCESS_KEY", default_demo_key), "pm"),
                ("ba", "Business Analyst", os.environ.get("BA_ACCESS_KEY", default_demo_key), "ba"),
                ("qa", "QA Analyst", os.environ.get("QA_ACCESS_KEY", default_demo_key), "qa"),
            ]
            for username, full_name, raw_key, role in seed_accounts:
                existing = db.fetchone("SELECT id FROM users WHERE username = ?", (username,))
                if not existing:
                    pw_hash = hash_password(raw_key)
                    if db.postgres:
                        db.execute(
                            """
                            INSERT INTO users (username, full_name, password_hash, role)
                            VALUES (?, ?, ?, ?) ON CONFLICT (username) DO NOTHING
                            """,
                            (username, full_name, pw_hash, role),
                        )
                    else:
                        db.execute(
                            """
                            INSERT OR IGNORE INTO users (username, full_name, password_hash, role)
                            VALUES (?, ?, ?, ?)
                            """,
                            (username, full_name, pw_hash, role),
                        )


def check_db_ready() -> bool:
    """Verify the database responds to a lightweight probe query."""
    try:
        with get_db() as db:
            db.fetchone("SELECT 1 AS ok")
        return True
    except Exception:
        return False
