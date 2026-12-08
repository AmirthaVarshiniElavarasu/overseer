"""Regression tests for issues 1 to 5 in issue.md."""
import json
from datetime import date

from overseer import approve, daily_loop
from overseer.approvals import pending_approvals, resolve
from overseer.clocks import compute_clocks, live_warnings, warranty_clocks
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.status import daily_status, render
from tests.fakes import fake_embed, fake_planner, fake_specialist


def run(temp_state, job="job-i"):
    daily_loop.create_job(job, seed=42, load_scenario=True)
    daily_loop.run_job(job, fake_planner, fake_specialist, fake_embed,
                       Mailbox(temp_state / "m.db"))
    return job


def sql(query, *args):
    conn = get_conn()
    with conn:
        rows = [dict(r) for r in conn.execute(query, args)]
    conn.close()
    return rows


def move(job, day, energization):
    sql("INSERT OR IGNORE INTO events (id, job_id, day, event_type, vendor, payload)"
        " VALUES (?, ?, ?, 'energization_changed', 'PROJECT', ?)",
        f"{job}:move:{day}:{energization}", job, day, json.dumps({"energization": energization}))
    return daily_loop._watch_clocks(job, day)


def notices(status="pending"):
    return [json.loads(r["payload"])["ref"] for r in sql(
        "SELECT payload FROM approvals WHERE action_type='send_notice' AND status=? ORDER BY rowid",
        status)]


def test_1_the_later_document_wins_whatever_its_id(temp_state):
    job = run(temp_state)
    sql("INSERT INTO events (id, job_id, day, event_type, vendor, payload)"
        " VALUES ('n', ?, 20, 'document_received', 'TEST-VENDOR-C', ?)",
        job, json.dumps({"doc_name": "new.txt", "text": "x"}))
    for fact_id in ("0000", "zzzz"):
        sql("DELETE FROM facts WHERE doc_name='new.txt'")
        sql("INSERT INTO facts (id, job_id, vendor, doc_name, field, value, source_text) VALUES"
            " (?, ?, 'TEST-VENDOR-C', 'new.txt', 'site_delivery_date', '2027-03-01', 's')",
            fact_id, job)
        limit = [c for c in compute_clocks(job, 21) if c["name"] == "storage_limit"]
        assert limit[0]["due_date"] == "2027-09-01"
    assert [c for c in compute_clocks(job, 19) if c["name"] == "storage_limit"][0][
        "due_date"] == "2027-06-15"


def test_2_and_3_a_second_move_withdraws_the_old_request_and_logs_it(temp_state):
    job = run(temp_state)
    old = [a for a in pending_approvals(job) if a["action_type"] == "send_notice"][0]["id"]
    log = move(job, 20, "2027-08-01")
    assert notices() == ["storage-extension:2027-08-01"]
    assert notices("withdrawn") == ["storage-extension:2027-07-13"]
    assert {"proposal", "withdrawn"} <= {action for action, _ in log}
    assert resolve(old, True, "someone") is False            # cannot be approved any more
    assert move(job, 20, "2027-08-01") == log                # replay after a kill


def test_2_back_on_time_withdraws_and_a_return_reopens(temp_state):
    job = run(temp_state)
    move(job, 20, "2027-06-01")
    assert notices() == []
    move(job, 21, "2027-07-13")
    assert notices() == ["storage-extension:2027-07-13"]


def test_2_a_rejected_request_is_not_reopened(temp_state):
    job = run(temp_state)
    item = [a for a in pending_approvals(job) if a["action_type"] == "send_notice"][0]
    resolve(item["id"], False, "someone")
    daily_loop._watch_clocks(job, 21)
    assert notices() == [] and notices("rejected") == ["storage-extension:2027-07-13"]


def test_4_unknown_delivery_date_marks_the_expiry_unverified():
    clocks = warranty_clocks({"warranty_months": "24", "storage_limit_months": "6"},
                             date(2027, 7, 13))
    assert [(c["name"], c["status"]) for c in clocks] == [("warranty_expiry", "unverified")]
    assert "unknown" in clocks[0]["trigger_event"]
    plain = warranty_clocks({"warranty_months": "24"}, date(2027, 7, 13))
    assert plain[0]["status"] == "active"


def test_4_status_says_so(temp_state):
    job = run(temp_state)
    sql("DELETE FROM facts WHERE field='site_delivery_date'")
    assert "[UNVERIFIED" in render(daily_status(job, 21))


def test_5_a_purchase_order_on_a_lapsed_quote_warns_everywhere(temp_state, capsys):
    job = run(temp_state)
    orders = {json.loads(a["payload"])["recipient"]: a for a in pending_approvals(job)
              if a["action_type"] == "send_po"}
    lapsed = orders["contact@vendor-e.invalid"]
    assert any("expired on 2026-12-03" in w for w in live_warnings(lapsed))
    assert not live_warnings(orders["contact@vendor-a.invalid"])
    shown = {p["id"]: p["warnings"] for p in daily_status(job)["pending_approvals"]}
    assert any("expired" in w for w in shown[lapsed["id"][:8]])
    approve.main(["list"])
    line = [x for x in capsys.readouterr().out.splitlines() if x.startswith(lapsed["id"][:8])]
    assert "[WARNING]" in line[0]
