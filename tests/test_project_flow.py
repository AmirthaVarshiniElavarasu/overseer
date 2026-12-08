"""
The project flow: a manager (or admin) creates a project, uploads its documents,
the agent suggests job types, the manager picks one and assigns juniors, and
the agents run the job. Juniors only view the jobs they are assigned to.
"""
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from overseer.approvals import pending_approvals, propose
from overseer.daily_loop import create_job, run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer import projects
from overseer.webapp import create_app
from tests.fakes import fake_embed, fake_planner, fake_specialist
from tests.test_hierarchy import _add_user, login_as

ROOT = Path(__file__).parent.parent
HEADERS = {"X-Overseer": "1"}

QUOTE_A = ("Quotation for LV cable supply.\n"
           "Delivery date: 1 June 2027\n"
           "Total price: INR 5,000,000\n"
           "Cable drums are manufactured by TEST-SUB-A at their plant.\n")
SUBMITTAL_B = ("Switchgear submittal.\n"
               "Lead time: 20 weeks from approved drawings.\n"
               "Breakers are manufactured by TEST-SUB-A under licence.\n"
               "Warranty: 24 months from energization.\n")


# ── FIXTURES ──────────────────────────────────────────────────────────────────

@pytest.fixture
def team(temp_state):
    db = str(temp_state / "overseer.db")
    admin = _add_user(db, "alice", "admin", "adminpass")
    bob = _add_user(db, "bob", "manager", "mgrpass", reports_to=admin)
    dan = _add_user(db, "dan", "manager", "danpass", reports_to=admin)
    charlie = _add_user(db, "charlie", "junior", "junpass", reports_to=bob)
    erin = _add_user(db, "erin", "junior", "erinpass", reports_to=bob)
    return {"alice": admin, "bob": bob, "dan": dan, "charlie": charlie, "erin": erin}


PASSWORDS = {"alice": "adminpass", "bob": "mgrpass", "dan": "danpass",
             "charlie": "junpass", "erin": "erinpass"}


@pytest.fixture
def app(team, temp_state, monkeypatch):
    monkeypatch.setenv("OVERSEER_MAILBOX", str(temp_state / "mail.db"))
    monkeypatch.setattr(projects, "agents_status",
                        lambda: {"ok": True, "missing": [], "models": []})
    return create_app("unused-shared-password")


@pytest.fixture
def launched(monkeypatch):
    """Record runner launches instead of starting a process."""
    made = []

    class FakeProcess:
        def __init__(self, command, **kwargs):
            self.command, self.code = command, None
            made.append(self)

        def poll(self):
            return self.code

        def kill(self):
            self.code = -9

        def wait(self, timeout=None):
            return self.code

    monkeypatch.setattr("subprocess.Popen", FakeProcess)
    return made


def client_for(app, user):
    c = TestClient(app, base_url="http://127.0.0.1")
    assert login_as(c, user, PASSWORDS[user]).status_code == 200
    return c


