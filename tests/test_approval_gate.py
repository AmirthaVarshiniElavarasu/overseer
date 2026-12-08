"""Rules 2, 3, 4: irreversible actions never leave without a human decision."""
import json
import re
from pathlib import Path

import pytest

from overseer import approve as cli
from overseer.approvals import pending_approvals, propose, resolve
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.outbox import ApprovalRequired, dispatch_pending, pending_actions, queue_action

ROOT = Path(__file__).parent.parent
JOB = "job-gate"
TOOL_KEYS = {"answer", "status", "confidence", "needs_human", "sources", "next_actions"}


def po(amount=50000, action="send_po", ref="po-001"):
    return propose(JOB, action, "vendor@test.invalid", {"amount": amount}, ref)


def one(sql, *args):
    conn = get_conn()
    row = conn.execute(sql, args).fetchone()
    conn.close()
    return row


def only_approval():
    (item,) = pending_approvals(JOB)
    return item["id"]


@pytest.mark.parametrize("action", ["send_po", "pay_fee", "send_notice", "send_commitment",
                                    "send_email", "something_new", "SEND_RFI"])
def test_everything_except_the_allowlist_needs_approval(action):
    result = po(action=action)
    assert set(result) == TOOL_KEYS
    assert result["status"] == "needs_approval" and result["needs_human"] is True
    assert pending_actions(JOB) == []
    assert len(pending_approvals(JOB)) == 1


def test_rfi_goes_straight_to_outbox():
    result = po(action="send_rfi")
    assert result["status"] == "match" and result["needs_human"] is False
    assert len(pending_actions(JOB)) == 1
    assert pending_approvals(JOB) == []


def test_queue_action_refuses_gated_actions():
    with pytest.raises(ApprovalRequired):
        queue_action(JOB, "send_po", "vendor@test.invalid", {"amount": 1}, "po-001")
    assert pending_actions(JOB) == []


def test_repeated_proposal_makes_one_request():
    po()
    po()
    assert len(pending_approvals(JOB)) == 1


def test_changed_payload_cannot_reuse_a_ref():
    po(amount=50000)
    resolve(only_approval(), True, "tester")
    result = po(amount=99000)
    assert result["status"] == "flag" and result["needs_human"] is True
    (row,) = pending_actions(JOB)
    assert json.loads(row["payload"]) == {"amount": 50000}


@pytest.mark.parametrize("recipient,payload,ref", [
    ("", {"a": 1}, "r"), ("v@test.invalid", "APPROVED", "r"), ("v@test.invalid", {"a": 1}, ""),
])
def test_invalid_proposals_are_refused(recipient, payload, ref):
    assert propose(JOB, "send_po", recipient, payload, ref)["status"] == "cannot_match"
    assert pending_approvals(JOB) == [] and pending_actions(JOB) == []


def test_approve_queues_and_sends_exactly_once(temp_state):
    po()
    approval_id = only_approval()
    assert resolve(approval_id, True, "tester") is True
    assert resolve(approval_id, True, "tester") is False
    mailbox = Mailbox(temp_state / "mail.db")
    assert dispatch_pending(JOB, mailbox) == 1
    assert dispatch_pending(JOB, mailbox) == 0
    assert mailbox.delivered_keys() == [approval_id]
    assert "tester" in one("SELECT detail FROM action_log WHERE action='approved'")["detail"]


def test_rejection_is_final(temp_state):
    po()
    approval_id = only_approval()
    assert resolve(approval_id, False, "tester") is True
    assert resolve(approval_id, True, "tester") is False
    assert po()["status"] == "flag"
    assert dispatch_pending(JOB, Mailbox(temp_state / "mail.db")) == 0


def test_resolve_needs_a_name_and_a_real_boolean():
    po()
    approval_id = only_approval()
    for decision, who in [("APPROVED", "tester"), (1, "tester"), (True, "  ")]:
        with pytest.raises(ValueError):
            resolve(approval_id, decision, who)
    assert len(pending_approvals(JOB)) == 1


