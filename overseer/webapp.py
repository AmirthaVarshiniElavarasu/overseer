"""
overseer/webapp.py — the Overseer app, served to this computer only.

    python -m overseer.webapp

Demo-level protection: one shared password, sessions kept in memory, no user
accounts. It listens on 127.0.0.1 and must not be exposed to a network.

Approving here still needs a person: their name, the word yes and the password.
No model, document or agent interface can reach this decision.
"""
import argparse
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from overseer.approvals import resolve
from overseer.clocks import live_warnings
from overseer.daily_loop import DAYS, AlreadyRunning, job_lock, process_document
from overseer.db import get_conn, init_db
from overseer.mailbox import Mailbox
from overseer.outbox import dispatch_pending
from overseer import reader
from overseer.status import daily_status

ROOT = Path(__file__).parent.parent
WEB = Path(__file__).parent / "web"
JOB_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,39}")
COOKIE = "overseer_session"
MAX_FAILURES = 5
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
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
    sessions, failures = set(), [0]
    runner = {"process": None, "job": None, "stopped": False}
    lock = threading.Lock()

    def password_ok(given) -> bool:
        return isinstance(given, str) and hmac.compare_digest(given.encode(), password.encode())

    def signed_in(request) -> bool:
        return request.cookies.get(COOKIE) in sessions

    def our_process_running() -> bool:
        return runner["process"] is not None and runner["process"].poll() is None

    def busy() -> bool:
        """Is any runner working on this database, ours or one from a terminal?"""
        if our_process_running():
            return True
        try:
            with job_lock():
                return False
        except AlreadyRunning:
            return True

    def api(handler, public=False):
        async def endpoint(request):
            body = {}
            if request.method == "POST":
                # A custom header cannot be sent cross-site without our permission.
                if request.headers.get("x-overseer") != "1":
                    return _error("request refused", 403)
                try:
                    body = await request.json()
                    assert isinstance(body, dict)
                except (ValueError, AssertionError):
                    return _error("expected a JSON object", 400)
            if not public and not signed_in(request):
                return _error("sign in first", 401)
            return handler(request, body)
        return endpoint

    def login(request, body):
        if failures[0] >= MAX_FAILURES:
            return _error("too many wrong passwords: restart the app", 429)
        if not password_ok(body.get("password")):
            failures[0] += 1
            return _error("wrong password", 401)
        failures[0] = 0
        token = secrets.token_urlsafe(32)
        sessions.add(token)
        response = _reply({"ok": True})
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
        return response

    def logout(request, body):
        sessions.discard(request.cookies.get(COOKIE))
        return _reply({"ok": True})

    def jobs(request, body):
        return _reply({"jobs": _rows(
            "SELECT id, status, created_at FROM jobs ORDER BY created_at DESC, id"),
            "mode": "demo (saved model replies)" if demo else "live models"})

    def start(request, body):
        name, pace = body.get("name"), body.get("pace", 1)
        if not isinstance(name, str) or not JOB_NAME.fullmatch(name):
            return _error("job name: letters, numbers, - and _ (up to 40)", 400)
        if not isinstance(pace, (int, float)) or not 0 <= pace <= 5:
            return _error("pace must be between 0 and 5 seconds", 400)
        with lock:
            if busy():
                return _error("a job is already running", 409)
            command = [sys.executable, "-m", "overseer.main", "--job", name,
                       "--seed", "42", "--pace", str(pace)] + (["--demo"] if demo else [])
            with open(_log_path(), "w") as log:
                runner.update(job=name, stopped=False, process=subprocess.Popen(
                    command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT))
        return _reply({"ok": True})

    def stop(request, body):
        """SIGKILL, on purpose: resuming afterwards is what the app has to prove."""
        with lock:
            if runner["job"] != request.path_params["job"] or not our_process_running():
                return _error("this job is not running here", 409)
            runner["process"].kill()
            runner["process"].wait(timeout=10)
            runner["stopped"] = True
        return _reply({"ok": True})

    def job_view(request, body):
        job_id = request.path_params["job"]
        day = request.query_params.get("day")
        if day is not None:
            if not day.isdigit() or not 1 <= int(day) <= DAYS:
                return _error(f"day must be 1 to {DAYS}", 400)
            day = int(day)
        job = _rows("SELECT id, status FROM jobs WHERE id=?", job_id)
        if runner["job"] == job_id and runner["process"] is not None:
            code = runner["process"].poll()
            running = code is None
            failed = code not in (None, 0) and not runner["stopped"]
        else:
            running, failed = False, False
        if not job:
            if running or failed:    # the runner has not created the job yet
                return _reply({"starting": running, "running": running,
                               "problem": _problem() if failed else None})
            return _error("no such job", 404)

        approvals = [{**a, "payload": json.loads(a["payload"])} for a in _rows(
            "SELECT id, action_type, description, payload, status, resolved_at FROM approvals"
            " WHERE job_id=? ORDER BY status!='pending', rowid", job_id)]
        for item in approvals:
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
        keys = {o["idempotency_key"] for o in sent}
        delivered = [k for k in Mailbox(_mailbox_path()).delivered_keys() if k in keys]
        done = _rows("SELECT COUNT(*) AS n FROM plan_steps WHERE job_id=?"
                     " AND step_number IS NOT NULL AND status='done'", job_id)[0]["n"]
        return _reply({
            "job": job[0], "running": running, "days_done": done, "days": DAYS,
            "stopped_by_you": runner["job"] == job_id and runner["stopped"],
            "problem": _problem() if failed else None,
            "status": daily_status(job_id, day),
            "approvals": approvals, "sent": sent,
            "integrity": {"delivered": len(delivered), "unique": len(set(delivered))},
            "facts": _rows("SELECT vendor, doc_name, field, value, source_text FROM facts"
                           " WHERE job_id=? ORDER BY vendor, doc_name, field, value", job_id),
            "log": _rows("SELECT day, action, detail, created_at FROM action_log WHERE job_id=?"
                         " ORDER BY created_at DESC, id DESC LIMIT 300", job_id),
        })

    def _problem() -> str:
        text = _log_path().read_text(errors="replace") if _log_path().exists() else ""
        return "\n".join(text.strip().splitlines()[-4:]) or "the runner stopped"

    def decide(request, body):
        decision, name = body.get("decision"), body.get("name")
        if decision not in ("approve", "reject") or body.get("confirm") != "yes":
            return _error("type yes to confirm", 400)
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            return _error("enter your name", 400)
        if not password_ok(body.get("password")):
            return _error("wrong password", 403)
        approval_id = request.path_params["approval"]
        found = _rows("SELECT job_id FROM approvals WHERE id=?", approval_id)
        if not found or not resolve(approval_id, decision == "approve",
                                    f"{name.strip()} (web app)"):
            return _error("this request is not pending", 409)
        sent_now = False
        if decision == "approve":
            try:
                with job_lock():
                    dispatch_pending(found[0]["job_id"], Mailbox(_mailbox_path()))
                sent_now = True
            except AlreadyRunning:
                pass    # the running job sends it
        return _reply({"ok": True, "sent_now": sent_now})

    _ALLOWED_EXTENSIONS = {".txt", ".pdf", ".docx"}

    async def upload(request):
        if request.headers.get("x-overseer") != "1":
            return _error("request refused", 403)
        if not signed_in(request):
            return _error("sign in first", 401)
        job_id = request.path_params["job"]
        vendor = request.headers.get("x-upload-vendor", "").strip()
        filename = request.headers.get("x-upload-filename", "").strip()
        if not vendor:
            return _error("X-Upload-Vendor header required", 400)
        if not filename:
            return _error("X-Upload-Filename header required", 400)
        ext = Path(filename).suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            return _error(f"unsupported file type: {ext or '(none)'}", 400)
        # Sanitise filename: strip path components
        filename = Path(filename).name
        job_rows = _rows("SELECT id FROM jobs WHERE id=?", job_id)
        if not job_rows:
            return _error("no such job", 404)

        body = await request.body()
        # Save to uploads/{job_id}/ — never touches the project_alpha test fixtures
        upload_dir = ROOT / "data" / "uploads" / job_id
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / filename
        dest.write_bytes(body)
        text = reader.read_text(dest)

        # Assign day = max existing day + 1 (or 1 for empty jobs)
        day_rows = _rows("SELECT MAX(day) AS d FROM events WHERE job_id=?", job_id)
        next_day = (day_rows[0]["d"] or 0) + 1
        event_id = f"{job_id}:upload:{filename}"

        conn = get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO events (id, job_id, day, event_type, vendor, payload)"
                " VALUES (?, ?, ?, 'document_received', ?, ?)",
                (event_id, job_id, next_day, vendor,
                 json.dumps({"doc_name": filename, "text": text})))
        conn.close()

        # Process immediately (Read + CheckFacts + Truth Recall)
        event = {"vendor": vendor, "doc_name": filename, "text": text}
        from overseer import llm as _llm
        if demo:
            import os
            os.environ.setdefault("OVERSEER_DEMO", "1")
        facts, conflicts = process_document(
            job_id, event,
            specialist=lambda p: _llm.call_specialist(p, json_mode=True),
            embed=_llm.embed, demo=demo)

        return _reply({"ok": True, "event_id": event_id, "day": next_day,
                       "facts": facts, "conflicts": conflicts})

    def page(name):
        async def endpoint(request):
            return FileResponse(WEB / name, headers=SECURITY_HEADERS)
        return endpoint

    routes = [
        Route("/", page("index.html")),
        Route("/app.js", page("app.js")),
        Route("/style.css", page("style.css")),
        Route("/api/login", api(login, public=True), methods=["POST"]),
        Route("/api/logout", api(logout), methods=["POST"]),
        Route("/api/jobs", api(jobs), methods=["GET"]),
        Route("/api/jobs", api(start), methods=["POST"]),
        Route("/api/jobs/{job}", api(job_view), methods=["GET"]),
        Route("/api/jobs/{job}/stop", api(stop), methods=["POST"]),
        Route("/api/jobs/{job}/upload", upload, methods=["POST"]),
        Route("/api/approvals/{approval}", api(decide), methods=["POST"]),
    ]
    return Starlette(routes=routes, middleware=[
        Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])])


def main(argv=None):
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the Overseer app on this computer.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--live", action="store_true",
                        help="call the models instead of using saved replies")
    args = parser.parse_args(argv)
    password = os.getenv("OVERSEER_APP_PASSWORD") or secrets.token_urlsafe(9)
    print(f"Open      http://127.0.0.1:{args.port}")
    if not os.getenv("OVERSEER_APP_PASSWORD"):
        print(f"Password  {password}   (new each start; set OVERSEER_APP_PASSWORD to fix it)")
    uvicorn.run(create_app(password, demo=not args.live), host="127.0.0.1", port=args.port,
                log_level="warning")


if __name__ == "__main__":
    main()
