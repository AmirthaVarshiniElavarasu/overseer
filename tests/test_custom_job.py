"""
Custom jobs: the manager writes any instruction. The agent plans it, may ask a few
questions (answers optional), runs the checks it needs and writes a report whose
every point quotes the documents. Requested actions still wait for a human.
"""
import json

import pytest

from overseer import projects
from overseer.approvals import pending_approvals
from overseer.daily_loop import run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.planner import build_prompt
from tests.fakes import fake_embed, fake_planner, fake_specialist
from tests.test_project_flow import (HEADERS, QUOTE_A, SUBMITTAL_B, app, client_for, launched,
                                     project_with_docs, team)

INSTRUCTION = "Which vendors could deliver late? Email them to confirm their dates."


def fake_brief(prompt):
    return json.dumps({"summary": "Check delivery dates and ask late vendors to confirm.",
                       "steps": ["forecast", "plan", "teleport"],
                       "questions": ["Which energization date should I use?", "", 7, "x" * 500]})


@pytest.fixture
def brief_planner(monkeypatch):
    calls = []
    monkeypatch.setattr(projects, "ask_planner", lambda p: calls.append(p) or fake_brief(p))
    return calls


def make_brief(c, pid, instruction=INSTRUCTION):
    return c.post(f"/api/projects/{pid}/brief", json={"instruction": instruction},
                  headers=HEADERS)


# ── THE BRIEF ─────────────────────────────────────────────────────────────────

def test_the_agent_plans_any_instruction_and_python_checks_the_plan(app, team, brief_planner):
    bob, pid = project_with_docs(app, team)
    r = make_brief(bob, pid)
    assert r.status_code == 200, r.text
    brief = r.json()
    assert brief["brief_id"] and brief["summary"]
    assert {"read", "facts", "report", "forecast", "plan"} <= set(brief["steps"])
    assert "teleport" not in brief["steps"]                              # not a real step
    assert brief["questions"] == ["Which energization date should I use?"]   # junk dropped
    # the documents went to the model as data, with the instruction
    assert INSTRUCTION in brief_planner[0] and "quote_A.txt" in brief_planner[0]


def test_the_plan_still_comes_when_the_model_is_down(app, team, monkeypatch):
    def down(prompt):
        raise ConnectionError("ollama is not running")
    monkeypatch.setattr(projects, "ask_planner", down)
    bob, pid = project_with_docs(app, team)
    brief = make_brief(bob, pid, "Find suppliers shared by vendors and check warranty deadlines").json()
    assert {"chain", "clocks"} <= set(brief["steps"])
    assert brief["questions"] == [] and "rules" in brief["planned_by"]


def test_the_plan_still_comes_when_the_model_talks_nonsense(app, team, monkeypatch):
    monkeypatch.setattr(projects, "ask_planner", lambda p: "Sure! I'd love to help.")
    bob, pid = project_with_docs(app, team)
    brief = make_brief(bob, pid, "Chase vendors who are late").json()
    assert {"forecast", "plan"} <= set(brief["steps"])


@pytest.mark.parametrize("instruction", ["", "   ", "x" * 2001, 5])
def test_an_empty_or_huge_instruction_is_refused(app, team, brief_planner, instruction):
    bob, pid = project_with_docs(app, team)
    assert make_brief(bob, pid, instruction).status_code == 400


@pytest.mark.parametrize("user", ["charlie", "dan"])
def test_only_the_projects_manager_or_admin_gives_custom_jobs(app, team, brief_planner, user):
    bob, pid = project_with_docs(app, team)
    assert make_brief(client_for(app, user), pid).status_code == 403


# ── STARTING IT ───────────────────────────────────────────────────────────────

def start_custom(c, pid, brief_id, answers=(), name="custom-1", assignees=()):
    return c.post(f"/api/projects/{pid}/jobs", headers=HEADERS,
                  json={"name": name, "job_type": "custom", "brief_id": brief_id,
                        "answers": list(answers), "assignees": list(assignees)})


def test_a_custom_job_runs_with_or_without_answers(app, team, brief_planner, launched):
    bob, pid = project_with_docs(app, team)
    brief_id = make_brief(bob, pid).json()["brief_id"]
    r = start_custom(bob, pid, brief_id, answers=["Use 1 June 2027"], assignees=[team["charlie"]])
    assert r.status_code == 200, r.text
    assert "--demo" in launched[0].command     # the app's mode
    launched[0].code = 0
    assert start_custom(bob, pid, brief_id, name="custom-2").status_code == 200   # no answers
    conn = get_conn()
    row = conn.execute("SELECT job_type, instruction, brief FROM jobs WHERE id='custom-1'").fetchone()
    conn.close()
    assert row["job_type"] == "custom" and row["instruction"] == INSTRUCTION
    assert json.loads(row["brief"])["answers"] == ["Use 1 June 2027"]
    assert projects.job_steps("custom-1") >= {"read", "facts", "forecast", "plan", "report"}