def new_project(c, name="Alpha", **extra):
    r = c.post("/api/projects", json={"name": name, "description": "test", **extra},
               headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def upload(c, pid, vendor, filename, content, content_type="text/plain"):
    return c.post(f"/api/projects/{pid}/documents",
                  content=content.encode() if isinstance(content, str) else content,
                  headers={**HEADERS, "X-Upload-Vendor": vendor,
                           "X-Upload-Filename": filename, "Content-Type": content_type})


def add_member(c, pid, uid):
    return c.post(f"/api/projects/{pid}/members", json={"user_id": uid}, headers=HEADERS)


def project_with_docs(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    assert upload(bob, pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A).status_code == 200
    assert upload(bob, pid, "TEST-VENDOR-B", "submittal_B.txt", SUBMITTAL_B).status_code == 200
    for junior in ("charlie", "erin"):
        assert add_member(bob, pid, team[junior]).status_code == 200
    return bob, pid


def start_job(c, pid, name="job-1", job_type="document_check", assignees=()):
    return c.post(f"/api/projects/{pid}/jobs",
                  json={"name": name, "job_type": job_type, "assignees": list(assignees)},
                  headers=HEADERS)


# ── PROJECTS ──────────────────────────────────────────────────────────────────

def test_managers_and_admins_create_projects_juniors_cannot(app, team):
    assert new_project(client_for(app, "bob"))
    assert new_project(client_for(app, "alice"), name="Beta")
    r = client_for(app, "charlie").post("/api/projects", json={"name": "x"}, headers=HEADERS)
    assert r.status_code == 403


def test_admin_can_give_a_project_to_a_manager(app, team):
    pid = new_project(client_for(app, "alice"), manager="dan")
    dan = client_for(app, "dan")
    assert [p["id"] for p in dan.get("/api/projects").json()["projects"]] == [pid]
    assert upload(dan, pid, "TEST-VENDOR-A", "q.txt", QUOTE_A).status_code == 200
    r = client_for(app, "alice").post("/api/projects", json={"name": "y", "manager": "charlie"},
                                      headers=HEADERS)
    assert r.status_code == 400


def test_only_the_projects_manager_or_an_admin_edits_it(app, team):
    pid = new_project(client_for(app, "bob"))
    edit = lambda c: c.patch(f"/api/projects/{pid}", json={"name": "Renamed"}, headers=HEADERS)
    assert edit(client_for(app, "dan")).status_code == 403
    assert edit(client_for(app, "charlie")).status_code == 403
    assert edit(client_for(app, "bob")).status_code == 200
    r = client_for(app, "alice").patch(f"/api/projects/{pid}", json={"description": "by admin"},
                                       headers=HEADERS)
    assert r.status_code == 200
    project = client_for(app, "bob").get("/api/projects").json()["projects"][0]
    assert (project["name"], project["description"]) == ("Renamed", "by admin")


def test_managers_see_only_their_projects(app, team):
    new_project(client_for(app, "bob"))
    assert client_for(app, "dan").get("/api/projects").json()["projects"] == []
    assert len(client_for(app, "alice").get("/api/projects").json()["projects"]) == 1


# ── DOCUMENTS ─────────────────────────────────────────────────────────────────

def test_project_manager_uploads_documents_and_the_text_is_read(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    r = upload(bob, pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A)
    assert r.status_code == 200 and r.json()["chars"] == len(QUOTE_A)
    docs = bob.get(f"/api/projects/{pid}/documents").json()["documents"]
    assert [(d["vendor"], d["doc_name"], d["uploaded_by"]) for d in docs] == [
        ("TEST-VENDOR-A", "quote_A.txt", "bob")]
    assert "text" not in docs[0]   # the list does not carry whole documents


def test_re_uploading_a_file_replaces_it(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    upload(bob, pid, "TEST-VENDOR-A", "quote_A.txt", "old text")
    upload(bob, pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A)
    docs = bob.get(f"/api/projects/{pid}/documents").json()["documents"]
    assert len(docs) == 1 and docs[0]["chars"] == len(QUOTE_A)


@pytest.mark.parametrize("user", ["charlie", "dan"])
def test_others_cannot_upload_to_a_project(app, team, user):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    add_member(bob, pid, team["charlie"])
    r = upload(client_for(app, user), pid, "TEST-VENDOR-A", "q.txt", QUOTE_A)
    assert r.status_code == 403


@pytest.mark.parametrize("vendor,filename,content,code", [
    ("TEST-VENDOR-A", "q.exe", "x", 400),
    ("TEST-VENDOR-A", "q.txt", "", 400),
    ("TEST-VENDOR-A", "q.pdf", "not a pdf", 400),
    ("", "q.txt", "text", 400),
    ("Real Company Ltd", "q.txt", "text", 400),    # Rule 8: only listed test vendors
])
def test_bad_uploads_are_refused(app, team, vendor, filename, content, code):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    assert upload(bob, pid, vendor, filename, content).status_code == code
    assert bob.get(f"/api/projects/{pid}/documents").json()["documents"] == []


def test_upload_file_name_cannot_escape(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    assert upload(bob, pid, "TEST-VENDOR-A", "../../evil.txt", QUOTE_A).status_code == 200
    doc = bob.get(f"/api/projects/{pid}/documents").json()["documents"][0]
    assert doc["doc_name"] == "evil.txt"


def test_project_manager_can_remove_a_document(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    upload(bob, pid, "TEST-VENDOR-A", "q.txt", QUOTE_A)
    did = bob.get(f"/api/projects/{pid}/documents").json()["documents"][0]["id"]
    assert client_for(app, "dan").delete(f"/api/projects/{pid}/documents/{did}",
                                         headers=HEADERS).status_code == 403
    assert bob.delete(f"/api/projects/{pid}/documents/{did}", headers=HEADERS).status_code == 200
    assert bob.get(f"/api/projects/{pid}/documents").json()["documents"] == []


# ── SUGGESTIONS ───────────────────────────────────────────────────────────────

def test_agent_suggests_job_types_from_the_documents(app, team):
    bob, pid = project_with_docs(app, team)
    data = bob.get(f"/api/projects/{pid}/suggestions").json()
    kinds = {s["job_type"]: s for s in data["suggestions"]}
    assert set(kinds) == set(projects.JOB_TYPES)
    # both vendors name TEST-SUB-A, so the shared-supplier check applies
    assert kinds["supplier_risk"]["applies"]
    assert "TEST-SUB-A" in kinds["supplier_risk"]["reason"]
    assert kinds["delivery_forecast"]["applies"]
    assert sum(s["recommended"] for s in data["suggestions"]) == 1
    assert data["question"]


def test_no_documents_no_suggestions(app, team):
    bob = client_for(app, "bob")
    pid = new_project(bob)
    data = bob.get(f"/api/projects/{pid}/suggestions").json()
    assert not any(s["applies"] for s in data["suggestions"])
    assert "upload" in data["question"].lower()


def test_a_single_vendor_naming_a_sub_supplier_is_not_a_shared_risk():
    docs = [{"vendor": "TEST-VENDOR-A", "doc_name": "a.txt", "text": QUOTE_A}]
    kinds = {s["job_type"]: s for s in projects.suggest(docs)["suggestions"]}
    assert not kinds["supplier_risk"]["applies"]


# ── JOBS ──────────────────────────────────────────────────────────────────────

def test_manager_starts_a_job_assigned_to_juniors_and_the_agents_run_it(app, team, launched):
    bob, pid = project_with_docs(app, team)
    r = start_job(bob, pid, job_type="supplier_risk",
                  assignees=[team["charlie"], team["erin"]])
    assert r.status_code == 200, r.text
    command = launched[0].command
    # the app is in demo mode: saved replies are replayed, a miss calls the live models
    assert command[1:3] == ["-m", "overseer.main"] and "--demo" in command
    assert command[command.index("--job") + 1] == "job-1"
    conn = get_conn()
    job = conn.execute("SELECT * FROM jobs WHERE id='job-1'").fetchone()
    events = conn.execute("SELECT day, vendor FROM events WHERE job_id='job-1'"
                          " ORDER BY day").fetchall()
    who = {r[0] for r in conn.execute("SELECT user_id FROM job_assignees WHERE job_id='job-1'")}
    conn.close()
    assert (job["project_id"], job["job_type"], job["created_by"]) == (pid, "supplier_risk", "bob")
    assert [(e["day"], e["vendor"]) for e in events] == [(1, "TEST-VENDOR-A"), (2, "TEST-VENDOR-B")]
    assert who == {team["charlie"], team["erin"]}


def test_job_needs_documents_a_known_type_and_juniors_from_the_project(app, team, launched):
    bob = client_for(app, "bob")
    empty = new_project(bob, name="Empty")
    assert start_job(bob, empty).status_code == 400            # no documents yet
    bob, pid = project_with_docs(app, team)
    assert start_job(bob, pid, job_type="delete_everything").status_code == 400
    assert start_job(bob, pid, assignees=[team["dan"]]).status_code == 400     # a manager
    assert start_job(bob, pid, assignees=["no-such-user"]).status_code == 400
    assert start_job(bob, pid, name="../x").status_code == 400
    assert launched == []


def test_only_the_projects_manager_or_an_admin_starts_jobs(app, team, launched):
    bob, pid = project_with_docs(app, team)
    assert start_job(client_for(app, "charlie"), pid).status_code == 403
    assert start_job(client_for(app, "dan"), pid).status_code == 403
    assert start_job(client_for(app, "alice"), pid, name="by-admin").status_code == 200


def test_job_does_not_start_when_the_local_ai_is_down(app, team, launched, monkeypatch):
    bob, pid = project_with_docs(app, team)
    monkeypatch.setattr(projects, "agents_status",
                        lambda: {"ok": False, "missing": ["qwen2.5:14b"], "models": []})
    r = start_job(bob, pid)
    assert r.status_code == 503 and "qwen2.5:14b" in r.json()["error"]
    assert launched == []


def test_agents_status_is_visible_to_signed_in_users(app, team):
    assert TestClient(app, base_url="http://127.0.0.1").get("/api/agents").status_code == 401
    assert client_for(app, "charlie").get("/api/agents").json()["ok"] is True


def test_juniors_see_only_the_jobs_assigned_to_them(app, team, launched):
    bob, pid = project_with_docs(app, team)
    start_job(bob, pid, name="for-charlie", assignees=[team["charlie"]])
    launched[0].code = 0     # finished, so the next can start
    start_job(bob, pid, name="for-erin", assignees=[team["erin"]])
    charlie = client_for(app, "charlie")
    assert [j["id"] for j in charlie.get("/api/jobs").json()["jobs"]] == ["for-charlie"]
    assert charlie.get("/api/jobs/for-charlie").status_code == 200
    assert charlie.get("/api/jobs/for-erin").status_code == 403
    assert client_for(app, "dan").get("/api/jobs/for-charlie").status_code == 403
    assert client_for(app, "dan").get("/api/jobs").json()["jobs"] == []
    assert {j["id"] for j in bob.get("/api/jobs").json()["jobs"]} == {"for-charlie", "for-erin"}


def test_juniors_cannot_stop_jobs_or_change_assignees(app, team, launched):
    bob, pid = project_with_docs(app, team)
    start_job(bob, pid, assignees=[team["charlie"]])
    charlie = client_for(app, "charlie")
    assert charlie.post("/api/jobs/job-1/stop", json={}, headers=HEADERS).status_code == 403
    r = charlie.patch("/api/jobs/job-1/assignees", json={"assignees": []}, headers=HEADERS)
    assert r.status_code == 403


def test_manager_reassigns_juniors(app, team, launched):
    bob, pid = project_with_docs(app, team)
    start_job(bob, pid, assignees=[team["charlie"]])
    r = bob.patch("/api/jobs/job-1/assignees", json={"assignees": [team["erin"]]},
                  headers=HEADERS)
    assert r.status_code == 200
    assert client_for(app, "erin").get("/api/jobs/job-1").status_code == 200
    assert client_for(app, "charlie").get("/api/jobs/job-1").status_code == 403
    r = bob.patch("/api/jobs/job-1/assignees", json={"assignees": [team["dan"]]}, headers=HEADERS)
    assert r.status_code == 400


def test_approvals_belong_to_the_projects_manager_and_admins(app, team, launched):
    bob, pid = project_with_docs(app, team)
    start_job(bob, pid, job_type="full_watch", assignees=[team["charlie"]])
    for n, who in enumerate(["dan", "charlie", "bob"]):
        propose("job-1", "send_po", "contact@vendor-a.invalid", {"amount": n}, f"po-{n}")
    ids = [a["id"] for a in pending_approvals("job-1")]

    def decide(user, approval_id):
        return client_for(app, user).post(
            f"/api/approvals/{approval_id}", headers=HEADERS,
            json={"decision": "reject", "name": user, "confirm": "yes",
                  "password": PASSWORDS[user]})

    assert decide("dan", ids[0]).status_code == 403
    assert decide("charlie", ids[0]).status_code == 403
    assert decide("bob", ids[0]).status_code == 200
    assert decide("alice", ids[1]).status_code == 200


# ── THE RUNNER ────────────────────────────────────────────────────────────────

def run_project_job(team, temp_state, job_type):
    pid = projects.create_project("P", "", "bob", "bob")
    projects.add_document(pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A, "bob")
    projects.add_document(pid, "TEST-VENDOR-B", "submittal_B.txt", SUBMITTAL_B, "bob")
    projects.create_job_for_project(pid, "run-1", job_type, [], "bob")
    run_job("run-1", fake_planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    conn = get_conn()
    log = [r["action"] for r in conn.execute(
        "SELECT action FROM action_log WHERE job_id='run-1'")]
    facts = conn.execute("SELECT COUNT(*) FROM facts WHERE job_id='run-1'").fetchone()[0]
    status = conn.execute("SELECT status FROM jobs WHERE id='run-1'").fetchone()[0]
    conn.close()
    return log, facts, status


def test_document_check_reads_and_checks_facts_and_proposes_nothing(team, temp_state):
    log, facts, status = run_project_job(team, temp_state, "document_check")
    assert status == "done" and facts > 0
    assert pending_approvals("run-1") == []
    assert not {"forecast", "proposal", "clock", "shared_supplier"} & set(log)


def test_supplier_risk_maps_the_chain_but_sends_nothing(team, temp_state):
    log, facts, _ = run_project_job(team, temp_state, "supplier_risk")
    assert "xray" in log          # both vendors name TEST-SUB-A
    assert pending_approvals("run-1") == []
    assert not {"forecast", "proposal", "clock"} & set(log)
    conn = get_conn()
    queued = conn.execute("SELECT COUNT(*) FROM outbox WHERE job_id='run-1'").fetchone()[0]
    conn.close()
    assert queued == 0            # flags the risk; asking vendors is the full watch's job


def test_full_watch_runs_every_step(team, temp_state):
    log, facts, _ = run_project_job(team, temp_state, "full_watch")
    assert "proposal" in log and "forecast" in log
    assert pending_approvals("run-1")      # the fake planner proposes a PO: it waits for a human


def test_the_demo_scenario_is_never_added_to_a_project_job(team, temp_state):
    pid = projects.create_project("P", "", "bob", "bob")
    projects.add_document(pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A, "bob")
    projects.create_job_for_project(pid, "run-2", "document_check", [], "bob")
    create_job("run-2", seed=42, load_scenario=True)    # what `main --demo` does
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM events WHERE job_id='run-2'").fetchone()[0]
    conn.close()
    assert n == 1


# ── THE PAGE ──────────────────────────────────────────────────────────────────

def test_the_page_script_only_calls_functions_it_defines():
    """A call to a missing function at start-up stops the whole page from loading."""
    script = (ROOT / "overseer" / "web" / "app.js").read_text(encoding="utf-8")
    boot = script[script.rindex("// ── BOOT"):]
    defined = set(re.findall(r"function\s+(\w+)\s*\(", script))
    for name in re.findall(r"^(\w+)\(\);", boot, re.M):
        assert name in defined, name


def test_a_live_app_runs_project_jobs_without_saved_replies(team, temp_state, monkeypatch, launched):
    monkeypatch.setenv("OVERSEER_MAILBOX", str(temp_state / "mail.db"))
    monkeypatch.setattr(projects, "agents_status",
                        lambda: {"ok": True, "missing": [], "models": []})
    live = create_app("unused-shared-password", demo=False)
    bob, pid = project_with_docs(live, team)
    assert start_job(bob, pid).status_code == 200
    assert "--demo" not in launched[0].command
    assert bob.post("/api/jobs/job-1/stop", json={}, headers=HEADERS).status_code == 200
    assert bob.post("/api/jobs/job-1/resume", json={}, headers=HEADERS).status_code == 200
    assert "--demo" not in launched[-1].command


def test_a_killed_project_job_resumes_in_the_apps_mode_and_only_for_its_manager(app, team, launched):
    bob, pid = project_with_docs(app, team)
    start_job(bob, pid, assignees=[team["charlie"]])
    assert bob.post("/api/jobs/job-1/stop", json={}, headers=HEADERS).status_code == 200
    charlie = client_for(app, "charlie")
    assert charlie.post("/api/jobs/job-1/resume", json={}, headers=HEADERS).status_code == 403
    assert bob.post("/api/jobs/job-1/resume", json={}, headers=HEADERS).status_code == 200
    assert "--demo" in launched[-1].command and len(launched) == 2
    assert bob.post("/api/jobs/job-1/resume", json={}, headers=HEADERS).status_code == 409
    assert bob.post("/api/jobs/nope/resume", json={}, headers=HEADERS).status_code == 404


def test_synthetic_sub_suppliers_are_read_as_facts():
    """Rule 8 names (TEST-SUB-A..) must be readable, or X-Ray only sees the Helix names."""
    from overseer.specialists import parse_reply
    import json as _json
    doc = {"vendor": "TEST-VENDOR-B", "doc_name": "submittal_B.txt", "text": SUBMITTAL_B}
    reply = _json.dumps({"facts": [{"field": "sub_supplier",
                                    "source_text": "Breakers are manufactured by TEST-SUB-A under licence."}]})
    facts = parse_reply(reply, doc)["facts"]
    assert [(f["field"], f["value"]) for f in facts] == [("sub_supplier", "TEST-SUB-A")]
