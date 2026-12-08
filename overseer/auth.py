"""
overseer/auth.py — user authentication and hierarchy helpers.

Rule 6: All state lives in SQLite (overseer.db).
Rule 3: Approval gate is not affected here; this module only manages users.
"""
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt

from overseer.db import get_conn

_UNUSABLE_HASH = "!disabled"
_MAX_DEPTH = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_plus(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def check_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed or hashed == _UNUSABLE_HASH:
        return False
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


def users_exist() -> bool:
    """Return True if the users table exists and has at least one row."""
    try:
        conn = get_conn()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table' AND name='users'"
        ).fetchone()
        if not row or row["n"] == 0:
            conn.close()
            return False
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        conn.close()
        return count > 0
    except Exception:
        return False


def get_user(username: str) -> dict | None:
    """Return user row as dict (without password_hash) or None."""
    try:
        conn = get_conn()
        row = conn.execute(
            "SELECT id, username, role, reports_to, password_hash, setup_token, "
            "setup_token_expires, setup_token_attempts, created_at, created_by "
            "FROM users WHERE username=?", (username,)).fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception:
        return None


def get_user_by_id(user_id: str) -> dict | None:
    try:
        conn = get_conn()
        row = conn.execute(
            "SELECT id, username, role, reports_to, password_hash, "
            "setup_token, setup_token_expires, setup_token_attempts, "
            "created_at, created_by FROM users WHERE id=?", (user_id,)).fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception:
        return None


def get_user_by_token(token: str) -> dict | None:
    try:
        conn = get_conn()
        row = conn.execute(
            "SELECT id, username, role, password_hash, setup_token, "
            "setup_token_expires, setup_token_attempts "
            "FROM users WHERE setup_token=?", (token,)).fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception:
        return None


def create_user(username: str, role: str, reports_to: str | None,
                created_by: str) -> tuple[str, str]:
    """
    Create a user with an unusable password hash and a secure setup token.
    Returns (user_id, setup_token).
    """
    if role not in ("admin", "manager", "junior"):
        raise ValueError(f"Invalid role: {role}")
    if not username or not username.strip():
        raise ValueError("Username required")

    user_id = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    expires = _now_plus(24)

    conn = get_conn()
    with conn:
        conn.execute(
            "INSERT INTO users (id, username, role, reports_to, password_hash, "
            "setup_token, setup_token_expires, setup_token_attempts, created_at, created_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (user_id, username.strip(), role, reports_to, _UNUSABLE_HASH,
             token, expires, _now(), created_by))
    conn.close()
    return user_id, token


def setup_password(token: str, password: str) -> tuple[bool, str]:
    """
    Set password for a user via their setup token.
    Returns (success, error_message).
    """
    if not token or not password:
        return False, "Token and password required"
    if len(password) < 8:
        return False, "Password must be at least 8 characters"

    user = get_user_by_token(token)
    if not user:
        return False, "Invalid or already-used setup link"

    # Check expiry
    try:
        expires = datetime.fromisoformat(user["setup_token_expires"])
        if datetime.now(timezone.utc) > expires:
            return False, "Setup link has expired (24-hour limit)"
    except (TypeError, ValueError):
        return False, "Invalid setup link"

    # Check attempt limit
    if user["setup_token_attempts"] >= 5:
        return False, "Too many attempts — contact your administrator"

    conn = get_conn()
    with conn:
        conn.execute(
            "UPDATE users SET setup_token_attempts = setup_token_attempts + 1 WHERE id=?",
            (user["id"],))
    conn.close()

    new_hash = hash_password(password)
    conn = get_conn()
    with conn:
        conn.execute(
            "UPDATE users SET password_hash=?, setup_token=NULL, "
            "setup_token_expires=NULL, setup_token_attempts=0 WHERE id=?",
            (new_hash, user["id"]))
    conn.close()
    return True, ""


def validate_hierarchy(role: str, reports_to: str | None) -> tuple[bool, str]:
    """
    Validate that reports_to makes sense for the given role.
    admin → no reports_to
    manager → must report to an admin
    junior → must report to a manager
    """
    if role == "admin":
        return True, ""
    if not reports_to:
        return False, f"A {role} must have a reports_to manager"

    manager = get_user_by_id(reports_to)
    if not manager:
        return False, "reports_to user not found"

    if role == "manager" and manager["role"] != "admin":
        return False, "Manager must report to an admin"
    if role == "junior" and manager["role"] != "manager":
        return False, "Junior must report to a manager"
    return True, ""


