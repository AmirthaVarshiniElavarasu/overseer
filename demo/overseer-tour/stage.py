"""
Prepare the demo video's state through the app's own API.

    python demo/overseer-tour/stage.py base   # fresh server -> users, project, documents
    python demo/overseer-tour/stage.py warm   # do the video's jobs once, so their model
                                              # replies are saved in demo_cache (Rule 10)

The playbook types the same names and text as below. If any of them change, the saved
replies no longer match and the video's jobs fall back to the slow live models.
"""
import json
import os
import sys
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
BASE = f"http://127.0.0.1:{os.getenv('DEMO_PORT', '7790')}"

PROJECT = "Project Alpha"
DESCRIPTION = "Two-hall data centre in Pune. Energization 1 June 2027."
DOCUMENTS = [  # (vendor, file) in upload order: the jobs read them in this order
    ("TEST-VENDOR-B", "submittal_B_switchgear.pdf"),
    ("TEST-VENDOR-D", "submittal_D_transformer.pdf"),
    ("TEST-VENDOR-A", "quote_A_cable.pdf"),
    ("TEST-VENDOR-E", "quote_E_genset.pdf"),
    ("TEST-VENDOR-C", "warranty_C_generator.pdf"),
    ("TEST-VENDOR-F", "email_F_reply.txt"),
]
SECOND_JUNIOR = ("priya", "priya1234")
WATCH_JOB = "alpha-watch"
CUSTOM_JOB = "alpha-question"
INSTRUCTION = ("Which vendors could miss the 1 June 2027 energization date? "
               "Draft emails asking them to confirm their delivery dates.")
ANSWER = "Use 1 June 2027 and list every vendor at risk."


class Client:
    def __init__(self, username, password):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.call("POST", "/api/login", {"username": username, "password": password})

    def call(self, method, path, body=None, raw=None, headers=None, timeout=900, ok=()):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(BASE + path, data=data, method=method, headers={
            "X-Overseer": "1", "Content-Type": "application/json", **(headers or {})})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in ok:
                return None
            sys.exit(f"{method} {path} -> {e.code}: {e.read().decode()[:300]}")


def project_id(c):
    return next(p["id"] for p in c.call("GET", "/api/projects")["projects"]
                if p["name"] == PROJECT)


def user_id(c, name):
    users = c.call("GET", "/api/users")
    users = users.get("users", users) if isinstance(users, dict) else users
    return next(u["id"] for u in users if u["username"] == name)


def wait_done(c, job):
    start = time.time()
    while True:
        try:
            view = c.call("GET", f"/api/jobs/{job}", timeout=60)
        except OSError as e:                 # a slow moment on the server: ask again
            print(f"  {job}: no answer ({e}), retrying", flush=True)
            continue
        status = (view.get("job") or {}).get("status")
        print(f"  {job}: {status}, day {view.get('days_done')} ({time.time() - start:.0f}s)",
              flush=True)
        if not view.get("running") and status in ("done", "failed"):
            return status
        time.sleep(20)


def base():
    from overseer.auth import create_user, get_user, setup_password
    manager_id = get_user("manager")["id"]
    _, token = create_user(SECOND_JUNIOR[0], "junior", manager_id, "demo-setup")
    ok, why = setup_password(token, SECOND_JUNIOR[1])
    assert ok, why

    c = Client("manager", "manager123")
    c.call("POST", "/api/projects", {"name": PROJECT, "description": DESCRIPTION})
    pid = project_id(c)
    for vendor, name in DOCUMENTS:
        c.call("POST", f"/api/projects/{pid}/documents",
               raw=(ROOT / "data" / "project_alpha" / name).read_bytes(),
               headers={"X-Upload-Vendor": vendor, "X-Upload-Filename": name,
                        "Content-Type": "application/octet-stream"})
    c.call("POST", f"/api/projects/{pid}/members", {"user_id": user_id(c, "junior")})
    print("base state ready:", pid)


def warm():
    c = Client("manager", "manager123")
    pid = project_id(c)
    juniors = [user_id(c, "junior"), user_id(c, SECOND_JUNIOR[0])]
    c.call("POST", f"/api/projects/{pid}/members", {"user_id": juniors[1]}, ok=(409,))

    # safe to rerun: a job that already exists is waited for, not started again
    c.call("POST", f"/api/projects/{pid}/jobs",
           {"name": WATCH_JOB, "job_type": "full_watch", "assignees": juniors}, ok=(409,))
    wait_done(c, WATCH_JOB)
    if c.call("GET", f"/api/jobs/{CUSTOM_JOB}", ok=(404,)):
        wait_done(c, CUSTOM_JOB)
        return

    t = time.time()
    brief = c.call("POST", f"/api/projects/{pid}/brief", {"instruction": INSTRUCTION})
    print(f"  brief in {time.time() - t:.0f}s:", json.dumps(brief)[:400], flush=True)
    answers = [ANSWER] + [""] * (len(brief.get("questions", [])) - 1)
    c.call("POST", f"/api/projects/{pid}/jobs",
           {"name": CUSTOM_JOB, "job_type": "custom", "brief_id": brief["brief_id"],
            "answers": answers, "assignees": juniors})
    wait_done(c, CUSTOM_JOB)


if __name__ == "__main__":
    {"base": base, "warm": warm}[sys.argv[1]]()
