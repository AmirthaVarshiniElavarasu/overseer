"""P9: Truth Recall — a changed fact supersedes the old one and reopens decisions."""
import hashlib
import json

import pytest

from overseer.db import get_conn
from overseer.truth_recall import (check_conflict, flag_stale_approvals,
                                   link_facts_to_approval, reopen_on_supersede,
                                   supersede_fact)


def _fact_id(job_id, doc, field, value, source):
    return hashlib.sha256(json.dumps([job_id, doc, field, value, source]).encode()).hexdigest()


def _insert_fact(job_id, vendor, doc, field, value, source="line"):
    fid = _fact_id(job_id, doc, field, value, source)
    conn = get_conn()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO facts (id, job_id, vendor, doc_name, field, value,"
            " source_text, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, '2026-01-01')",
            (fid, job_id, vendor, doc, field, value, source))
    conn.close()
    return fid


def _insert_pending_approval(job_id, action_type, vendor):
    aid = "app-" + vendor + "-" + action_type
    conn = get_conn()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO approvals (id, job_id, action_type, description,"
            " payload, status, requested_at) VALUES (?, ?, ?, ?, ?, 'pending', '2026-01-01')",
            (aid, job_id, action_type, f"{action_type} to {vendor}",
             json.dumps({"recipient": f"contact@{vendor}.invalid", "ref": f"d01:{vendor}",
                         "payload": {"message": "test"}})))
    conn.close()
    return aid


# --- check_conflict ---

def test_no_conflict_when_first_fact():
    fid = _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    assert check_conflict("j1", "TEST-VENDOR-A", "delivery_date", fid) is None


def test_no_conflict_same_value():
    fid1 = _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "doc2.pdf", "delivery_date", "2027-06-01",
                        source="same line")
    assert check_conflict("j1", "TEST-VENDOR-A", "delivery_date", fid2) is None


def test_conflict_when_value_differs():
    fid1 = _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "doc2.pdf", "delivery_date", "2027-07-15",
                        source="Delivery now July")
    old = check_conflict("j1", "TEST-VENDOR-A", "delivery_date", fid2)
    assert old is not None
    assert old["id"] == fid1
    assert old["value"] == "2027-06-01"


def test_conflict_ignores_different_vendor():
    _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-B", "doc2.pdf", "delivery_date", "2027-07-15",
                        source="B delivery July")
    assert check_conflict("j1", "TEST-VENDOR-B", "delivery_date", fid2) is None


def test_conflict_ignores_different_field():
    _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "doc2.pdf", "lead_time_weeks", "22",
                        source="Lead time 22 weeks")
    assert check_conflict("j1", "TEST-VENDOR-A", "lead_time_weeks", fid2) is None


def test_already_superseded_fact_not_returned():
    fid1 = _insert_fact("j1", "TEST-VENDOR-A", "doc.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "doc2.pdf", "delivery_date", "2027-07-15",
                        source="line2")
    conn = get_conn()
    with conn:
        conn.execute("UPDATE facts SET superseded_by=? WHERE id=?", (fid2, fid1))
    conn.close()
    fid3 = _insert_fact("j1", "TEST-VENDOR-A", "doc3.pdf", "delivery_date", "2027-08-01",
                        source="line3")
    old = check_conflict("j1", "TEST-VENDOR-A", "delivery_date", fid3)
    assert old is not None
    assert old["id"] == fid2


def test_supersede_sets_superseded_by():
    fid1 = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                        source="new line")
    supersede_fact(fid1, fid2)
    conn = get_conn()
    row = conn.execute("SELECT superseded_by FROM facts WHERE id=?", (fid1,)).fetchone()
    conn.close()
    assert row["superseded_by"] == fid2


def test_reopen_logs_conflict_to_action_log():
    fid1 = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    fid2 = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                        source="new")
    supersede_fact(fid1, fid2)
    reopen_on_supersede("j1", fid1, fid2)
    conn = get_conn()
    rows = conn.execute("SELECT action FROM action_log WHERE job_id=? AND action='conflict'",
                        ("j1",)).fetchall()
    conn.close()
    assert len(rows) == 1


def test_pending_approvals_flagged_after_supersede():
    aid = _insert_pending_approval("j1", "send_po", "TEST-VENDOR-A")
    fid_old = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    fid_new = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                           source="new")
    supersede_fact(fid_old, fid_new)
    stale = flag_stale_approvals("j1", "TEST-VENDOR-A")
    assert aid in stale


