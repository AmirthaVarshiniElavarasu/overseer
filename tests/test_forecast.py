"""P6: slip ratios from history, adjusted dates, priced questions, daily status."""
from datetime import date

import numpy as np
import pytest

from overseer import status as status_cli
from overseer.daily_loop import create_job, run_job
from overseer.forecast import (document_date, forecast, load_history, slip_ratio,
                               value_of_information, vendor_forecasts)
from overseer.mailbox import Mailbox
from overseer.status import daily_status, render
from tests.fakes import fake_embed, fake_planner, fake_specialist

TOOL_KEYS = {"answer", "status", "confidence", "needs_human", "sources", "next_actions"}
COSTS = {"day_cost": 100, "mitigation_cost": 500}


def fact(field, value, vendor="TEST-VENDOR-X"):
    return {"vendor": vendor, "field": field, "value": value, "doc_name": "q.pdf",
            "source_text": "s"}


def test_ratios_are_calculated_from_history(tmp_path):
    path = tmp_path / "h.csv"
    path.write_text("vendor,order_ref,quoted_days,actual_days\n"
                    "V,1,100,120\nV,2,50,70\n", encoding="utf-8")
    assert slip_ratio(load_history(path)["V"]) == pytest.approx(1.3)


def test_project_history_matches_the_personas():
    got = {v[-1]: round(slip_ratio(r), 2) for v, r in load_history().items()}
    assert got == {"A": 1.0, "B": 1.1, "C": 1.3, "D": 1.15, "E": 1.1, "F": 1.0}


@pytest.mark.parametrize("late,expected", [
    ([0, 0, 0], 0),          # never late: nothing to learn
    ([20, 20, 20], 0),       # always late: act anyway, nothing to learn
    ([0, 20], 250),          # min(1000, 500) - mean(0, 500)
])
def test_value_of_information(late, expected):
    assert value_of_information(np.array(late), **COSTS) == expected


def test_adjusted_date_is_quoted_lead_times_ratio():
    result = forecast(fact("delivery_date", "2027-05-01"), date(2027, 1, 1), [1.1, 1.3], **COSTS)
    assert result["quoted_date"] == "2027-05-01"
    assert result["adjusted_date"] == "2027-05-25"      # 120 days x 1.2 = 144 days
    assert result["status"] == "flag" and TOOL_KEYS <= set(result)


def test_lead_time_in_weeks_counts_from_the_document_date():
    result = forecast(fact("lead_time_weeks", "10"), date(2027, 1, 1), [1.0], **COSTS)
    assert result["quoted_date"] == "2027-03-12" and result["status"] == "match"


@pytest.mark.parametrize("f,doc_date", [
    (fact("delivery_date", "unconfirmed"), date(2027, 1, 1)),
    (fact("delivery_date", "2027-05-01"), None),
])
def test_no_forecast_is_invented(f, doc_date):
    result = forecast(f, doc_date, [1.1], **COSTS)
    assert result["status"] == "cannot_match" and result["needs_human"]
    assert result["adjusted_date"] is None and result["question_value_inr"] is None


def test_vendor_without_history_is_marked_low_confidence():
    result = forecast(fact("delivery_date", "2027-03-01"), date(2027, 1, 1), [], **COSTS)
    assert result["confidence"] == 0 and result["needs_human"]


def test_document_date_ignores_delivery_dates():
    assert document_date("Delivery date: 1 June 2027\nDate: 9 November 2026") == date(2026, 11, 9)
    assert document_date("Delivery date: 1 June 2027") is None


def run(temp_state, job="job-p6"):
    create_job(job, seed=42, load_scenario=True)
    run_job(job, fake_planner, fake_specialist, fake_embed, Mailbox(temp_state / "m.db"))
    return job


def test_unpriced_vendors_come_first_then_by_value(temp_state):
    results = vendor_forecasts(run(temp_state))
    values = [r["question_value_inr"] for r in results]
    priced = [v for v in values if v is not None]
    assert values == [None] * (len(values) - len(priced)) + sorted(priced, reverse=True)
    assert len({r["vendor"] for r in results}) == len(results)


def test_status_up_to_a_day_ignores_later_documents(temp_state):
    job = run(temp_state)
    assert {r["vendor"] for r in vendor_forecasts(job, up_to_day=1)} <= {"TEST-VENDOR-B"}


def test_daily_status_covers_happened_pending_and_at_risk(temp_state):
    result = daily_status(run(temp_state), day=12)
    assert TOOL_KEYS <= set(result)
    assert result["happened"] and result["pending_approvals"] and result["needs_human"]
    text = render(result)
    for heading in ("What happened", "Waiting for you", "At risk", "ASSUMED"):
        assert heading in text


def test_status_of_unknown_job():
    assert daily_status("nope")["status"] == "cannot_match"


def test_status_command(temp_state, capsys):
    assert status_cli.main(["--job", run(temp_state)]) == 0
    assert "At risk" in capsys.readouterr().out


@pytest.mark.parametrize("quoted,words", [
    ("2027-06-02", "1 day late"), ("2027-06-04", "3 days late"),
    ("2027-05-31", "1 day spare"), ("2027-06-01", "0 days spare"),
])
def test_lateness_is_worded_plainly(quoted, words):
    result = forecast(fact("delivery_date", quoted), date(2027, 1, 1), [1.0], **COSTS)
    assert result["answer"].endswith(words)