def test_a_brief_belongs_to_its_project(app, team, brief_planner, launched):
    bob, pid = project_with_docs(app, team)
    brief_id = make_brief(bob, pid).json()["brief_id"]
    other = bob.post("/api/projects", json={"name": "Other"}, headers=HEADERS).json()["id"]
    assert start_custom(bob, other, brief_id).status_code == 400
    assert start_custom(bob, pid, "no-such-brief").status_code == 400
    assert start_custom(bob, pid, brief_id, answers=[1, 2]).status_code == 400
    assert start_custom(bob, pid, brief_id, answers=["a"] * 4).status_code == 400
    assert launched == []


# ── RUNNING IT ────────────────────────────────────────────────────────────────

def report_planner(prompt):
    """Plans like the fake planner; for the report, cites one real and one invented quote."""
    if "<instruction>" in prompt and "REPORT" in prompt:
        return json.dumps({
            "answer": "TEST-VENDOR-B has a long lead time; TEST-VENDOR-A delivers on 1 June 2027.",
            "points": [
                {"text": "A delivers on 1 June 2027", "doc_name": "quote_A.txt",
                 "quote": "Delivery date: 1 June 2027"},
                {"text": "B will be 10 weeks late", "doc_name": "submittal_B.txt",
                 "quote": "We will be 10 weeks late."},
            ],
            "assumptions": ["Energization stays on 1 June 2027."]})
    return fake_planner(prompt)


def run_custom(temp_state, instruction, steps, planner=report_planner):
    pid = projects.create_project("P", "", "bob", "bob")
    projects.add_document(pid, "TEST-VENDOR-A", "quote_A.txt", QUOTE_A, "bob")
    projects.add_document(pid, "TEST-VENDOR-B", "submittal_B.txt", SUBMITTAL_B, "bob")
    brief = {"summary": "s", "steps": sorted(steps), "questions": [], "answers": []}
    projects.create_job_for_project(pid, "c-1", "custom", [], "bob",
                                    instruction=instruction, brief=brief)
    run_job("c-1", planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    return projects.job_report("c-1")


def test_the_report_keeps_only_points_the_documents_back(team, temp_state):
    report = run_custom(temp_state, INSTRUCTION, {"read", "facts", "forecast", "report"})
    assert report["status"] == "flag" and report["needs_human"] is True
    assert [p["quote"] for p in report["points"]] == ["Delivery date: 1 June 2027"]
    assert [p["quote"] for p in report["unverified"]] == ["We will be 10 weeks late."]
    assert report["assumptions"] == ["Energization stays on 1 June 2027."]
    assert report["sources"] == ["quote_A.txt"]
    for key in ("answer", "status", "confidence", "needs_human", "sources", "next_actions"):
        assert key in report                                            # Rule 11


def test_actions_the_instruction_asks_for_wait_for_a_human(team, temp_state):
    run_custom(temp_state, INSTRUCTION, {"read", "facts", "plan", "report"})
    assert pending_approvals("c-1")          # the PO the planner proposed waits


def test_without_the_plan_step_nothing_is_proposed(team, temp_state):
    run_custom(temp_state, "Summarise the prices", {"read", "facts", "report"})
    assert pending_approvals("c-1") == []


def test_the_planner_hears_the_managers_instruction(team, temp_state):
    prompts = []
    run_custom(temp_state, INSTRUCTION, {"read", "facts", "plan", "report"},
               planner=lambda p: prompts.append(p) or report_planner(p))
    daily = [p for p in prompts if "REPORT" not in p]
    assert daily and all(INSTRUCTION in p for p in daily)


def test_standard_jobs_keep_the_same_planner_prompt():
    """Demo replies are cached by prompt hash: the default prompt must not change."""
    events = [{"vendor": "TEST-VENDOR-A", "doc_name": "q.txt", "text": "Delivery: 1 June"}]
    assert build_prompt(3, events) == build_prompt(3, events, instruction=None)
    assert "<instruction>" not in build_prompt(3, events)


def test_a_failed_report_is_recorded_and_the_job_still_finishes(team, temp_state):
    def broken(prompt):
        if "REPORT" in prompt:
            raise ConnectionError("model went away")
        return fake_planner(prompt)
    report = run_custom(temp_state, INSTRUCTION, {"read", "facts", "report"}, planner=broken)
    assert report["status"] == "cannot_match" and "model went away" in report["answer"]
    conn = get_conn()
    assert conn.execute("SELECT status FROM jobs WHERE id='c-1'").fetchone()[0] == "done"
    conn.close()


def test_the_report_is_written_once_even_when_resumed(team, temp_state):
    calls = []
    def counting(prompt):
        if "REPORT" in prompt:
            calls.append(1)
        return report_planner(prompt)
    run_custom(temp_state, INSTRUCTION, {"read", "facts", "report"}, planner=counting)
    run_job("c-1", counting, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    assert len(calls) == 1


def test_the_job_page_shows_the_instruction_and_report(app, team, temp_state):
    report = run_custom(temp_state, INSTRUCTION, {"read", "facts", "report"})
    bob = client_for(app, "bob")
    # bob created the project through run_custom's create_project, so he manages it
    view = bob.get("/api/jobs/c-1").json()
    assert view["job"]["instruction"] == INSTRUCTION
    assert view["report"]["points"] == report["points"]
