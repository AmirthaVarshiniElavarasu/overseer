"""Dates are read only when certain, warnings stay true over time, and the database stays fast."""
import importlib
from datetime import date

import pytest

from overseer.db import get_conn


@pytest.mark.parametrize("quote, expected", [
    ("Delivery on 31/12/2027 to site.", "2027-12-31"),     # only day/month fits
    ("Delivery on 12/31/2027 to site.", "2027-12-31"),     # only month/day fits
    ("Delivery on 05/05/2027 to site.", "2027-05-05"),     # the same either way
    ("Delivery on 06/01/2027 to site.", None),             # 6 January or 1 June: ask a person
    ("Delivery on 06.01.2027 to site.", None),
])
def test_numeric_dates_are_read_only_when_unambiguous(quote, expected):
    from overseer.specialists import _parse_date
    assert _parse_date(quote) == expected


def _extension(today):
    from overseer.clocks import extension_request
    clocks = [{"name": "extension_notice", "status": "fired", "due_date": "2027-05-16"},
              {"name": "storage_limit", "status": "fired", "due_date": "2027-06-15", "source_doc": "w.txt"}]
    return extension_request("TEST-VENDOR-C", clocks, date(2027, 7, 13), today)["review"]["warnings"][0]


def test_the_notice_warning_says_when_its_deadline_has_passed():
    assert _extension(date(2027, 5, 1)) == "Must reach TEST-VENDOR-C by 2027-05-16"
    late = _extension(date(2027, 5, 20))
    assert "has passed" in late and "Must reach" not in late


def test_the_planner_is_told_the_current_energization_date():
    from overseer.planner import build_prompt
    assert "commissioned on 1 June 2027" in build_prompt(1, [])
    assert build_prompt(1, []) == build_prompt(1, [], energization=date(2027, 6, 1))   # demo cache still matches
    assert "commissioned on 13 July 2027" in build_prompt(20, [], energization=date(2027, 7, 13))


def test_another_seed_does_not_reuse_the_seed_42_replies(monkeypatch):
    from overseer import llm
    try:
        monkeypatch.setenv("OVERSEER_SEED", "7")
        assert importlib.reload(llm).CACHE_FILE.name == "cache-seed7.json"
        monkeypatch.setenv("OVERSEER_SEED", "42")
        assert importlib.reload(llm).CACHE_FILE.name == "cache.json"
    finally:
        monkeypatch.delenv("OVERSEER_SEED", raising=False)
        importlib.reload(llm)


def test_job_lookups_use_indexes():
    conn = get_conn()
    for table in ("action_log", "facts", "events", "plan_steps", "outbox", "approvals", "clocks"):
        plan = " ".join(r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE job_id='x'"))
        assert "USING INDEX" in plan, (table, plan)
    conn.close()


def test_the_mailbox_finds_a_key_by_index(tmp_path):
    from overseer.mailbox import Mailbox
    box = Mailbox(tmp_path / "m.db")
    with box._conn() as conn:
        plan = " ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN SELECT 1 FROM delivered WHERE key='k'"))
    assert "USING" in plan and "INDEX" in plan
