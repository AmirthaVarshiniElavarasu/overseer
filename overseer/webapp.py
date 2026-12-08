"""
overseer/webapp.py — the Overseer app.

    python -m overseer.webapp

Two auth modes:
  User mode   — when the users table has at least one user (bcrypt username+password).
  Demo mode   — when no users exist (single shared password, used by tests).

Both modes use the same cookie key overseer_session.
Rule 3: Irreversible actions still need a human at the approval form.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from overseer.approvals import propose, resolve
from overseer.clocks import live_warnings
from overseer.daily_loop import DAYS, AlreadyRunning, job_lock, process_document
from overseer.db import get_conn, init_db
from overseer.mailbox import Mailbox, transport
from overseer.outbox import dispatch_pending
from overseer import projects as projects_mod
from overseer import reader
from overseer.planner import _load_vendor_db
from overseer.status import daily_status

ROOT = Path(__file__).parent.parent
WEB  = Path(__file__).parent / "web"
JOB_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,39}")

# ── CHATBOT HELPERS ──────────────────────────────────────────────────────────

_EMAIL_RE = re.compile(
    r'(send|email|notify|remind|draft|write|compose).{0,30}?(to\b|about\b|regarding\b)|'
    r'(email|send).{0,20}?(deadline|reminder|update|status|report|notice)',
    re.I)


def _chat_context(job_id: str) -> dict:
    if not job_id:
        return {"error": "No job selected", "job_id": None}
    conn = get_conn()
    job = conn.execute("SELECT id, status FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        conn.close()
        return {"error": f"Job '{job_id}' not found", "job_id": job_id}
    day = conn.execute(
        "SELECT COALESCE(MAX(step_number), 0) AS d FROM plan_steps WHERE job_id=? AND status='done'",
        (job_id,)).fetchone()["d"]
    clocks = [dict(r) for r in conn.execute(
        "SELECT name, vendor, due_date, status FROM clocks WHERE job_id=? ORDER BY due_date LIMIT 10",
        (job_id,))]
    pending = [dict(r) for r in conn.execute(
        "SELECT id, action_type, description FROM approvals"
        " WHERE job_id=? AND status='pending' ORDER BY requested_at", (job_id,))]
    facts = [dict(r) for r in conn.execute(
        "SELECT vendor, field, value FROM facts"
        " WHERE job_id=? AND superseded_by IS NULL ORDER BY vendor, field LIMIT 25",
        (job_id,))]
    recent = [dict(r) for r in conn.execute(
        "SELECT day, action, detail FROM action_log WHERE job_id=? ORDER BY created_at DESC LIMIT 12",
        (job_id,))]
    conn.close()
    from overseer.clocks import current_energization, sim_date
    from overseer.planner import _load_vendor_db
    energization = current_energization(job_id, day)
    sim = sim_date(max(day, 1))
    vendors = {k: v.get("name", k) for k, v in _load_vendor_db().items()}
    return {
        "job_id": job_id, "status": job["status"], "simulation_day": day,
        "simulated_date": sim.isoformat(), "energization_date": energization.isoformat(),
        "days_to_energization": (energization - sim).days,
        "vendors": vendors, "clocks": clocks, "pending_approvals": pending,
        "extracted_facts": [{**f, "vendor_name": vendors.get(f["vendor"], f["vendor"])} for f in facts],
        "recent_activity": recent,
    }


def _smart_reply(message: str, ctx: dict) -> str | None:
    ml = message.lower()
    if any(w in ml for w in ("deadline", "clock", "expir", "due", "storage", "warrant", "notice")):
        clocks = ctx.get("clocks", [])
        if not clocks:
            return "No deadline clocks recorded yet for this job."
        lines = [
            f"• {c['name'].replace('_', ' ').title()} — {ctx['vendors'].get(c['vendor'], c['vendor'])}: "
            f"due {c['due_date']} ({c['status'].upper()})"
            for c in clocks]
        return "Current deadlines:\n" + "\n".join(lines)
    if any(w in ml for w in ("pending", "approval", "approve", "waiting", "need", "action")):
        pending = ctx.get("pending_approvals", [])
        if not pending:
            return "Nothing is waiting for your approval right now. All clear!"
        lines = [f"• {p['action_type'].replace('_', ' ').title()}: {p['description'][:70]}"
                 for p in pending]
        return f"{len(pending)} item(s) need your approval:\n" + "\n".join(lines)
    if any(w in ml for w in ("fact", "extract", "document", "value", "price", "deliver", "quote")):
        facts = ctx.get("extracted_facts", [])
        if not facts:
            return "No facts extracted yet. Upload vendor documents to begin."
        lines = [f"• {f['vendor_name']}: {f['field'].replace('_', ' ')} = {f['value']}"
                 for f in facts[:8]]
        note = f" (showing 8 of {len(facts)})" if len(facts) > 8 else ""
        return f"Extracted facts{note}:\n" + "\n".join(lines)
    if any(w in ml for w in ("status", "summary", "how", "progress", "overview", "update")):
        days_left = ctx.get("days_to_energization", "?")
        p_count = len(ctx.get("pending_approvals", []))
        fired = sum(1 for c in ctx.get("clocks", []) if c["status"] == "fired")
        return (f"Project status (simulation day {ctx.get('simulation_day', 0)}):\n"
                f"• Energization in {days_left} days ({ctx.get('energization_date', '?')})\n"
                f"• {p_count} item(s) awaiting your approval\n"
                f"• {fired} clock(s) fired (need action)\n"
                f"• {len(ctx.get('extracted_facts', []))} facts extracted from vendor documents")
    if any(w in ml for w in ("vendor", "supplier", "who", "contact", "email")):
        vendors = ctx.get("vendors", {})
        if not vendors:
            return "No vendor information available."
        from overseer.planner import _load_vendor_db
        db = _load_vendor_db()
        lines = [f"• {code} — {name} ({db.get(code, {}).get('email', 'no email')})"
                 for code, name in vendors.items()]
        return "Vendors in this project:\n" + "\n".join(lines)
    return None


def _build_email_draft(message: str, ctx: dict, job_id: str) -> dict:
    from overseer.planner import _load_vendor_db
    vendors_db = _load_vendor_db()
    to_email, to_name, vendor_code = "", "Project Team", ""
    for code, info in vendors_db.items():
        name = info.get("name", "")
        if code.lower() in message.lower() or (name and name.lower() in message.lower()):
            to_email = info.get("email", "")
            to_name  = name
            vendor_code = code
            break
    clocks_summary = "".join(
        f"\n  - {c['name'].replace('_', ' ').title()} for {ctx.get('vendors', {}).get(c['vendor'], c['vendor'])}: {c['due_date']}"
        for c in ctx.get("clocks", [])[:4])
    prompt = (
        "Compose a professional procurement email for Project Helix (500-bed hospital, Pune).\n"
        f"User request: {message}\n"
        f"Recipient: {to_name} ({to_email or 'email not on file'})\n"
        f"Simulation day: {ctx.get('simulation_day', 0)}, "
        f"energization in {ctx.get('days_to_energization', '?')} days.\n"
        f"Relevant clocks: {clocks_summary or ' none recorded'}\n\n"
        "Output JSON with keys: subject (str), body (str, 3-4 short paragraphs), "
        f"to_name (str), to_email (str). No other text.")
    from overseer import llm as _llm
    try:
        raw  = _llm.call_planner(prompt, json_mode=True)
        data = json.loads(raw)
        if isinstance(data.get("subject"), str) and isinstance(data.get("body"), str):
            return {**data, "to_email": to_email or data.get("to_email", ""),
                    "to_name": to_name or data.get("to_name", ""), "vendor_code": vendor_code}
    except Exception:
        pass
    subject = f"Project Helix – {message[:60]}"
    body    = (f"Dear {to_name},\n\n"
               f"We are writing regarding Project Helix.\n\n{message}\n\n"
               "Please respond at your earliest convenience.\n\nKind regards,\nProject Helix Team")
    return {"subject": subject, "body": body, "to_email": to_email,
            "to_name": to_name, "vendor_code": vendor_code}


COOKIE = "overseer_session"
MAX_FAILURES = 5            # wrong passwords per account before it locks
MAX_CLIENT_FAILURES = 50    # per address: high, because local users share 127.0.0.1
LOCK_SECONDS = 15 * 60
SESSION_SECONDS = 12 * 3600
SEND_RETRY_SECONDS = 2      # how often a waiting approval checks if the job runner is done
SEND_WAIT_SECONDS = 600
MAX_JSON_BYTES = 25 * 1024 * 1024   # chat carries base64 audio and images
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self' https://fonts.googleapis.com https://fonts.gstatic.com; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; frame-ancestors 'self'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _mailbox_path() -> str:
    return os.getenv("OVERSEER_MAILBOX", str(ROOT / "mailbox.db"))


def _log_path() -> Path:
    return Path(_mailbox_path()).parent / "web_runner.log"


def _rows(sql, *args) -> list:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def _reply(data, status=200):
    return JSONResponse(data, status_code=status, headers=SECURITY_HEADERS)


def _error(message, status):
    return _reply({"error": message}, status)


def create_app(password: str, demo: bool = True) -> Starlette:
    init_db()
    # sessions maps token → {username, role, user_id}
    sessions: dict = {}
    failures: dict  = {}     # key -> times of recent failures
    runner          = {"process": None, "job": None, "stopped": False}
    lock            = threading.Lock()
    doc_lock        = threading.Lock()   # one document approval is read at a time

    def password_ok(given) -> bool:
        return isinstance(given, str) and hmac.compare_digest(given.encode(), password.encode())

    def _recent(key: str) -> list:
        now = time.time()
        times = [t for t in failures.get(key, ()) if now - t < LOCK_SECONDS]
        if times:
            failures[key] = times
        else:
            failures.pop(key, None)
        return times

    def _locked(account: str, request) -> bool:
        return (len(_recent("user:" + account)) >= MAX_FAILURES
                or len(_recent("ip:" + _client(request))) >= MAX_CLIENT_FAILURES)

    def _failed(account: str, request) -> None:
        for key in ("user:" + account, "ip:" + _client(request)):
            failures.setdefault(key, []).append(time.time())

    def _client(request) -> str:
        return request.client.host if request.client else "local"

    def _new_session(user: dict | None) -> str:
        token = secrets.token_urlsafe(32)
        sessions[token] = ({"username": user["username"], "role": user["role"], "user_id": user["id"]}
                           if user else {"username": "demo", "role": "admin", "user_id": None})
        sessions[token]["created"] = time.time()
        return token

    def _session(request) -> dict | None:
        """The signed-in session, with its role read fresh from the users table."""
        from overseer.auth import get_user
        token = request.cookies.get(COOKIE)
        sess = sessions.get(token)
        if not sess:
            return None
        if time.time() - sess.get("created", 0) > SESSION_SECONDS:
            sessions.pop(token, None)
            return None
        if sess.get("user_id"):
            user = get_user(sess["username"])
            if not user or user["id"] != sess["user_id"]:
                sessions.pop(token, None)
                return None
            sess["role"] = user["role"]
        return sess

    def signed_in(request) -> bool:
        return _session(request) is not None

    def _require_role(request, *roles) -> dict | None:
        """Return session dict if authenticated and role matches, else None."""
        sess = _session(request)
        if not sess:
            return None
        if roles and sess.get("role") not in roles:
            return False   # authenticated but wrong role
        return sess

    def our_process_running() -> bool:
        return runner["process"] is not None and runner["process"].poll() is None

    def busy() -> bool:
        if our_process_running():
            return True
        try:
            with job_lock():
                return False
        except AlreadyRunning:
            return True

    async def _read_capped(request, limit: int) -> bytes | None:
        """The request body, or None once it is longer than limit (checked before reading)."""
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            return None
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
        return b"".join(chunks)

    def api(handler, public=False):
        import asyncio
        async def endpoint(request):
            body = {}
            if request.method in ("POST", "PATCH", "DELETE"):
                if request.headers.get("x-overseer") != "1":
                    return _error("request refused", 403)
                raw = await _read_capped(request, MAX_JSON_BYTES)
                if raw is None:
                    return _error("request too large", 413)
                if raw or request.method != "DELETE":
                    try:
                        body = json.loads(raw)
                        assert isinstance(body, dict)
                    except (ValueError, AssertionError):
                        return _error("expected a JSON object", 400)
            if not public and not signed_in(request):
                return _error("sign in first", 401)
            # Run sync handlers in a thread so the event loop stays alive for
            # long-running calls (transcription + LLM can take 20-30 s).
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, handler, request, body)
        return endpoint

    # ── AUTH ──────────────────────────────────────────────────────────────────

    def login(request, body):
        from overseer.auth import users_exist, get_user, check_password
        if users_exist():
            # User-mode login: failures count per account and per address
            username = str(body.get("username", "")).strip()[:80]
            pw       = str(body.get("password", ""))
            if _locked(username, request):
                return _error("too many failed sign-ins: try again in 15 minutes", 429)
            user     = get_user(username)
            if not user or not check_password(pw, user["password_hash"]):
                _failed(username, request)
                return _error("wrong credentials", 401)
            # Reject users who have not completed setup
            if user["password_hash"] == "!disabled":
                return _error("account not yet set up — use the setup link", 403)
            failures.pop("user:" + username, None)
            token = _new_session(user)
            response = _reply({"ok": True, "role": user["role"], "username": user["username"]})
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
            return response
        else:
            # Shared-password mode (tests + first-run before any users exist)
            if _locked("demo", request):
                return _error("too many wrong passwords: try again in 15 minutes", 429)
            if not password_ok(body.get("password")):
                _failed("demo", request)
                return _error("wrong password", 401)
            failures.pop("user:demo", None)
            token = _new_session(None)
            response = _reply({"ok": True, "role": "admin", "username": "demo"})
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
            return response

    def logout(request, body):
        sessions.pop(request.cookies.get(COOKIE), None)
        return _reply({"ok": True})

    def me(request, body):
        sess = _session(request)
        if not sess:
            return _error("sign in first", 401)
        return _reply({"username": sess["username"], "role": sess["role"],
                       "user_id": sess.get("user_id")})

    # ── SETUP (password configuration via invitation token) ──────────────────

    async def setup_page(request):
        return FileResponse(WEB / "index.html", headers=SECURITY_HEADERS)

    def do_setup(request, body):
        from overseer.auth import setup_password
        token    = str(body.get("token", "")).strip()
        password_new = str(body.get("password", ""))
        ok, err  = setup_password(token, password_new)
        if not ok:
            return _error(err, 400)
        return _reply({"ok": True})

    # ── ADMIN ────────────────────────────────────────────────────────────────

    def admin_list_users(request, body):
        sess = _require_role(request, "admin")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import list_users, get_org_tree
        return _reply({"users": list_users(), "tree": get_org_tree()})

    def admin_create_user(request, body):
        sess = _require_role(request, "admin")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import create_user, validate_hierarchy
        username   = str(body.get("username", "")).strip()
        role       = str(body.get("role", "")).strip()
        reports_to = body.get("reports_to") or None

        if not username or not role:
            return _error("username and role required", 400)

        ok, err = validate_hierarchy(role, reports_to)
        if not ok:
            return _error(err, 400)

        try:
            user_id, token = create_user(username, role, reports_to, sess["username"])
        except ValueError as exc:
            return _error(str(exc), 400)
        except Exception as exc:
            if "UNIQUE" in str(exc):
                return _error("Username already exists", 409)
            return _error(str(exc), 500)

        setup_url = f"/setup?token={token}"
        return _reply({"ok": True, "user_id": user_id, "setup_url": setup_url, "token": token}, 201)

    def admin_update_user(request, body):
        sess = _require_role(request, "admin")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import update_user
        uid = request.path_params["uid"]
        role       = body.get("role")
        reports_to = body.get("reports_to")
        ok, err = update_user(uid, role, reports_to)
        if not ok:
            return _error(err, 400)
        return _reply({"ok": True})

    def admin_delete_user(request, body):
        sess = _require_role(request, "admin")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import delete_user
        uid = request.path_params["uid"]
        ok, err = delete_user(uid)
        if not ok:
            return _error(err, 400)
        return _reply({"ok": True})

    def admin_reset_token(request, body):
        sess = _require_role(request, "admin")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import reset_setup_token
        uid   = request.path_params["uid"]
        token = reset_setup_token(uid)
        if not token:
            return _error("User not found", 404)
        return _reply({"ok": True, "token": token, "setup_url": f"/setup?token={token}"})

    def list_users_for_role(request, body):
        """
        Admin: returns all users.
        Manager: returns only their direct juniors (reports_to = manager's user_id).
        Junior: forbidden.
        """
        sess = _require_role(request, "admin", "manager")
        if not sess:
            return _error("sign in first", 401) if sess is None else _error("forbidden", 403)
        from overseer.auth import list_users
        all_u = list_users()
        if sess.get("role") == "admin":
            return _reply({"users": all_u})
        # manager: only their own juniors
        my_id = sess.get("user_id")
        return _reply({"users": [u for u in all_u
                                 if u.get("role") == "junior" and u.get("reports_to") == my_id]})

    # ── PROJECTS ──────────────────────────────────────────────────────────────

    def _user_projects(sess) -> list:
        """Projects visible to this session: all for admin, created-or-assigned for manager, assigned for junior."""
        if not sess:
            return []
        role = sess.get("role")
        if role == "admin":
            return _rows("SELECT id, name, description, status, created_by, created_at, manager"
                         " FROM projects WHERE status='active' ORDER BY created_at DESC")
        uid      = sess.get("user_id")
        username = sess.get("username", "")
        if role == "manager":
            # manager sees projects they created AND projects they are a member of
            return _rows(
                "SELECT DISTINCT p.id, p.name, p.description, p.status, p.created_by, p.created_at,"
                " p.manager FROM projects p LEFT JOIN project_members pm ON pm.project_id=p.id"
                " WHERE p.status='active' AND (COALESCE(p.manager, p.created_by)=? OR pm.user_id=?)"
                " ORDER BY p.created_at DESC", username, uid)
        # junior: only explicitly assigned projects
        if not uid:
            return []
        return _rows(
            "SELECT p.id, p.name, p.description, p.status, p.created_by, p.created_at, p.manager"
            " FROM projects p JOIN project_members pm ON pm.project_id=p.id"
            " WHERE pm.user_id=? AND p.status='active' ORDER BY p.created_at DESC", uid)

    def list_projects(request, body):
        sess = _session(request)
        projects = _user_projects(sess)
        # attach the manager, member list and document count to each
        for p in projects:
            p["manager"] = p.get("manager") or p["created_by"]
            p["can_manage"] = projects_mod.can_manage_project(sess, p["id"])
            p["documents"] = len(projects_mod.documents(p["id"]))
            p["members"] = _rows(
                "SELECT pm.user_id, u.username, u.role FROM project_members pm"
                " LEFT JOIN users u ON u.id=pm.user_id WHERE pm.project_id=?", p["id"])
        return _reply({"projects": projects})

    def create_project(request, body):
        sess = _require_role(request, "admin", "manager")
        if not sess:
            return _error("admin or manager only", 403)
        name = str(body.get("name", "")).strip()
        desc = str(body.get("description", "")).strip()[:500]
        if not name or len(name) > 80:
            return _error("project name required (max 80 chars)", 400)
        manager = sess["username"]
        if sess.get("role") == "admin" and body.get("manager"):
            manager = str(body["manager"]).strip()
            if not _rows("SELECT 1 FROM users WHERE username=? AND role='manager'", manager):
                return _error("the project's manager must be a manager", 400)
        pid = projects_mod.create_project(name, desc, sess["username"], manager)
        return _reply({"ok": True, "id": pid, "name": name, "manager": manager})

    def edit_project(request, body):
        sess = _session(request)
        pid = request.path_params["pid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("only the project's manager or an admin can edit it", 403)
        changes = {}
        if "name" in body:
            name = str(body["name"]).strip()
            if not name or len(name) > 80:
                return _error("project name required (max 80 chars)", 400)
            changes["name"] = name
        if "description" in body:
            changes["description"] = str(body["description"]).strip()[:500]
        if "manager" in body:
            if sess.get("role") != "admin":
                return _error("only an admin can change a project's manager", 403)
            manager = str(body["manager"]).strip()
            if not _rows("SELECT 1 FROM users WHERE username=? AND role='manager'", manager):
                return _error("the project's manager must be a manager", 400)
            changes["manager"] = manager
        if not changes:
            return _error("nothing to change", 400)
        conn = get_conn()
        with conn:
            conn.execute("UPDATE projects SET " + ", ".join(f"{k}=?" for k in changes)
                         + " WHERE id=?", (*changes.values(), pid))
        conn.close()
        return _reply({"ok": True})

    def delete_project(request, body):
        sess = _require_role(request, "admin", "manager")
        if not sess:
            return _error("admin or manager only", 403)
        pid = request.path_params["pid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("you can only delete projects you manage", 403)
        conn = get_conn()
        with conn:
            conn.execute("DELETE FROM project_members WHERE project_id=?", (pid,))
            conn.execute("UPDATE projects SET status='deleted' WHERE id=?", (pid,))
        conn.close()
        return _reply({"ok": True})

    def project_add_member(request, body):
        sess = _require_role(request, "admin", "manager")
        if not sess:
            return _error("admin or manager only", 403)
        pid = request.path_params["pid"]
        uid = str(body.get("user_id", "")).strip()
        if not uid:
            return _error("user_id required", 400)
        if not projects_mod.can_manage_project(sess, pid):
            return _error("you can only manage members in your own projects", 403)
        if sess.get("role") == "manager":
            from overseer.auth import get_user_by_id as _get_uid
            target = _get_uid(uid)
            if not target or target.get("role") != "junior":
                return _error("managers can only assign junior users to projects", 403)
            if target.get("reports_to") != sess.get("user_id"):
                return _error("you can only assign juniors who report to you", 403)
        conn = get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO project_members (project_id, user_id, added_by, added_at)"
                " VALUES (?, ?, ?, ?)",
                (pid, uid, sess["username"], datetime.now(timezone.utc).isoformat()))
        conn.close()
        return _reply({"ok": True})

    def project_remove_member(request, body):
        sess = _require_role(request, "admin", "manager")
        if not sess:
            return _error("admin or manager only", 403)
        pid = request.path_params["pid"]
        uid = request.path_params["uid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("you can only manage members in your own projects", 403)
        conn = get_conn()
        with conn:
            conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
        conn.close()
        return _reply({"ok": True})

    # ── JOBS ─────────────────────────────────────────────────────────────────

    def jobs(request, body):
        pid = request.query_params.get("project_id", "")
        rows = projects_mod.visible_jobs(_session(request), pid)
        return _reply({"jobs": rows,
                        "mode": "local AI · demo jobs replay saved replies" if demo else "local AI (live)"})

    def start(request, body):
        sess = _session(request)
        name       = body.get("name")
        pace       = body.get("pace", 1)
        project_id = str(body.get("project_id", "")).strip() or None
        if not isinstance(name, str) or not JOB_NAME.fullmatch(name):
            return _error("job name: letters, numbers, - and _ (up to 40)", 400)
        if not isinstance(pace, (int, float)) or not 0 <= pace <= 5:
            return _error("pace must be between 0 and 5 seconds", 400)

        # Juniors cannot start jobs
        if sess and sess.get("role") == "junior":
            return _error("juniors cannot start jobs — ask your manager", 403)

        # Access control: a project's jobs are started by its manager or an admin
        if project_id and not projects_mod.can_manage_project(sess, project_id):
            return _error("only the project's manager or an admin can start its jobs", 403)

        # An existing job may only be restarted by someone who can already manage it
        init_db()
        conn = get_conn()
        exists = conn.execute("SELECT 1 FROM jobs WHERE id=?", (name,)).fetchone()
        conn.close()
        if exists and sess and sess.get("role") and not projects_mod.can_manage_job(sess, name):
            return _error("that job belongs to someone else", 403)

        # Create the job record first (so project_id is stored before the subprocess starts)
        conn = get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO jobs (id, name, status, seed, created_at, updated_at,"
                " project_id, created_by) VALUES (?, 'New Job', 'pending', 42, ?, ?, ?, ?)",
                (name, datetime.now(timezone.utc).isoformat(),
                 datetime.now(timezone.utc).isoformat(), project_id,
                 sess.get("username") if sess else None))
        conn.close()

        if not _launch(name, pace, use_demo=demo):
            return _error("a job is already running", 409)
        _log_started(sess, name)
        return _reply({"ok": True})

    def _launch(name: str, pace, use_demo: bool) -> bool:
        """Start the runner for a job. False if one is already running."""
        with lock:
            if busy():
                return False
            command = [sys.executable, "-m", "overseer.main", "--job", name,
                       "--seed", "42", "--pace", str(pace)] + (["--demo"] if use_demo else [])
            with open(_log_path(), "w") as log_f:
                runner.update(job=name, stopped=False, process=subprocess.Popen(
                    command, cwd=ROOT, stdout=log_f, stderr=subprocess.STDOUT))
        return True

    def _log_started(sess, name: str):
        if sess and sess.get("username"):
            conn = get_conn()
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO action_log (id, job_id, day, action, detail, created_at)"
                    " VALUES (?, ?, 0, 'job_started', ?, ?)",
                    (str(uuid.uuid4()), name, f"Job started by {sess['username']}",
                     datetime.now(timezone.utc).isoformat()))
            conn.close()

    def stop(request, body):
        if not projects_mod.can_manage_job(_session(request), request.path_params["job"]):
            return _error("only the project's manager or an admin can stop a job", 403)
        with lock:
            if runner["job"] != request.path_params["job"] or not our_process_running():
                return _error("this job is not running here", 409)
            runner["process"].kill()
            runner["process"].wait(timeout=10)
            runner["stopped"] = True
        return _reply({"ok": True})

    def job_view(request, body):
        job_id = request.path_params["job"]
        day_p  = request.query_params.get("day")
        if day_p is not None:
            if not day_p.isdigit() or not 1 <= int(day_p) <= DAYS:
                return _error(f"day must be 1 to {DAYS}", 400)
            day_p = int(day_p)
        if not projects_mod.can_view_job(_session(request), job_id):
            return _error("this job is not assigned to you", 403)
        job = _rows("SELECT id, status, job_type, project_id, created_by, instruction, brief"
                    " FROM jobs WHERE id=?", job_id)
        if job:
            job[0]["brief"] = json.loads(job[0]["brief"]) if job[0]["brief"] else None
            job[0]["assignees"] = projects_mod.assignees(job_id)
            job[0]["can_manage"] = projects_mod.can_manage_job(_session(request), job_id)
        if runner["job"] == job_id and runner["process"] is not None:
            code    = runner["process"].poll()
            running = code is None
            failed  = code not in (None, 0) and not runner["stopped"]
        else:
            running, failed = False, False
        if not job:
            if running or failed:
                return _reply({"starting": running, "running": running,
                               "problem": _problem() if failed else None})
            return _error("no such job", 404)

        approvals_list = [{**a, "payload": json.loads(a["payload"])} for a in _rows(
            "SELECT id, action_type, description, payload, status, resolved_at FROM approvals"
            " WHERE job_id=? ORDER BY status!='pending', rowid", job_id)]
        for item in approvals_list:
            if item["status"] == "pending":
                extra = live_warnings({**item, "job_id": job_id,
                                       "payload": json.dumps(item["payload"])})
                if extra:
                    review = item["payload"].get("review") or {}
                    item["payload"]["review"] = {
                        **review, "warnings": review.get("warnings", []) + extra}
        sent = [{**o, "payload": json.loads(o["payload"])} for o in _rows(
            "SELECT idempotency_key, action_type, recipient, payload, status, sent_at"
            " FROM outbox WHERE job_id=? ORDER BY rowid", job_id)]
        keys      = {o["idempotency_key"] for o in sent}
        delivered = [k for k in Mailbox(_mailbox_path()).delivered_keys() if k in keys]
        done      = _rows("SELECT COUNT(*) AS n FROM plan_steps WHERE job_id=?"
                          " AND step_number IS NOT NULL AND status='done'", job_id)[0]["n"]
        return _reply({
            "job": job[0], "running": running, "days_done": done, "days": DAYS,
            "stopped_by_you": runner["job"] == job_id and runner["stopped"],
            "problem": _problem() if failed else None,
            "status": daily_status(job_id, day_p),
            "vendor_info": {k: {"name": v.get("name", k), "email": v.get("email", "")}
                            for k, v in _load_vendor_db().items()},
            "approvals": approvals_list, "sent": sent,
            "report": projects_mod.job_report(job_id),
            "integrity": {"delivered": len(delivered), "unique": len(set(delivered))},
            "facts": _rows("SELECT vendor, doc_name, field, value, source_text FROM facts"
                           " WHERE job_id=? ORDER BY vendor, doc_name, field, value", job_id),
            "log": _rows("SELECT day, action, detail, created_at FROM action_log WHERE job_id=?"
                         " ORDER BY created_at DESC, id DESC LIMIT 300", job_id),
        })

    def _problem() -> str:
        text = _log_path().read_text(encoding="utf-8", errors="replace") if _log_path().exists() else ""
        return "\n".join(text.strip().splitlines()[-4:]) or "the runner stopped"

    # ── APPROVALS ────────────────────────────────────────────────────────────

    def _can_approve(sess: dict, job_id: str) -> bool:
        """The project's manager or an admin; juniors never."""
        return projects_mod.can_manage_job(sess, job_id)

    def decide(request, body):
        from overseer.auth import users_exist, get_user, check_password as _chk
        sess = _session(request)
        if not sess:
            return _error("sign in first", 401)

        # Role gate: juniors cannot reach this handler
        if sess.get("role") == "junior":
            return _error("forbidden", 403)

        decision = body.get("decision")
        name     = body.get("name")
        if decision not in ("approve", "reject") or body.get("confirm") != "yes":
            return _error("type yes to confirm", 400)
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            return _error("enter your name", 400)

        # Password check: bcrypt against user's own hash in user-mode, shared password in demo-mode
        if _locked(sess["username"], request):
            return _error("too many wrong passwords: try again in 15 minutes", 429)
        given_pw = body.get("password")
        if users_exist() and sess.get("user_id"):
            user = get_user(sess["username"])
            ok = bool(user) and _chk(str(given_pw or ""), user["password_hash"])
        else:
            ok = password_ok(given_pw)
        if not ok:
            _failed(sess["username"], request)
            return _error("wrong password", 403)

        approval_id = request.path_params["approval"]
        found = _rows(
            "SELECT job_id, action_type, payload FROM approvals WHERE id=? AND status='pending'",
            approval_id)
        if not found:
            return _error("this request is not pending", 409)

        # Manager approval scope check
        if sess.get("role") == "manager" and not _can_approve(sess, found[0]["job_id"]):
            return _error("you can only approve jobs in projects you manage", 403)

        approver_label = f"{name.strip()} (web app, user: {sess['username']})"

        # process_document approvals are handled inline — no outbox entry needed
        if found[0]["action_type"] == "process_document":
            # Read the document first; the request is marked approved only once that worked,
            # so a model outage leaves it pending and the approver can simply try again.
            with doc_lock:
                if not _rows("SELECT 1 FROM approvals WHERE id=? AND status='pending'", approval_id):
                    return _error("this request is not pending", 409)
                job_id = found[0]["job_id"]
                facts, conflicts = [], []
                if decision == "approve":
                    payload = json.loads(found[0]["payload"])
                    from overseer import llm as _llm
                    if demo:
                        os.environ.setdefault("OVERSEER_DEMO", "1")
                    try:
                        facts, conflicts = process_document(
                            job_id,
                            {"vendor": payload["vendor"], "doc_name": payload["doc_name"],
                             "text": payload["text"]},
                            specialist=lambda p: _llm.call_specialist(p, json_mode=True),
                            embed=_llm.embed, demo=demo)
                    except Exception as exc:
                        return _error(f"could not read the document, try again: {exc}", 503)
                status = "approved" if decision == "approve" else "rejected"
                conn = get_conn()
                with conn:
                    conn.execute("UPDATE approvals SET status=?, resolved_at=? WHERE id=? AND status='pending'",
                                 (status, datetime.now(timezone.utc).isoformat(), approval_id))
                    conn.execute(
                        "INSERT INTO action_log (id, job_id, day, action, detail, created_at)"
                        " VALUES (?, ?, 0, ?, ?, ?)",
                        (str(uuid.uuid4()), job_id, status,
                         f"Document processing {status} by {approver_label}",
                         datetime.now(timezone.utc).isoformat()))
                conn.close()
            if decision == "approve":
                return _reply({"ok": True, "processed": True, "facts": facts, "conflicts": conflicts})
            return _reply({"ok": True, "rejected": True})

        # All other approvals (send_email etc.) go through the outbox
        if not resolve(approval_id, decision == "approve", approver_label):
            return _error("this request is not pending", 409)

        sent_now = False
        if decision == "approve":
            try:
                with job_lock():
                    dispatch_pending(found[0]["job_id"], transport(_mailbox_path()))
                sent_now = True
            except AlreadyRunning:
                # A runner holds the lock; send as soon as it lets go, even after its last day.
                threading.Thread(target=_send_when_free, args=(found[0]["job_id"],), daemon=True).start()
        return _reply({"ok": True, "sent_now": sent_now})

    def _send_when_free(job_id: str):
        deadline = time.time() + SEND_WAIT_SECONDS
        while time.time() < deadline:
            try:
                with job_lock():
                    dispatch_pending(job_id, transport(_mailbox_path()))
                return
            except AlreadyRunning:
                time.sleep(SEND_RETRY_SECONDS)

    MAX_UPLOAD_BYTES = 10 * 1024 * 1024
    _ALLOWED_EXTENSIONS = {
        ".txt", ".pdf", ".docx",
        # Text-based formats safe to read as plain text
        ".json", ".csv", ".tsv", ".md", ".html", ".xml",
        ".yml", ".yaml", ".rst", ".log", ".ini", ".toml",
    }
    _ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
    _IMAGE_MIME = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    }

    async def upload(request):
        if request.headers.get("x-overseer") != "1":
            return _error("request refused", 403)
        if not signed_in(request):
            return _error("sign in first", 401)
        sess = _session(request)
        if sess and sess.get("role") == "junior":
            return _error("juniors cannot upload documents — ask your manager", 403)
        job_id   = request.path_params["job"]
        vendor   = request.headers.get("x-upload-vendor", "").strip()
        filename = request.headers.get("x-upload-filename", "").strip()
        if not vendor:
            return _error("X-Upload-Vendor header required", 400)
        if not filename:
            return _error("X-Upload-Filename header required", 400)
        ext = Path(filename).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            return _error(f"unsupported file type: {ext or '(none)'}", 400)
        filename     = Path(filename).name
        job_rows     = _rows("SELECT id FROM jobs WHERE id=?", job_id)
        if not job_rows:
            return _error("no such job", 404)

        # Managers and juniors may only add documents to jobs in their own projects
        sess = _session(request)
        project = _rows("SELECT project_id FROM jobs WHERE id=?", job_id)[0]["project_id"]
        if project and sess.get("role") != "admin":
            if not _rows("SELECT 1 FROM project_members WHERE project_id=? AND user_id=?",
                         project, sess.get("user_id", "")):
                return _error("you are not a member of this project", 403)

        body_bytes = await _read_capped(request, MAX_UPLOAD_BYTES)
        if body_bytes is None:
            return _error(f"file too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)", 413)
        if not body_bytes:
            return _error("the file is empty", 400)
        upload_dir = ROOT / "data" / "uploads" / job_id
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / filename
        previous = dest.read_bytes() if dest.exists() else None
        dest.write_bytes(body_bytes)
        # Invalidate lru_cache so reader picks up the new file content
        reader._parse.cache_clear()
        try:
            text = await run_in_threadpool(reader.read_text, dest)
        except Exception:
            # unreadable file: put back what was there, so a bad upload never replaces a good one
            if previous is None:
                dest.unlink(missing_ok=True)
            else:
                dest.write_bytes(previous)
            reader._parse.cache_clear()
            return _error(f"could not read {filename}: not a valid {ext[1:]} file", 400)
        if not text.strip():
            return _error(f"no text found in {filename}", 400)

        day_rows = _rows("SELECT MAX(day) AS d FROM events WHERE job_id=?", job_id)
        next_day = (day_rows[0]["d"] or 0) + 1
        event_id = f"{job_id}:upload:{filename}"

        conn = get_conn()
        with conn:
            # INSERT OR REPLACE so re-uploading updates the stored text
            conn.execute(
                "INSERT OR REPLACE INTO events (id, job_id, day, event_type, vendor, payload)"
                " VALUES (?, ?, ?, 'document_received', ?, ?)",
                (event_id, job_id, next_day, vendor,
                 json.dumps({"doc_name": filename, "text": text})))
        conn.close()

        # Rule 3: document processing is an irreversible action (facts are stored in DB).
        # Create an approval so a manager can review before the AI extracts facts.
        preview = text[:500].replace("\n", " ") if text else ""
        approval_payload = json.dumps({
            "vendor": vendor,
            "doc_name": filename,
            "text": text,
            "review": {
                "warnings": [
                    "This document was submitted via the AI Assistant. "
                    "Approving will let the AI extract and store vendor facts automatically."
                ]
            },
            "payload": {
                "message": f"Document preview: {preview}…" if len(text) > 500 else f"Document preview: {preview}"
            },
        })
        approval_id = str(uuid.uuid4())
        conn = get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO approvals"
                " (id, job_id, action_type, description, payload, status, requested_at)"
                " VALUES (?, ?, 'process_document', ?, ?, 'pending', ?)",
                (approval_id, job_id,
                 f"Process {filename} for vendor {vendor}",
                 approval_payload,
                 datetime.now(timezone.utc).isoformat()))
        conn.close()

        return _reply({"ok": True, "pending_approval": True,
                       "approval_id": approval_id, "event_id": event_id})

    # ── PROJECT DOCUMENTS ────────────────────────────────────────────────────

    async def project_upload(request):
        """The project's manager or an admin adds a vendor document; its text is read now."""
        import tempfile
        if request.headers.get("x-overseer") != "1":
            return _error("request refused", 403)
        sess = _session(request)
        if not sess:
            return _error("sign in first", 401)
        pid = request.path_params["pid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("only the project's manager or an admin can add documents", 403)
        vendor   = request.headers.get("x-upload-vendor", "").strip()
        filename = Path(request.headers.get("x-upload-filename", "").strip()).name
        if vendor not in _load_vendor_db():
            return _error("choose one of the listed vendors", 400)
        ext = Path(filename).suffix.lower()
        if not filename or ext not in _ALLOWED_EXTENSIONS:
            return _error(f"unsupported file type: {ext or '(none)'}", 400)
        body_bytes = await _read_capped(request, MAX_UPLOAD_BYTES)
        if body_bytes is None:
            return _error(f"file too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)", 413)
        if not body_bytes:
            return _error("the file is empty", 400)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("upload" + ext)
            path.write_bytes(body_bytes)
            try:
                text = await run_in_threadpool(reader.read_text, path)
            except Exception:
                return _error(f"could not read {filename}: not a valid {ext[1:]} file", 400)
            finally:
                reader._parse.cache_clear()
        if not text.strip():
            return _error(f"no text found in {filename}", 400)
        doc_id = projects_mod.add_document(pid, vendor, filename, text, sess["username"])
        return _reply({"ok": True, "id": doc_id, "doc_name": filename, "chars": len(text)})

    def project_documents(request, body):
        pid = request.path_params["pid"]
        if not projects_mod.can_view_project(_session(request), pid):
            return _error("you are not on this project", 403)
        return _reply({"documents": projects_mod.documents(pid)})

    def project_remove_document(request, body):
        pid = request.path_params["pid"]
        if not projects_mod.can_manage_project(_session(request), pid):
            return _error("only the project's manager or an admin can remove documents", 403)
        conn = get_conn()
        with conn:
            conn.execute("DELETE FROM project_documents WHERE id=? AND project_id=?",
                         (request.path_params["did"], pid))
        conn.close()
        return _reply({"ok": True})

    def project_suggestions(request, body):
        pid = request.path_params["pid"]
        if not projects_mod.can_view_project(_session(request), pid):
            return _error("you are not on this project", 403)
        return _reply(projects_mod.suggest(projects_mod.documents(pid, with_text=True)))

    # ── PROJECT JOBS ─────────────────────────────────────────────────────────

    def agents(request, body):
        return _reply(projects_mod.agents_status())

    def project_brief(request, body):
        """The manager's own instruction: the agent plans it and may ask a few questions."""
        sess = _session(request)
        pid  = request.path_params["pid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("only the project's manager or an admin can give jobs", 403)
        instruction = body.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            return _error("tell the agent what to do", 400)
        if len(instruction) > projects_mod.MAX_INSTRUCTION:
            return _error(f"keep the instruction under {projects_mod.MAX_INSTRUCTION} characters", 400)
        instruction = instruction.strip()
        brief = projects_mod.plan_instruction(
            instruction, projects_mod.documents(pid, with_text=True))
        brief_id = projects_mod.save_brief(pid, instruction, brief, sess["username"])
        return _reply({"brief_id": brief_id, **brief})

    def start_project_job(request, body):
        """The manager picks a job type and juniors; the agents run it on the local models."""
        sess = _session(request)
        pid  = request.path_params["pid"]
        if not projects_mod.can_manage_project(sess, pid):
            return _error("only the project's manager or an admin can start its jobs", 403)
        name, job_type = body.get("name"), body.get("job_type")
        who = body.get("assignees", [])
        if not isinstance(name, str) or not JOB_NAME.fullmatch(name):
            return _error("job name: letters, numbers, - and _ (up to 40)", 400)
        instruction, brief = None, None
        if job_type == projects_mod.CUSTOM:
            brief = projects_mod.get_brief(str(body.get("brief_id", "")), pid)
            if brief is None:
                return _error("ask the agent to plan the instruction first", 400)
            answers = body.get("answers", [])
            if (not isinstance(answers, list) or len(answers) > projects_mod.MAX_QUESTIONS
                    or not all(isinstance(a, str) and len(a) <= 500 for a in answers)):
                return _error("answers must be up to 3 short texts", 400)
            instruction = brief.pop("instruction")
            brief["answers"] = [a.strip() for a in answers]
        elif job_type not in projects_mod.JOB_TYPES:
            return _error("choose one of the suggested job types", 400)
        problem = projects_mod.check_assignees(pid, who)
        if problem:
            return _error(problem, 400)
        if not projects_mod.documents(pid):
            return _error("upload the project's documents first", 400)
        if _rows("SELECT 1 FROM jobs WHERE id=?", name):
            return _error("a job with this name already exists", 409)
        status = projects_mod.agents_status()
        if not status["ok"]:
            return _error("the local AI is not ready: missing "
                          + ", ".join(status["missing"]) + ". Start ollama and pull them.", 503)
        if busy():
            return _error("a job is already running", 409)
        projects_mod.create_job_for_project(pid, name, job_type, who, sess["username"],
                                            instruction=instruction, brief=brief)
        # demo mode replays saved replies; anything not saved yet goes to the live models
        if not _launch(name, 0, use_demo=demo):
            return _error("a job is already running", 409)
        _log_started(sess, name)
        return _reply({"ok": True, "job": name})

    def resume(request, body):
        """Carry on a stopped job from its last finished day (Rule 6)."""
        job_id = request.path_params["job"]
        sess = _session(request)
        found = _rows("SELECT project_id FROM jobs WHERE id=?", job_id)
        if not found:
            return _error("no such job", 404)
        if not projects_mod.can_manage_job(sess, job_id):
            return _error("only the project's manager or an admin can resume a job", 403)
        if found[0]["project_id"] and not projects_mod.agents_status()["ok"]:
            return _error("the local AI is not ready", 503)
        if not _launch(job_id, 0, use_demo=demo):
            return _error("a job is already running", 409)
        return _reply({"ok": True})

    def job_assignees(request, body):
        sess = _session(request)
        job_id = request.path_params["job"]
        if not projects_mod.can_manage_job(sess, job_id):
            return _error("only the project's manager or an admin can assign juniors", 403)
        pid = _rows("SELECT project_id FROM jobs WHERE id=?", job_id)[0]["project_id"]
        who = body.get("assignees", [])
        problem = projects_mod.check_assignees(pid, who) if pid else \
            "only a project's jobs can be assigned"
        if problem:
            return _error(problem, 400)
        projects_mod.set_assignees(job_id, who, sess["username"])
        return _reply({"ok": True})

    def list_uploads(request, body):
        """List all uploaded documents for a job with their metadata."""
        job_id = request.path_params["job"]
        job_rows = _rows("SELECT id FROM jobs WHERE id=?", job_id)
        if not job_rows:
            return _error("no such job", 404)
        if not projects_mod.can_view_job(_session(request), job_id):
            return _error("you are not on this job", 403)
        rows = _rows(
            "SELECT vendor, payload, day FROM events"
            " WHERE job_id=? AND event_type='document_received' ORDER BY day",
            job_id)
        uploads = []
        for r in rows:
            try:
                p = json.loads(r["payload"])
                uploads.append({
                    "filename": p.get("doc_name", ""),
                    "vendor":   r["vendor"],
                    "day":      r["day"],
                    "size":     len(p.get("text", "")),
                })
            except Exception:
                pass
        return _reply({"uploads": uploads})

    # ── CHAT ─────────────────────────────────────────────────────────────────

    def chat(request, body):
        fields = {"message": "", "job_id": "", "image_b64": "", "filename": "image.png",
                  "audio_b64": "", "audio_fmt": "webm"}
        if any(not isinstance(body.get(k, d), str) for k, d in fields.items()):
            return _error("message fields must be text", 400)
        message   = body.get("message", "").strip()[:500]
        job_id    = body.get("job_id", "").strip()
        image_b64 = body.get("image_b64", "").strip()
        filename  = body.get("filename", "image.png").strip() or "image.png"
        audio_b64 = body.get("audio_b64", "").strip()
        audio_fmt = body.get("audio_fmt", "webm").strip().lstrip(".") or "webm"
        if job_id and not projects_mod.can_view_job(_session(request), job_id):
            return _error("you are not on this job", 403)

        # ── VOICE branch ──────────────────────────────────────────────────────
        if audio_b64:
            import base64 as _b64
            if len(audio_b64) > 20_000_000:
                return _error("audio too large (max 15 MB)", 400)
            try:
                audio_bytes = _b64.b64decode(audio_b64)
            except Exception:
                return _error("invalid base64 audio", 400)
            try:
                from overseer import llm as _llm
                transcript = _llm.transcribe_audio(audio_bytes, fmt=audio_fmt)
            except Exception as exc:
                return _error(f"Transcription failed: {exc}", 500)
            if not transcript:
                return _reply({"reply": "", "transcript": "", "action": "no_speech"})
            # Treat the transcript as a chat message
            body = dict(body, message=transcript, audio_b64="")
            message = transcript
            # Fall through to text/image handling below, but first return the
            # transcript so the frontend can display it as the user bubble.
            # We handle it inline: build the AI reply here.
            ctx   = _chat_context(job_id)
            quick = _smart_reply(transcript, ctx)
            if quick:
                return _reply({"reply": quick, "transcript": transcript, "action": "none"})
            prompt = (
                "You are Overseer, a procurement AI for Project Helix (500-bed hospital, Pune). "
                "Answer in 2-4 sentences using plain language. Base your answer only on the data provided.\n\n"
                f"Data: {json.dumps(ctx, default=str)[:2500]}\n\nQuestion: {transcript}\nAnswer:"
            )
            from overseer import llm as _llm
            try:
                reply = _llm.call_planner(prompt).strip() or (
                    "I found no specific information for that query.")
            except Exception as exc:
                reply = f"AI model unavailable ({exc})."
            return _reply({"reply": reply, "transcript": transcript, "action": "none"})

        # ── IMAGE branch ──────────────────────────────────────────────────────
        if image_b64:
            import base64 as _b64
            if len(image_b64) > 14_000_000:
                return _error("image too large (max 10 MB)", 400)
            ext = Path(filename).suffix.lower()
            if ext not in _ALLOWED_IMAGE_EXTENSIONS:
                return _error(f"unsupported image type: {ext or '(none)'}", 400)
            try:
                image_bytes = _b64.b64decode(image_b64)
            except Exception:
                return _error("invalid base64 data", 400)
            mime = _IMAGE_MIME.get(ext, "image/png")
            prompt = (
                "You are analyzing a document image for a procurement project.\n"
                + (f"User question: {message}\n" if message else "")
                + "Extract and describe: any visible text, vendor names, prices, dates, "
                "quantities, specifications, or key information. Be concise and factual."
            )
            try:
                from overseer import llm as _llm
                description = _llm.call_vision(image_bytes, prompt=prompt, mime_type=mime)
                reply = f"Image analysis of '{filename}':\n\n{description}"
            except Exception as exc:
                reply = (
                    f"Could not analyze image — vision model unavailable ({exc}). "
                    "Try saving the image as a PDF or text file and uploading it in the Upload tab."
                )
            return _reply({"reply": reply, "action": "none"})

        # ── TEXT branch ───────────────────────────────────────────────────────
        if not message:
            return _error("message required", 400)
        if _EMAIL_RE.search(message):
            ctx   = _chat_context(job_id)
            draft = _build_email_draft(message, ctx, job_id)
            preview = (
                "I've drafted an email for your review.\n\n"
                f"To: {draft['to_name']} ({draft['to_email'] or 'email not on file'})\n"
                f"Subject: {draft['subject']}\n\n"
                f"---\n{draft['body']}\n---\n\n"
                "Review the draft above. Click Send to dispatch it, or type a correction."
            )
            return _reply({"reply": preview, "action": "email_draft", "draft": draft})
        ctx   = _chat_context(job_id)
        quick = _smart_reply(message, ctx)
        if quick:
            return _reply({"reply": quick, "action": "none"})
        prompt = (
            "You are Overseer, a procurement AI for Project Helix (500-bed hospital, Pune). "
            "Answer in 2-4 sentences using plain language. Base your answer only on the data provided.\n\n"
            f"Data: {json.dumps(ctx, default=str)[:2500]}\n\nQuestion: {message}\nAnswer:"
        )
        from overseer import llm as _llm
        try:
            reply = _llm.call_planner(prompt).strip() or (
                "I found no specific information for that query. "
                "Try: 'show deadlines', 'what is pending?', 'show vendor facts'.")
        except Exception as exc:
            reply = (f"AI model unavailable ({exc}). "
                     "Try: 'show deadlines', 'what is pending?', or 'show vendor facts'.")
        return _reply({"reply": reply, "action": "none"})

    def send_chat_email(request, body):
        draft    = body.get("draft")
        job_id   = str(body.get("job_id") or "").strip()
        if job_id and not projects_mod.can_view_job(_session(request), job_id):
            return _error("you are not on this job", 403)
        if not isinstance(draft, dict):
            return _error("draft object required", 400)
        vendor = _load_vendor_db().get(str(draft.get("vendor_code") or ""))
        if not vendor or not vendor.get("email"):
            return _error("choose one of the project's vendors", 400)
        subject = str(draft.get("subject") or "").strip()[:200]
        message = str(draft.get("body") or "").strip()[:5000]
        if not subject or not message:
            return _error("subject and body required", 400)
        if not job_id or not _rows("SELECT 1 FROM jobs WHERE id=?", job_id):
            return _error("start or choose a job first", 404)
        ref = "chat-" + hashlib.sha256(json.dumps([subject, message]).encode()).hexdigest()[:16]
        result = propose(
            job_id, "send_email", vendor["email"], {"subject": subject, "message": message}, ref,
            review={"warnings": ["Written by the chat assistant from a typed request. "
                                 "Check the wording and the recipient before approving."]})
        if result["status"] == "needs_approval":
            conn = get_conn()
            with conn:
                conn.execute(
                    "INSERT INTO action_log (id, job_id, day, action, detail, created_at)"
                    " VALUES (?, ?, 0, 'chatbot_email', ?, ?)",
                    (str(uuid.uuid4()), job_id,
                     f"Draft to {vendor['email']} sent for approval: {subject}",
                     datetime.now(timezone.utc).isoformat()))
            conn.close()
        waiting = result["status"] == "needs_approval"
        return _reply({"ok": waiting, "waiting_for_approval": waiting, "detail": (
            "Sent to the Approvals tab. Nothing leaves until a person approves it."
            if waiting else result["answer"])})

    # ── STATIC / PAGE ─────────────────────────────────────────────────────────

    def font(name):
        async def endpoint(request):
            return FileResponse(ROOT / "overseer" / "fonts" / name, media_type="font/woff2",
                                headers={**SECURITY_HEADERS, "Cache-Control": "public, max-age=31536000"})
        return endpoint

    def page(name):
        async def endpoint(request):
            return FileResponse(WEB / name, headers=SECURITY_HEADERS)
        return endpoint

    # ── ROUTES ───────────────────────────────────────────────────────────────

    routes = [
        # Static
        Route("/",          page("index.html")),
        Route("/admin",     page("index.html")),
        Route("/setup",     setup_page),
        Route("/app.js",    page("app.js")),
        Route("/style.css", page("style.css")),
        Route("/fonts/archivo.woff2", font("archivo.woff2")),
        Route("/fonts/source-serif-4-italic.woff2", font("source-serif-4-italic.woff2")),

        # Auth
        Route("/api/login",  api(login,  public=True), methods=["POST"]),
        Route("/api/logout", api(logout),              methods=["POST"]),
        Route("/api/me",     api(me),                  methods=["GET"]),

        # Setup (public — user completes this before they can log in)
        Route("/api/setup", api(do_setup, public=True), methods=["POST"]),

        # Admin user management
        Route("/api/admin/users",        api(admin_list_users),   methods=["GET"]),
        Route("/api/admin/users",        api(admin_create_user),  methods=["POST"]),
        Route("/api/admin/users/{uid}",  api(admin_update_user),  methods=["PATCH"]),
        Route("/api/admin/users/{uid}",  api(admin_delete_user),  methods=["DELETE"]),
        Route("/api/users",              api(list_users_for_role), methods=["GET"]),
        Route("/api/admin/users/{uid}/reset-token",
              api(admin_reset_token), methods=["POST"]),

        # Projects
        Route("/api/projects",                          api(list_projects),       methods=["GET"]),
        Route("/api/projects",                          api(create_project),      methods=["POST"]),
        Route("/api/projects/{pid}",                    api(delete_project),      methods=["DELETE"]),
        Route("/api/projects/{pid}",                    api(edit_project),        methods=["PATCH"]),
        Route("/api/projects/{pid}/documents",          api(project_documents),   methods=["GET"]),
        Route("/api/projects/{pid}/documents",          project_upload,           methods=["POST"]),
        Route("/api/projects/{pid}/documents/{did}",    api(project_remove_document), methods=["DELETE"]),
        Route("/api/projects/{pid}/suggestions",        api(project_suggestions), methods=["GET"]),
        Route("/api/projects/{pid}/jobs",               api(start_project_job),   methods=["POST"]),
        Route("/api/projects/{pid}/brief",              api(project_brief),       methods=["POST"]),
        Route("/api/jobs/{job}/assignees",              api(job_assignees),       methods=["PATCH"]),
        Route("/api/jobs/{job}/resume",                 api(resume),              methods=["POST"]),
        Route("/api/agents",                            api(agents),              methods=["GET"]),
        Route("/api/projects/{pid}/members",            api(project_add_member),  methods=["POST"]),
        Route("/api/projects/{pid}/members/{uid}",      api(project_remove_member), methods=["DELETE"]),

        # Jobs
        Route("/api/jobs",           api(jobs),     methods=["GET"]),
        Route("/api/jobs",           api(start),    methods=["POST"]),
        Route("/api/jobs/{job}",     api(job_view), methods=["GET"]),
        Route("/api/jobs/{job}/stop",    api(stop),         methods=["POST"]),
        Route("/api/jobs/{job}/upload", upload,            methods=["POST"]),
        Route("/api/jobs/{job}/uploads", api(list_uploads), methods=["GET"]),

        # Approvals
        Route("/api/approvals/{approval}", api(decide), methods=["POST"]),

        # Chat  (image_b64 in body → vision branch; message only → text branch)
        Route("/api/chat",       api(chat),            methods=["POST"]),
        Route("/api/chat/email", api(send_chat_email), methods=["POST"]),
    ]

    return Starlette(routes=routes, middleware=[
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])])