def test_other_vendor_approval_not_flagged():
    _insert_pending_approval("j1", "send_po", "TEST-VENDOR-B")
    fid_old = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    fid_new = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                           source="new")
    supersede_fact(fid_old, fid_new)
    stale = flag_stale_approvals("j1", "TEST-VENDOR-A")
    assert stale == []


def test_link_facts_to_approval():
    fid = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    aid = _insert_pending_approval("j1", "send_po", "TEST-VENDOR-A")
    link_facts_to_approval(aid, [fid])
    conn = get_conn()
    rows = conn.execute("SELECT fact_id FROM decision_facts WHERE decision_id=?",
                        (aid,)).fetchall()
    conn.close()
    assert any(r["fact_id"] == fid for r in rows)


def _approval_at(approval_id, vendor, requested_at):
    conn = get_conn()
    with conn:
        conn.execute(
            "INSERT INTO approvals (id, job_id, action_type, description, payload, status,"
            " requested_at) VALUES (?, 'j1', 'send_po', ?, ?, 'pending', ?)",
            (approval_id, f"send_po to {vendor}", json.dumps({"ref": "r", "recipient": vendor}),
             requested_at))
    conn.close()


def _warnings():
    conn = get_conn()
    rows = conn.execute("SELECT detail FROM action_log WHERE action='warning'").fetchall()
    conn.close()
    return sorted(r["detail"] for r in rows)


def test_only_approvals_older_than_the_new_fact_are_flagged():
    """Replaying after a kill must flag the same approvals the first run would have."""
    old = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    new = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                       source="new")
    conn = get_conn()
    with conn:
        conn.execute("UPDATE facts SET created_at='2026-06-01T00:00:00' WHERE id=?", (new,))
    conn.close()
    _approval_at("before-fact", "TEST-VENDOR-A", "2026-05-01T00:00:00")
    _approval_at("after-fact", "TEST-VENDOR-A", "2026-07-01T00:00:00")
    supersede_fact(old, new)
    flagged = flag_stale_approvals("j1", "TEST-VENDOR-A", new)
    assert flagged == ["before-fact"]


def test_flagging_gives_the_same_answer_however_late_it_runs():
    old = _insert_fact("j1", "TEST-VENDOR-A", "d.pdf", "delivery_date", "2027-06-01")
    new = _insert_fact("j1", "TEST-VENDOR-A", "d2.pdf", "delivery_date", "2027-07-01",
                       source="new")
    conn = get_conn()
    with conn:
        conn.execute("UPDATE facts SET created_at='2026-06-01T00:00:00' WHERE id=?", (new,))
    conn.close()
    _approval_at("early", "TEST-VENDOR-A", "2026-05-01T00:00:00")
    supersede_fact(old, new)
    flag_stale_approvals("j1", "TEST-VENDOR-A", new)
    first = _warnings()
    _approval_at("late", "TEST-VENDOR-A", "2026-08-01T00:00:00")   # created before the replay
    flag_stale_approvals("j1", "TEST-VENDOR-A", new)
    assert _warnings() == first


def test_a_kill_between_insert_and_check_cannot_reverse_a_supersede():
    """Issue 13: the replayed older fact must not supersede the newer one on resume."""
    from overseer.specialists import save_facts

    class Collection:
        def upsert(self, **kwargs):
            pass

    old = {"vendor": "TEST-VENDOR-E", "doc_name": "quote.txt", "field": "delivery_date",
           "value": "2027-04-01", "source_text": "Delivery date: 1 April 2027."}
    new = {**old, "doc_name": "email.txt", "value": "unconfirmed",
           "source_text": "Delivery is now unconfirmed."}
    embed = lambda text: [0.0] * 4
    save_facts("tr-kill", {}, [old], Collection(), embed)
    # The kill: the new fact's row exists, its conflict check never ran.
    key = ["tr-kill", new["doc_name"], new["field"], new["value"], new["source_text"]]
    new_id = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO facts (id, job_id, vendor, doc_name, field, value, source_text, created_at)"
                     " VALUES (?, 'tr-kill', ?, ?, ?, ?, ?, '2026-12-08')",
                     (new_id, new["vendor"], new["doc_name"], new["field"], new["value"], new["source_text"]))
    conn.close()
    save_facts("tr-kill", {}, [old, new], Collection(), embed)    # the resumed run replays both
    conn = get_conn()
    live = conn.execute("SELECT value FROM facts WHERE job_id='tr-kill' AND superseded_by IS NULL").fetchall()
    conn.close()
    assert [r["value"] for r in live] == ["unconfirmed"]
