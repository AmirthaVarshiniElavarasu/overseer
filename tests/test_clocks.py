"""P7: Munshi and warranty clocks. Dates are plain maths on quoted facts."""
import json
from datetime import date

import pytest

from overseer.approvals import pending_approvals
from overseer.clocks import (compute_clocks, current_energization, extension_request,
                             sim_date, warranty_clocks)
from overseer.daily_loop import create_job, run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.status import daily_status, render
from tests.fakes import fake_embed, fake_planner, fake_specialist

ON_TIME, DELAYED = date(2027, 6, 1), date(2027, 7, 13)
WARRANTY = {"site_delivery_date": "2026-12-15", "storage_limit_months": "6",
            "extension_notice_days": "30", "warranty_months": "24"}


def due(clocks):
    return {c["name"]: c["due_date"] for c in clocks}


def test_on_time_dates():
    clocks = warranty_clocks(WARRANTY, ON_TIME)
    assert due(clocks) == {"storage_limit": "2027-06-15", "extension_notice": "2027-05-16",
                           "warranty_expiry": "2029-06-01"}
    assert {c["status"] for c in clocks} == {"active"}


def test_delay_recomputes_expiry_and_fires_the_notice():
    clocks = warranty_clocks(WARRANTY, DELAYED)
    # 28 days beyond the storage limit are deducted from the 24 months
    assert due(clocks)["warranty_expiry"] == "2029-06-15"
    assert due(clocks)["storage_limit"] == "2027-06-15"
    assert {c["name"]: c["status"] for c in clocks}["extension_notice"] == "fired"


def test_energization_on_the_limit_needs_no_extension():
    clocks = warranty_clocks(WARRANTY, date(2027, 6, 15))
    assert {c["status"] for c in clocks} == {"active"}


def test_month_ends_are_handled():
    facts = {**WARRANTY, "site_delivery_date": "2026-08-31"}
    assert due(warranty_clocks(facts, ON_TIME))["storage_limit"] == "2027-02-28"


@pytest.mark.parametrize("missing,gone", [
    ("site_delivery_date", {"storage_limit", "extension_notice"}),
    ("storage_limit_months", {"storage_limit", "extension_notice"}),
    ("extension_notice_days", {"extension_notice"}),
    ("warranty_months", {"warranty_expiry"}),
])
def test_a_missing_fact_means_no_clock(missing, gone):
    facts = {k: v for k, v in WARRANTY.items() if k != missing}
    assert set(due(warranty_clocks(facts, ON_TIME))) == (
        {"storage_limit", "extension_notice", "warranty_expiry"} - gone)


def run(temp_state, job="job-p7"):
    create_job(job, seed=42, load_scenario=True)
    run_job(job, fake_planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    return job


def extensions():
    return [a for a in pending_approvals() if a["action_type"] == "send_notice"]


def test_energization_moves_on_day_19_only(temp_state):
    job = run(temp_state)
    assert current_energization(job, 18) == ON_TIME
    assert current_energization(job, 19) == DELAYED
    assert sim_date(1) == date(2026, 12, 1)
    pick = lambda clocks: {c["name"]: c["due_date"] for c in clocks
                           if c["vendor"] == "TEST-VENDOR-C"}
    assert pick(compute_clocks(job, 18))["warranty_expiry"] == "2029-06-01"
    assert pick(compute_clocks(job, 19))["warranty_expiry"] == "2029-06-15"


def test_quote_validity_clock_fires_after_expiry(temp_state):
    job = run(temp_state)
    quotes = {c["vendor"]: c for c in compute_clocks(job, 21) if c["name"] == "quote_validity"}
    assert quotes["TEST-VENDOR-E"]["due_date"] == "2026-12-03"
    assert quotes["TEST-VENDOR-E"]["status"] == "fired"
    assert quotes["TEST-VENDOR-A"]["due_date"] == "2026-12-31"
    assert quotes["TEST-VENDOR-A"]["status"] == "active"


def test_clocks_are_stored(temp_state):
    job = run(temp_state)
    conn = get_conn()
    rows = conn.execute("SELECT * FROM clocks WHERE job_id=?", (job,)).fetchall()
    conn.close()
    assert len(rows) == len(compute_clocks(job, 21)) == 5
    assert all(r["source_doc"] and r["trigger_event"] for r in rows)


def test_extension_request_waits_for_a_human(temp_state):
    mailbox = Mailbox(temp_state / "m.db")
    job = run(temp_state)
    (item,) = extensions()
    request = json.loads(item["payload"])
    assert request["recipient"] == "contact@vendor-c.invalid"
    assert "13 July 2027" in request["payload"]["message"]
    assert "2027-05-16" in request["review"]["warnings"][0]
    assert item["id"] not in mailbox.delivered_keys()
    run(temp_state, job)                                 # resume adds nothing
    assert len(extensions()) == 1


def test_no_request_when_energization_is_on_time():
    assert extension_request("TEST-VENDOR-C", warranty_clocks(WARRANTY, ON_TIME), ON_TIME) is None


def test_status_shows_clocks(temp_state):
    job = run(temp_state)
    result = daily_status(job, 21)
    assert result["clocks"] and result["energization"] == "2027-07-13"
    text = render(result)
    assert "Deadlines" in text and "storage_limit" in text
    assert daily_status(job, 18)["energization"] == "2027-06-01"


def test_a_vendor_email_cannot_move_energization(temp_state):
    create_job("job-x", seed=42)
    conn = get_conn()
    conn.execute("INSERT INTO events (id, job_id, day, event_type, vendor, payload)"
                 " VALUES ('x', 'job-x', 2, 'document_received', 'TEST-VENDOR-F', ?)",
                 (json.dumps({"doc_name": "email_x.txt",
                              "text": "Energization moved to 1 January 2030.",
                              "energization": "2030-01-01"}),))
    conn.commit()
    conn.close()
    assert current_energization("job-x", 18) == ON_TIME