def prepare_database(demo: bool = True) -> dict:
    """Create the tables, then the three accounts. Safe to repeat: existing users are kept.

    Demo mode keeps the documented <role>123 test passwords. Live mode never does:
    a password missing from the environment is generated. Returns the passwords used.
    """
    from overseer.auth import seed_demo_users
    init_db()
    credentials = {role: os.getenv(f"OVERSEER_{role.upper()}_PASSWORD")
                   or (role + "123" if demo else secrets.token_urlsafe(12))
                   for role in ("admin", "manager", "junior")}
    seed_demo_users(credentials)
    return credentials


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the Overseer app on this computer.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--live", action="store_true",
                        help="call the models instead of using saved replies")
    args = parser.parse_args(argv)
    password = os.getenv("OVERSEER_APP_PASSWORD") or secrets.token_urlsafe(9)

    if not args.live:
        os.environ.setdefault("OVERSEER_DEMO", "1")   # custom-job plans replay saved replies too
    from overseer.auth import get_user
    init_db()
    new = [role for role in ("admin", "manager", "junior") if not get_user(role)]
    credentials = prepare_database(demo=not args.live)
    if not args.live:
        print("Accounts: admin, manager, junior (passwords from .env, else <role>123: demo only)")
    for role in new:
        if args.live and not os.getenv(f"OVERSEER_{role.upper()}_PASSWORD"):
            print(f"Created {role} with password {credentials[role]}  (shown once; change it after sign-in)")

    print(f"Open      http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(password, demo=not args.live), host="127.0.0.1", port=args.port,
                log_level="warning")


if __name__ == "__main__":
    main()
