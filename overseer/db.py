"""
overseer/db.py — SQLite state machine
Rule 6: All state lives in overseer.db. A kill at any line is safe.
"""
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "overseer.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(os.getenv("OVERSEER_DB", str(DB_PATH)))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # safe concurrent reads
    return conn


def init_db():
    """Create all tables if they don't exist."""
    conn = get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            name TEXT,
            status TEXT,
            seed INTEGER,
            created_at TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS plan_steps (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            step_number INTEGER,
            description TEXT,
            status TEXT,
            result TEXT
        );

        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            day INTEGER,
            event_type TEXT,
            vendor TEXT,
            payload TEXT,
            processed INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS facts (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            vendor TEXT,
            doc_name TEXT,
            field TEXT,
            value TEXT,
            source_text TEXT,
            superseded_by TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS decisions (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            day INTEGER,
            description TEXT,
            status TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS decision_facts (
            decision_id TEXT,
            fact_id TEXT,
            PRIMARY KEY (decision_id, fact_id)
        );

        CREATE TABLE IF NOT EXISTS clocks (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            name TEXT,
            vendor TEXT,
            due_date TEXT,
            trigger_event TEXT,
            source_doc TEXT,
            status TEXT
        );

        CREATE TABLE IF NOT EXISTS outbox (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            idempotency_key TEXT UNIQUE,
            action_type TEXT,
            recipient TEXT,
            payload TEXT,
            status TEXT,
            created_at TEXT,
            sent_at TEXT
        );

        CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            action_type TEXT,
            description TEXT,
            payload TEXT,
            status TEXT,
            requested_at TEXT,
            resolved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS action_log (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            day INTEGER,
            action TEXT,
            detail TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            status TEXT DEFAULT 'active',
            created_by TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS project_members (
            project_id TEXT,
            user_id TEXT,
            added_by TEXT,
            added_at TEXT,
            PRIMARY KEY (project_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin','manager','junior')),
            reports_to TEXT REFERENCES users(id),
            password_hash TEXT NOT NULL,
            setup_token TEXT,
            setup_token_expires TEXT,
            setup_token_attempts INTEGER DEFAULT 0,
            created_at TEXT,
            created_by TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
            ON users(username);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_setup_token
            ON users(setup_token) WHERE setup_token IS NOT NULL;

        -- Documents uploaded to a project; each job reads a copy of them
        CREATE TABLE IF NOT EXISTS project_documents (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            vendor TEXT NOT NULL,
            doc_name TEXT NOT NULL,
            text TEXT NOT NULL,
            uploaded_by TEXT,
            uploaded_at TEXT,
            UNIQUE (project_id, doc_name)
        );

        -- A custom job's plan, made before the job starts
        CREATE TABLE IF NOT EXISTS job_briefs (
            id TEXT PRIMARY KEY,
            project_id TEXT,
            instruction TEXT,
            brief TEXT,        -- JSON: summary, steps, questions
            created_by TEXT,
            created_at TEXT
        );

        -- A custom job's answer, with verified quotes (Rule 7)
        CREATE TABLE IF NOT EXISTS job_reports (
            job_id TEXT PRIMARY KEY,
            report TEXT,       -- JSON in the Rule 11 tool format
            created_at TEXT
        );

        -- Juniors who may view a job
        CREATE TABLE IF NOT EXISTS job_assignees (
            job_id TEXT,
            user_id TEXT,
            assigned_by TEXT,
            assigned_at TEXT,
            PRIMARY KEY (job_id, user_id)
        );
    """)
    for table in ("action_log", "facts", "events", "plan_steps", "outbox", "approvals", "clocks", "decisions"):
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_job ON {table}(job_id)")
    # Add columns that older databases do not have
    for table, column in [("jobs", "project_id"), ("jobs", "job_type"),
                          ("jobs", "created_by"), ("jobs", "instruction"),
                          ("jobs", "brief"), ("projects", "manager")]:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("overseer.db initialised")