def prevent_circular_ref(user_id: str, proposed_reports_to: str | None) -> bool:
    """Return True if the proposed relationship is safe (no cycle)."""
    if not proposed_reports_to:
        return True
    if user_id == proposed_reports_to:
        return False
    # Walk up the chain from proposed_reports_to
    visited = {user_id}
    current = proposed_reports_to
    for _ in range(_MAX_DEPTH + 1):
        if current in visited:
            return False
        if not current:
            return True
        visited.add(current)
        parent = get_user_by_id(current)
        if not parent:
            return True
        current = parent["reports_to"]
    return True


def list_users() -> list[dict]:
    """Return all users (without password_hash)."""
    try:
        conn = get_conn()
        rows = conn.execute(
            "SELECT id, username, role, reports_to, created_at, created_by "
            "FROM users ORDER BY role, username").fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def get_org_tree() -> list[dict]:
    """Return org hierarchy as nested list: admins at root, managers under them, juniors under managers."""
    users = list_users()
    by_id = {u["id"]: {**u, "children": []} for u in users}
    roots = []
    for u in by_id.values():
        parent_id = u["reports_to"]
        if parent_id and parent_id in by_id:
            by_id[parent_id]["children"].append(u)
        else:
            roots.append(u)
    return roots


def admin_count() -> int:
    try:
        conn = get_conn()
        n = conn.execute("SELECT COUNT(*) AS n FROM users WHERE role='admin'").fetchone()["n"]
        conn.close()
        return n
    except Exception:
        return 0


def delete_user(user_id: str) -> tuple[bool, str]:
    """Delete user. Prevents deleting the last admin."""
    user = get_user_by_id(user_id)
    if not user:
        return False, "User not found"
    if user["role"] == "admin" and admin_count() <= 1:
        return False, "Cannot delete the last administrator"
    conn = get_conn()
    with conn:
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.close()
    return True, ""


def update_user(user_id: str, role: str | None, reports_to: str | None) -> tuple[bool, str]:
    """Update a user's role and/or reports_to."""
    user = get_user_by_id(user_id)
    if not user:
        return False, "User not found"

    new_role = role if role is not None else user["role"]
    new_reports_to = reports_to if reports_to is not None else user["reports_to"]

    if new_role not in ("admin", "manager", "junior"):
        return False, f"Invalid role: {new_role}"

    # Prevent demoting last admin
    if user["role"] == "admin" and new_role != "admin" and admin_count() <= 1:
        return False, "Cannot demote the last administrator"

    ok, err = validate_hierarchy(new_role, new_reports_to)
    if not ok:
        return False, err

    if not prevent_circular_ref(user_id, new_reports_to):
        return False, "Circular reference detected"

    conn = get_conn()
    with conn:
        conn.execute(
            "UPDATE users SET role=?, reports_to=? WHERE id=?",
            (new_role, new_reports_to, user_id))
    conn.close()
    return True, ""


def seed_demo_users(credentials: dict[str, str]) -> None:
    """
    Seed admin/manager/junior demo accounts with real passwords.
    reports_to is wired by UUID: manager→admin, junior→manager.
    Idempotent — skips any username that already exists.
    """
    conn = get_conn()
    now = _now()

    def _upsert(username: str, role: str, reports_to_id: str | None) -> str:
        row = conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if row:
            return row["id"]
        plain = credentials.get(username, username + "123")
        pw_hash = bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()
        uid = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO users (id, username, role, reports_to, password_hash, "
            "setup_token, setup_token_expires, setup_token_attempts, created_at, created_by)"
            " VALUES (?, ?, ?, ?, ?, NULL, NULL, 0, ?, ?)",
            (uid, username, role, reports_to_id, pw_hash, now, "seed"))
        return uid

    admin_id   = _upsert("admin",   "admin",   None)
    manager_id = _upsert("manager", "manager", admin_id)
    _upsert("junior", "junior", manager_id)
    conn.commit()
    conn.close()


def reset_setup_token(user_id: str) -> str | None:
    """Generate a fresh setup token for an existing user (admin use only)."""
    user = get_user_by_id(user_id)
    if not user:
        return None
    token = secrets.token_urlsafe(32)
    expires = _now_plus(24)
    conn = get_conn()
    with conn:
        conn.execute(
            "UPDATE users SET setup_token=?, setup_token_expires=?, "
            "setup_token_attempts=0 WHERE id=?",
            (token, expires, user_id))
    conn.close()
    return token
