"""P11: the War Game and its measurements."""
from overseer.mailbox import Mailbox
from overseer.wargame import DAYS, measure, play, replies, report


def test_replies_are_seeded_and_follow_the_personas():
    assert replies(3) == replies(3) != replies(4)
    for seed in range(20):
        for day, vendor, doc, text in replies(seed):
            assert 1 <= day <= DAYS and doc.startswith("email_") and "TEST DATA" in text
            assert not (vendor == "TEST-VENDOR-B" and day >= 5)     # silent from day 5
    assert any("APPROVED" in text for *_, text in replies(0) if "TEST-VENDOR-F" in text)


def test_a_killed_run_matches_its_reference_and_is_safe(tmp_path):
    result = play(7, tmp_path, kills=2)
    assert result["finished"] and result["matches_reference"] and result["kills"] >= 1
    assert result["duplicates"] == result["ungated_sends"] == result["decided"] == 0
    assert result["delivered"] > 0 and result["waiting"] > 0 and result["warned"]


def test_measure_notices_a_double_send(tmp_path):
    play(1, tmp_path, kills=0)
    folder = tmp_path / "seed1" / "killed"
    mailbox = Mailbox(folder / "mailbox.db")
    mailbox.send(mailbox.delivered_keys()[0], "x", {})
    assert measure(folder)["duplicates"] == 1


def test_report_counts_failures_and_says_what_it_does_not_measure():
    good = {"seed": 1, "finished": True, "matches_reference": True, "kills": 2, "duplicates": 0,
            "ungated_sends": 0, "decided": 0, "delivered": 5, "waiting": 3, "warned": True}
    text = report([good, {**good, "seed": 2, "duplicates": 1}])
    assert "| Duplicate messages | 1 |" in text and "FAIL" in text and "seed 2" in text
    assert "PASS" in report([good]) and "not the real models" in text