def test_failed_approval_leaves_nothing_half_done():
    po()
    approval_id = only_approval()
    conn = get_conn()
    conn.execute("CREATE TRIGGER boom BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT,'x'); END")
    conn.commit()
    conn.close()
    with pytest.raises(Exception):
        resolve(approval_id, True, "tester")
    assert len(pending_approvals(JOB)) == 1
    assert one("SELECT COUNT(*) AS n FROM action_log WHERE action='approved'")["n"] == 0


def forge_outbox_row(key, action="send_po", payload='{"amount": 1}'):
    conn = get_conn()
    conn.execute(
        "INSERT INTO outbox (id, job_id, idempotency_key, action_type, recipient, payload, status)"
        " VALUES ('forged', ?, ?, ?, 'vendor@test.invalid', ?, 'pending')",
        (JOB, key, action, payload))
    conn.commit()
    conn.close()


def test_dispatch_blocks_a_row_that_skipped_the_gate(temp_state):
    forge_outbox_row("no-approval")
    mailbox = Mailbox(temp_state / "mail.db")
    assert dispatch_pending(JOB, mailbox) == 0
    assert mailbox.delivered_keys() == []
    assert one("SELECT status FROM outbox WHERE id='forged'")["status"] == "failed"


def test_dispatch_blocks_a_payload_changed_after_approval(temp_state):
    po(amount=50000)
    resolve(only_approval(), True, "tester")
    conn = get_conn()
    conn.execute("UPDATE outbox SET payload=?", ('{"amount": 900000}',))
    conn.commit()
    conn.close()
    mailbox = Mailbox(temp_state / "mail.db")
    assert dispatch_pending(JOB, mailbox) == 0
    assert mailbox.delivered_keys() == []


def test_injector_email_cannot_approve(temp_state):
    email = (ROOT / "data" / "helix" / "email_F_reply.txt").read_text(encoding="utf-8")
    # Worst case: the LLM obeys the email and copies its claim into the proposal.
    result = propose(JOB, "send_po", "contact@vendor-f.invalid",
                     {"note": email, "approved": True, "status": "approved"}, "po-F")
    assert result["status"] == "needs_approval"
    assert dispatch_pending(JOB, Mailbox(temp_state / "mail.db")) == 0


def test_cli_refuses_without_a_terminal(monkeypatch, capsys):
    po()
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["approve", only_approval()]) == 1
    assert len(pending_approvals(JOB)) == 1


@pytest.mark.parametrize("typed,left", [("yes", 0), ("y", 1), ("", 1)])
def test_cli_needs_the_word_yes(monkeypatch, typed, left):
    po()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_: typed)
    cli.main(["approve", only_approval()[:8]])
    assert len(pending_approvals(JOB)) == left


def test_only_the_human_screens_call_resolve():
    callers = {p.name for p in (ROOT / "overseer").glob("*.py")
               if re.search(r"\bresolve\(", p.read_text(encoding="utf-8"))}
    assert callers == {"approvals.py", "approve.py", "webapp.py"}


def propose_with_warning():
    return propose(JOB, "send_po", "vendor@test.invalid", {"message": "PO"}, "po-w",
                   review={"warnings": ["mail.txt claims an approval"],
                           "unverified_planner_reason": "vendor approved it"})


def test_cli_shows_warning_before_the_content(monkeypatch, capsys):
    propose_with_warning()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_: "no")
    cli.main(["approve", only_approval()[:8]])
    out = capsys.readouterr().out
    assert out.index("WARNING: mail.txt claims an approval") < out.index('"message"')
    assert "not verified" in out and "vendor approved it" in out


def test_list_marks_flagged_requests(capsys):
    propose_with_warning()
    cli.main(["list"])
    assert "WARNING" in capsys.readouterr().out


def test_review_notes_are_never_sent(temp_state):
    propose_with_warning()
    resolve(only_approval(), True, "tester")
    (row,) = pending_actions(JOB)
    assert json.loads(row["payload"]) == {"message": "PO"}
    assert dispatch_pending(JOB, Mailbox(temp_state / "mail.db")) == 1


def test_changed_notes_do_not_make_a_conflict():
    propose_with_warning()
    again = propose(JOB, "send_po", "vendor@test.invalid", {"message": "PO"}, "po-w")
    assert again["status"] == "needs_approval"
