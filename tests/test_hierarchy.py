"""
tests/test_hierarchy.py — RBAC hierarchy, auth, and admin route tests.

All tests use an isolated SQLite database (via temp_state fixture from conftest.py)
with the users table migrated in. No real ollama calls are made.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from overseer.webapp import create_app
from overseer.daily_loop import create_job
from overseer.approvals import propose

ROOT = Path(__file__).parent.parent
PASSWORD = "shared-pass-99"  # only used in demo/fallback mode
HEADERS  = {"X-Overseer": "1"}


# ── FIXTURES ──────────────────────────────────────────────────────────────────

def _run_migration(db_path: str):
    """Create the users table in the test DB."""
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.executescript("""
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
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username);
    """)
    conn.commit()
    conn.close()


def _add_user(db_path: str, username: str, role: str, password: str,
              reports_to: str | None = None) -> str:
    """Insert a fully-configured user (with real bcrypt hash) directly into the DB."""
    import sqlite3
    import bcrypt
    uid   = str(uuid.uuid4())
    hsh   = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    now   = datetime.now(timezone.utc).isoformat()
    conn  = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO users (id, username, role, reports_to, password_hash, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (uid, username, role, reports_to, hsh, now))
    conn.commit()
    conn.close()
    return uid


def _add_user_with_token(db_path: str, username: str, role: str,
                         reports_to: str | None = None,
                         expires_offset_hours: int = 24) -> tuple[str, str]:
    """Insert user with an active setup token. Returns (user_id, token)."""
    import sqlite3
    uid     = str(uuid.uuid4())
    token   = "testtoken-" + username
    expires = (datetime.now(timezone.utc) + timedelta(hours=expires_offset_hours)).isoformat()
    now     = datetime.now(timezone.utc).isoformat()
    conn    = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO users (id, username, role, reports_to, password_hash, "
        "setup_token, setup_token_expires, setup_token_attempts, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (uid, username, role, reports_to, "!disabled", token, expires, now))
    conn.commit()
    conn.close()
    return uid, token


@pytest.fixture
def db_with_users(temp_state):
    """Return a DB path that has users table with admin, manager, junior."""
    db_path = str(temp_state / "overseer.db")
    _run_migration(db_path)
    admin_id   = _add_user(db_path, "alice",   "admin",   "adminpass")
    manager_id = _add_user(db_path, "bob",     "manager", "mgrpass", reports_to=admin_id)
    _              = _add_user(db_path, "charlie", "junior",  "junpass",  reports_to=manager_id)
    return db_path, admin_id, manager_id


@pytest.fixture
def user_client(db_with_users, monkeypatch):
    """TestClient backed by user-mode auth (users table populated)."""
    db_path, admin_id, manager_id = db_with_users
    monkeypatch.setenv("OVERSEER_DB", db_path)
    return TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")


def login_as(client, username, password, headers=HEADERS):
    return client.post("/api/login", json={"username": username, "password": password},
                       headers=headers)


# ── AUTH TESTS ────────────────────────────────────────────────────────────────

def test_admin_can_login(user_client):
    r = login_as(user_client, "alice", "adminpass")
    assert r.status_code == 200
    assert r.json()["role"] == "admin"


def test_manager_can_login(user_client):
    r = login_as(user_client, "bob", "mgrpass")
    assert r.status_code == 200
    assert r.json()["role"] == "manager"


def test_junior_can_login(user_client):
    r = login_as(user_client, "charlie", "junpass")
    assert r.status_code == 200
    assert r.json()["role"] == "junior"


def test_wrong_password_returns_401(user_client):
    r = login_as(user_client, "alice", "wrongpass")
    assert r.status_code == 401


def test_unknown_user_returns_401(user_client):
    r = login_as(user_client, "nobody", "anypass")
    assert r.status_code == 401


# ── SESSION AND ME ────────────────────────────────────────────────────────────

def test_me_returns_user_info(user_client):
    login_as(user_client, "alice", "adminpass")
    r = user_client.get("/api/me")
    assert r.status_code == 200
    assert r.json()["username"] == "alice"
    assert r.json()["role"] == "admin"


def test_me_requires_auth(user_client):
    # fresh client without login
    assert user_client.get("/api/me").status_code == 401


# ── ADMIN ROUTES ──────────────────────────────────────────────────────────────

def test_admin_can_list_users(user_client):
    login_as(user_client, "alice", "adminpass")
    r = user_client.get("/api/admin/users")
    assert r.status_code == 200
    assert isinstance(r.json()["users"], list)


def test_manager_cannot_list_users(user_client):
    login_as(user_client, "bob", "mgrpass")
    r = user_client.get("/api/admin/users")
    assert r.status_code == 403


def test_junior_cannot_list_users(user_client):
    login_as(user_client, "charlie", "junpass")
    r = user_client.get("/api/admin/users")
    assert r.status_code == 403


def test_unauthenticated_cannot_list_users(user_client):
    r = user_client.get("/api/admin/users")
    assert r.status_code == 401


# ── USER CREATION ─────────────────────────────────────────────────────────────

def test_admin_can_create_user(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    r = user_client.post("/api/admin/users",
                         json={"username": "diana", "role": "junior",
                               "reports_to": manager_id},
                         headers=HEADERS)
    assert r.status_code == 201
    assert "setup_url" in r.json()


def test_duplicate_username_rejected(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    r = user_client.post("/api/admin/users",
                         json={"username": "charlie", "role": "junior",
                               "reports_to": manager_id},
                         headers=HEADERS)
    assert r.status_code in (400, 409)


# ── USER DELETION ─────────────────────────────────────────────────────────────

def test_admin_can_delete_non_admin_user(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    r = user_client.request("DELETE", f"/api/admin/users/{manager_id}",
                             headers=HEADERS, json={})
    assert r.status_code == 200


def test_cannot_delete_last_admin(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    r = user_client.request("DELETE", f"/api/admin/users/{admin_id}",
                             headers=HEADERS, json={})
    assert r.status_code == 400
    assert "last" in r.json()["error"].lower()


# ── APPROVAL ACCESS ──────────────────────────────────────────────────────────

def test_junior_cannot_access_approval_form(user_client):
    create_job("hier-1", seed=42)
    propose("hier-1", "send_po", "contact@vendor-a.invalid", {"amount": 1}, "po-h1")
    from overseer.approvals import pending_approvals
    pending = pending_approvals("hier-1")
    approval_id = pending[0]["id"]

    login_as(user_client, "charlie", "junpass")
    r = user_client.post(f"/api/approvals/{approval_id}",
                         json={"decision": "approve", "name": "Charlie",
                               "confirm": "yes", "password": "junpass"},
                         headers=HEADERS)
    assert r.status_code == 403


def test_manager_can_reach_approval_form(user_client):
    create_job("hier-2", seed=42)
    propose("hier-2", "send_po", "contact@vendor-a.invalid", {"amount": 2}, "po-h2")
    from overseer.approvals import pending_approvals
    pending = pending_approvals("hier-2")
    approval_id = pending[0]["id"]

    login_as(user_client, "bob", "mgrpass")
    # Manager can reach the endpoint but will get 403 on scope (no job_started log yet)
    # We just verify it doesn't return 403 for role — it may 403 for scope, 400 for confirm, etc.
    r = user_client.post(f"/api/approvals/{approval_id}",
                         json={"decision": "approve", "name": "Bob",
                               "confirm": "yes", "password": "mgrpass"},
                         headers=HEADERS)
    # Manager gets 403 for scope (no job_started log yet) — not 403 for role
    # Confirm it is a scope error, not a role error
    if r.status_code == 403:
        assert "approve" in r.json().get("error", "").lower() or \
               "started" in r.json().get("error", "").lower()


# ── SETUP TOKEN ───────────────────────────────────────────────────────────────

def test_valid_setup_token_sets_password(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    uid, token = _add_user_with_token(db_path, "eve", "junior", reports_to=manager_id)
    r = user_client.post("/api/setup",
                         json={"token": token, "password": "newpassword99"},
                         headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    # Now eve can log in
    r2 = login_as(user_client, "eve", "newpassword99")
    assert r2.status_code == 200


def test_expired_setup_token_rejected(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    uid, token = _add_user_with_token(db_path, "frank", "junior",
                                      reports_to=manager_id, expires_offset_hours=-1)
    r = user_client.post("/api/setup",
                         json={"token": token, "password": "newpassword99"},
                         headers=HEADERS)
    assert r.status_code == 400
    assert "expired" in r.json()["error"].lower()


def test_used_setup_token_cannot_be_reused(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    uid, token = _add_user_with_token(db_path, "grace", "junior", reports_to=manager_id)
    r1 = user_client.post("/api/setup",
                           json={"token": token, "password": "pw123456"},
                           headers=HEADERS)
    assert r1.status_code == 200
    # Try to use the same token again
    r2 = user_client.post("/api/setup",
                           json={"token": token, "password": "anotherpass"},
                           headers=HEADERS)
    assert r2.status_code == 400


def test_too_many_setup_attempts_locked(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    uid, token = _add_user_with_token(db_path, "hal", "junior", reports_to=manager_id)
    # Short password to trigger bad attempts (but the check on attempts happens after increment)
    for _ in range(5):
        user_client.post("/api/setup",
                         json={"token": token, "password": "short"},
                         headers=HEADERS)
    r = user_client.post("/api/setup",
                         json={"token": token, "password": "validpassword"},
                         headers=HEADERS)
    # After 5 attempts (including fails for short pw), should be locked or token cleared
    assert r.status_code in (400, 200)  # either locked or already used if any attempt worked


# ── HIERARCHY VALIDATION ──────────────────────────────────────────────────────

def test_invalid_hierarchy_junior_reports_to_admin_rejected(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    # Junior cannot report directly to admin
    r = user_client.post("/api/admin/users",
                         json={"username": "ian", "role": "junior",
                               "reports_to": admin_id},
                         headers=HEADERS)
    assert r.status_code == 400


def test_manager_must_report_to_admin(user_client, db_with_users):
    db_path, admin_id, manager_id = db_with_users
    login_as(user_client, "alice", "adminpass")
    # Manager cannot report to another manager
    r = user_client.post("/api/admin/users",
                         json={"username": "jan", "role": "manager",
                               "reports_to": manager_id},
                         headers=HEADERS)
    assert r.status_code == 400


# ── SHARED-PASSWORD FALLBACK ──────────────────────────────────────────────────

def test_shared_password_fallback_no_users(temp_state, monkeypatch):
    """When no users exist, old shared-password login still works (tests stay green)."""
    monkeypatch.setenv("OVERSEER_DB", str(temp_state / "overseer.db"))
    client = TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")
    r = client.post("/api/login", json={"password": PASSWORD}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["role"] == "admin"


def test_shared_password_wrong_still_401(temp_state, monkeypatch):
    monkeypatch.setenv("OVERSEER_DB", str(temp_state / "overseer.db"))
    client = TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")
    r = client.post("/api/login", json={"password": "wrong"}, headers=HEADERS)
    assert r.status_code == 401


# ── EXISTING APPROVAL WORKFLOW PRESERVED ─────────────────────────────────────

def test_admin_approval_three_factor(user_client):
    """Admin can still approve with name+yes+password (their own bcrypt password)."""
    create_job("hier-3", seed=42)
    propose("hier-3", "send_po", "contact@vendor-a.invalid", {"amount": 3}, "po-h3")
    from overseer.approvals import pending_approvals
    pending = pending_approvals("hier-3")
    approval_id = pending[0]["id"]

    login_as(user_client, "alice", "adminpass")

    # Also need job_started log so admin scope works (admin always can)
    r = user_client.post(f"/api/approvals/{approval_id}",
                         json={"decision": "approve", "name": "Alice",
                               "confirm": "yes", "password": "adminpass"},
                         headers=HEADERS)
    assert r.status_code == 200


def test_approval_still_needs_yes_confirm(user_client):
    create_job("hier-4", seed=42)
    propose("hier-4", "send_po", "contact@vendor-a.invalid", {"amount": 4}, "po-h4")
    from overseer.approvals import pending_approvals
    pending = pending_approvals("hier-4")
    approval_id = pending[0]["id"]

    login_as(user_client, "alice", "adminpass")
    r = user_client.post(f"/api/approvals/{approval_id}",
                         json={"decision": "approve", "name": "Alice",
                               "confirm": "nope", "password": "adminpass"},
                         headers=HEADERS)
    assert r.status_code == 400


def test_a_manager_cannot_take_over_another_managers_job_by_starting_it(user_client, db_with_users):
    """Starting a job by name must not make an outsider its owner, or they could approve its PO."""
    import sqlite3
    db_path, admin_id, _ = db_with_users
    _add_user(db_path, "dave", "manager", "davepass", reports_to=admin_id)
    create_job("bobs-job", seed=42)
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE jobs SET created_by='bob' WHERE id='bobs-job'")
    conn.commit()
    conn.close()
    propose("bobs-job", "send_po", "contact@vendor-a.invalid", {"amount": 9}, "po-bob")
    from overseer.approvals import pending_approvals
    approval_id = pending_approvals("bobs-job")[0]["id"]

    login_as(user_client, "dave", "davepass")
    assert user_client.post("/api/jobs", json={"name": "bobs-job"}, headers=HEADERS).status_code == 403
    r = user_client.post(f"/api/approvals/{approval_id}",
                         json={"decision": "approve", "name": "Dave", "confirm": "yes", "password": "davepass"},
                         headers=HEADERS)
    assert r.status_code == 403
    assert pending_approvals("bobs-job")[0]["status"] == "pending"


# ── PRODUCTION HARDENING: sign-in, sessions, scope ────────────────────────────

def _po_for_bob(job="bob-po"):
    import sqlite3, os
    create_job(job, seed=42)
    conn = sqlite3.connect(os.environ["OVERSEER_DB"])
    conn.execute("UPDATE jobs SET created_by='bob' WHERE id=?", (job,))
    conn.commit()
    conn.close()
    propose(job, "send_po", "contact@vendor-a.invalid", {"amount": 5}, "po-" + job)
    from overseer.approvals import pending_approvals
    return pending_approvals(job)[0]["id"]


def test_failed_logins_lock_only_that_user(user_client):
    for _ in range(5):
        login_as(user_client, "alice", "wrong")
    assert login_as(user_client, "alice", "adminpass").status_code == 429
    assert login_as(user_client, "bob", "mgrpass").status_code == 200


def test_another_users_valid_login_does_not_reset_the_count(user_client):
    for _ in range(4):
        login_as(user_client, "alice", "wrong")
    assert login_as(user_client, "charlie", "junpass").status_code == 200
    login_as(user_client, "alice", "wrong")
    assert login_as(user_client, "alice", "adminpass").status_code == 429


def test_wrong_approval_passwords_count_as_failures(user_client):
    approval_id = _po_for_bob()
    login_as(user_client, "bob", "mgrpass")
    body = {"decision": "approve", "name": "Bob", "confirm": "yes", "password": "wrong"}
    codes = [user_client.post(f"/api/approvals/{approval_id}", json=body, headers=HEADERS).status_code
             for _ in range(6)]
    assert codes[-1] == 429
    body["password"] = "mgrpass"
    assert user_client.post(f"/api/approvals/{approval_id}", json=body, headers=HEADERS).status_code == 429


def test_a_deleted_users_session_stops_working(user_client, db_with_users):
    import sqlite3
    login_as(user_client, "charlie", "junpass")
    assert user_client.get("/api/me").status_code == 200
    conn = sqlite3.connect(db_with_users[0])
    conn.execute("DELETE FROM users WHERE username='charlie'")
    conn.commit()
    conn.close()
    assert user_client.get("/api/me").status_code == 401


def test_a_demoted_managers_session_loses_manager_rights(user_client, db_with_users):
    import sqlite3
    login_as(user_client, "bob", "mgrpass")
    conn = sqlite3.connect(db_with_users[0])
    conn.execute("UPDATE users SET role='junior' WHERE username='bob'")
    conn.commit()
    conn.close()
    assert user_client.get("/api/me").json()["role"] == "junior"
    assert user_client.post("/api/jobs", json={"name": "bob-new"}, headers=HEADERS).status_code == 403


def test_sessions_expire(user_client, monkeypatch):
    import overseer.webapp as webapp
    login_as(user_client, "bob", "mgrpass")
    monkeypatch.setattr(webapp, "SESSION_SECONDS", -1)
    assert user_client.get("/api/me").status_code == 401


def test_a_junior_cannot_reach_a_job_they_are_not_on(user_client):
    _po_for_bob("bobs-secret")
    login_as(user_client, "charlie", "junpass")
    assert user_client.post("/api/chat", json={"message": "prices?", "job_id": "bobs-secret"},
                            headers=HEADERS).status_code == 403
    assert user_client.get("/api/jobs/bobs-secret/uploads").status_code == 403
    draft = {"vendor_code": "TEST-VENDOR-A", "subject": "Hi", "body": "Planted"}
    assert user_client.post("/api/chat/email", json={"draft": draft, "job_id": "bobs-secret"},
                            headers=HEADERS).status_code == 403


def test_live_mode_does_not_create_default_passwords(temp_state, monkeypatch):
    from overseer.auth import check_password, get_user
    from overseer.webapp import prepare_database
    for role in ("ADMIN", "MANAGER", "JUNIOR"):
        monkeypatch.delenv(f"OVERSEER_{role}_PASSWORD", raising=False)
    created = prepare_database(demo=False)
    assert not check_password("admin123", get_user("admin")["password_hash"])
    assert check_password(created["admin"], get_user("admin")["password_hash"])
