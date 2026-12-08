"""
overseer/forecast.py — Vendor Trust Score and Value of Information (P6)

All of it is plain maths (Rule 1). Slip ratios come from past deliveries, not
from a typed-in table. The two costs are ASSUMPTIONS: no document states them.
"""
import csv
import json
import os
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from overseer import reader
from overseer.db import get_conn
from overseer.specialists import DATE, ENERGIZATION, LOW_FLOAT_DAYS, MONTHS, _parse_date

HISTORY = Path(os.getenv("OVERSEER_HISTORY", str(Path(__file__).parent.parent / "data" / "delivery_history.csv")))
DELAY_COST_PER_DAY_INR = int(os.getenv("OVERSEER_DELAY_COST", "500000"))
MITIGATION_COST_INR = int(os.getenv("OVERSEER_MITIGATION_COST", "2000000"))
DELIVERY_FIELDS = ("delivery_date", "site_delivery_date", "lead_time_weeks")


def load_history(path=HISTORY) -> dict:
    """vendor -> list of actual/quoted ratios."""
    ratios = {}
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ratios.setdefault(row["vendor"], []).append(
                int(row["actual_days"]) / int(row["quoted_days"]))
    return ratios


def slip_ratio(ratios: list) -> float:
    return float(np.mean(ratios)) if ratios else 1.0


def value_of_information(late_days, day_cost: int, mitigation_cost: int) -> int:
    """
    What knowing the outcome in advance is worth. Choice: pay to mitigate, or
    risk the delay. Without the answer we choose once for the average case;
    with it we choose separately for each past outcome.
    """
    costs = np.asarray(late_days) * day_cost
    without = min(costs.mean(), mitigation_cost)
    with_answer = np.minimum(costs, mitigation_cost).mean()
    return int(round(without - with_answer))


def document_date(text: str):
    """The 'Date: ...' line at the top of a document. 'Delivery date:' is not it."""
    for line in text.splitlines():
        _, marker, after = line.partition("Date: ")
        if not marker:
            continue
        parsed = _parse_date(after.strip())
        if parsed:
            return date.fromisoformat(parsed)
    return None


def forecast(fact: dict, doc_date, ratios: list,
             day_cost: int = DELAY_COST_PER_DAY_INR,
             mitigation_cost: int = MITIGATION_COST_INR) -> dict:
    """adjusted lead = quoted lead x slip ratio, counted from the document date."""
    vendor = fact["vendor"]
    result = {"vendor": vendor, "slip_ratio": round(slip_ratio(ratios), 2),
              "past_orders": len(ratios), "quoted_date": None, "adjusted_date": None,
              "spare_days": None, "expected_late_days": None, "question_value_inr": None,
              "sources": [fact["doc_name"]], "confidence": min(1.0, len(ratios) / 5)}

    lead = None
    if doc_date and fact["value"] != "unconfirmed":
        if fact["field"] == "lead_time_weeks":
            lead = int(fact["value"]) * 7
        else:
            lead = (date.fromisoformat(fact["value"]) - doc_date).days
    if lead is None:
        why = "no firm date" if fact["value"] == "unconfirmed" else "undated document"
        result.update(answer=f"{vendor}: cannot forecast, {why}", status="cannot_match",
                      needs_human=True, next_actions=["get a firm delivery date"])
        return result

    def arrival(ratio):
        return doc_date + timedelta(days=round(lead * ratio))

    outcomes = [arrival(r) for r in (ratios or [1.0])]
    late = np.array([max(0, (d - ENERGIZATION).days) for d in outcomes])
    adjusted = arrival(slip_ratio(ratios))
    spare = (ENERGIZATION - adjusted).days
    flagged = spare < LOW_FLOAT_DAYS
    margin = f"{abs(spare)} day{'' if abs(spare) == 1 else 's'} {'late' if spare < 0 else 'spare'}"
    result.update(
        quoted_date=arrival(1.0).isoformat(), adjusted_date=adjusted.isoformat(),
        spare_days=spare, expected_late_days=round(float(late.mean()), 1),
        question_value_inr=value_of_information(late, day_cost, mitigation_cost),
        status="flag" if flagged else "match", needs_human=flagged or not ratios,
        answer=(f"{vendor}: quoted {arrival(1.0)}, expected {adjusted} "
                f"(x{slip_ratio(ratios):.2f}), {margin}"),
        next_actions=["confirm the delivery date"] if flagged else [])
    return result


def _rows(sql, *args) -> list:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def vendor_forecasts(job_id: str, up_to_day: int = None) -> list:
    """
    One forecast per vendor from its newest delivery statement. Vendors that
    cannot be forecast come first, then the most valuable question.
    """
    docs = {}
    for event in _rows("SELECT day, payload FROM events WHERE job_id=?"
                       " AND event_type='document_received'"
                       " AND (? IS NULL OR day<=?)", job_id, up_to_day, up_to_day):
        payload = json.loads(event["payload"])
        docs[payload["doc_name"]] = (event["day"], payload["text"])

    newest = {}
    for fact in _rows("SELECT * FROM facts WHERE job_id=? AND superseded_by IS NULL ORDER BY id",
                      job_id):
        if fact["field"] not in DELIVERY_FIELDS or fact["doc_name"] not in docs:
            continue
        # later day wins; within a document a stated date beats a lead time
        rank = (docs[fact["doc_name"]][0], -DELIVERY_FIELDS.index(fact["field"]))
        if fact["vendor"] not in newest or rank > newest[fact["vendor"]][0]:
            newest[fact["vendor"]] = (rank, fact)

    history, results = load_history(), []
    for vendor, (_, fact) in sorted(newest.items()):
        try:
            text = docs[fact["doc_name"]][1] or reader.read_text(reader.DATA / fact["doc_name"])
        except (FileNotFoundError, OSError):
            text = ""
        results.append(forecast(fact, document_date(text), history.get(vendor, [])))
    return sorted(results, key=lambda r: (r["question_value_inr"] is not None,
                                          -(r["question_value_inr"] or 0), r["vendor"]))
