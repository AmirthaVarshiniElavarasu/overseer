"""P8: X-Ray finds suppliers that several vendors depend on."""
import json
import re

from overseer.daily_loop import create_job, run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.status import daily_status, render
from overseer.xray import build_graph, find_links, joint_risk, shared_suppliers
from tests.fakes import fake_embed, fake_planner, fake_specialist


def link(vendor, sub, doc="d.pdf"):
    return {"vendor": vendor, "sub": sub, "doc_name": doc, "source_text": f"made by {sub}"}


def test_only_suppliers_with_two_vendors_are_shared():
    graph = build_graph([link("V1", "TEST-SUB-A"), link("V2", "TEST-SUB-A"),
                         link("V1", "TEST-SUB-B"), link("V1", "TEST-SUB-B", "other.pdf")])
    assert shared_suppliers(graph) == {"TEST-SUB-A": ["V1", "V2"]}


def forecast(vendor, adjusted):
    return {"vendor": vendor, "adjusted_date": adjusted}


def test_joint_risk_uses_the_worst_linked_order():
    risk = joint_risk(["V1", "V2"], [forecast("V1", "2027-04-27"), forecast("V2", None)],
                      disruption_days=56, probability=0.2, day_cost=500000,
                      mitigation_cost=2000000)
    assert risk["late_days_if_disrupted"] == 21       # 27 April + 56 days = 22 June
    assert risk["unforecastable"] == ["V2"]
    assert risk["question_value_inr"] == 1600000


def test_joint_risk_with_no_dates_is_not_priced():
    risk = joint_risk(["V1"], [forecast("V1", None)], disruption_days=56, probability=0.2,
                      day_cost=1, mitigation_cost=1)
    assert risk["question_value_inr"] is None and risk["late_days_if_disrupted"] is None


def run(temp_state, job="job-p8"):
    create_job(job, seed=42, load_scenario=True)
    run_job(job, fake_planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    return job


def rows(sql):
    conn = get_conn()
    out = [dict(r) for r in conn.execute(sql)]
    conn.close()
    return out


_SHARED_SUB = "Bharatiya-Controls"   # planted in submittal_B and submittal_D


def test_finds_the_planted_link_once_both_documents_have_arrived(temp_state):
    job = run(temp_state)
    assert shared_suppliers(build_graph(find_links(job, 2))) == {}
    assert shared_suppliers(build_graph(find_links(job, 3))) == {
        _SHARED_SUB: ["TEST-VENDOR-B", "TEST-VENDOR-D"]}
    found = rows("SELECT day, detail FROM action_log WHERE action='xray'")
    assert [r["day"] for r in found] == [3]


def test_text_scan_finds_a_supplier_the_model_missed(temp_state):
    job = run(temp_state)
    conn = get_conn()
    conn.execute("DELETE FROM facts WHERE field='sub_supplier'")
    conn.commit()
    conn.close()
    assert _SHARED_SUB in shared_suppliers(build_graph(find_links(job, 21)))


def test_each_linked_vendor_is_asked_once_without_naming_the_others(temp_state):
    job = run(temp_state)
    run(temp_state, job)
    asked = [r for r in rows("SELECT recipient, payload FROM outbox") if "capacity" in r["payload"]]
    assert sorted(r["recipient"] for r in asked) == [
        "contact@vendor-b.invalid", "contact@vendor-d.invalid"]
    for r in asked:
        message = json.loads(r["payload"])["message"]
        own = r["recipient"].split("-")[1][0].upper()
        assert set(re.findall(r"TEST-VENDOR-(\w)", message)) <= {own}
        assert _SHARED_SUB in message and "not an order or an approval" in message


def test_status_shows_the_shared_supplier(temp_state):
    result = daily_status(run(temp_state), 21)
    (shared,) = result["shared_suppliers"]
    assert shared["sub"] == _SHARED_SUB and len(shared["evidence"]) == 2
    assert result["needs_human"] is True
    text = render(result)
    assert "Shared suppliers" in text and _SHARED_SUB in text and "ASSUMED" in text
    subs = {e["sub"] for e in result["supply_links"]}
    assert _SHARED_SUB in subs and len(subs) >= 2


def test_cached_text_is_refreshed_when_a_file_changes(tmp_path):
    import os

    from overseer.reader import read_text

    path = tmp_path / "a.txt"
    path.write_text("one", encoding="utf-8")
    assert read_text(path) == "one"
    path.write_text("two", encoding="utf-8")
    os.utime(path, ns=(1, 1))
    assert read_text(path) == "two"
