"""
overseer/clocks.py — Munshi and the Warranty Clock (P7)

Every date is plain maths on facts that carry their source text. Energization
moves only through a structured project notice, never through vendor text.

The storage rule modelled here is the one in the warranty certificate: cover is
suspended from the storage limit until energization, and those days are taken
off the warranty period. A differently worded clause is not understood.
"""
import json
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from overseer import reader
from overseer.db import get_conn
from overseer.forecast import document_date
from overseer.specialists import ENERGIZATION

SIM_START = date(2026, 12, 1)
WARNING_CLOCKS = ("quote_validity", "extension_notice")


def sim_date(day: int) -> date:
    return SIM_START + timedelta(days=day - 1)


def _rows(sql, *args) -> list:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def current_energization(job_id: str, day: int) -> date:
    rows = _rows("SELECT payload FROM events WHERE job_id=? AND day<=?"
                 " AND event_type='energization_changed' ORDER BY day DESC, id DESC LIMIT 1",
                 job_id, day)
    return date.fromisoformat(json.loads(rows[0]["payload"])["energization"]) if rows else ENERGIZATION


def _clock(name, due: date, trigger, status="active") -> dict:
    return {"name": name, "due_date": due.isoformat(), "trigger_event": trigger, "status": status}


def warranty_clocks(facts: dict, energization: date) -> list:
    """facts: field -> value. A clock whose facts are missing is not created."""
    clocks, suspended = [], 0
    trigger = f"energization {energization.isoformat()}"
    if "site_delivery_date" in facts and "storage_limit_months" in facts:
        delivered = date.fromisoformat(facts["site_delivery_date"])
        limit = delivered + relativedelta(months=int(facts["storage_limit_months"]))
        suspended = max(0, (energization - limit).days)
        state = "fired" if suspended else "active"
        clocks.append(_clock("storage_limit", limit, trigger, state))
        if "extension_notice_days" in facts:
            notice = limit - timedelta(days=int(facts["extension_notice_days"]))
            # fired means: an extension is now needed
            clocks.append(_clock("extension_notice", notice, trigger, state))
    if "warranty_months" in facts:
        expiry = (energization + relativedelta(months=int(facts["warranty_months"]))
                  - timedelta(days=suspended))
        clocks.append(_clock("warranty_expiry", expiry, trigger))
    return clocks


def compute_clocks(job_id: str, day: int) -> list:
    """All clocks as they stand at the end of a day. Pure: it writes nothing."""
    texts = {}
    for event in _rows("SELECT payload FROM events WHERE job_id=? AND day<=?"
                       " AND event_type='document_received'", job_id, day):
        payload = json.loads(event["payload"])
        texts[payload["doc_name"]] = payload.get("text")

    vendors = {}
    for fact in _rows("SELECT * FROM facts WHERE job_id=? AND superseded_by IS NULL ORDER BY id",
                      job_id):
        if fact["doc_name"] in texts:
            vendors.setdefault(fact["vendor"], {})[fact["field"]] = fact

    energization, today, clocks = current_energization(job_id, day), sim_date(day), []
    for vendor, facts in sorted(vendors.items()):
        values = {field: f["value"] for field, f in facts.items()}
        warranty_doc = next((facts[k]["doc_name"] for k in
                             ("warranty_months", "storage_limit_months") if k in facts), None)
        found = [{**c, "source_doc": warranty_doc}
                 for c in warranty_clocks(values, energization)] if warranty_doc else []
        if "quote_validity_days" in facts:
            doc = facts["quote_validity_days"]["doc_name"]
            issued = document_date(texts[doc] or reader.read_text(reader.DATA / doc))
            if issued:
                expires = issued + timedelta(days=int(values["quote_validity_days"]))
                found.append({**_clock("quote_validity", expires, f"quote dated {issued}",
                                       "fired" if expires < today else "active"),
                              "source_doc": doc})
        clocks += [{**c, "vendor": vendor} for c in found]
    return clocks


def refresh_clocks(job_id: str, day: int) -> list:
    """Store the clocks. Safe to repeat."""
    clocks = compute_clocks(job_id, day)
    conn = get_conn()
    with conn:
        for c in clocks:
            conn.execute(
                "INSERT INTO clocks (id, job_id, name, vendor, due_date, trigger_event,"
                " source_doc, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET due_date=excluded.due_date,"
                " trigger_event=excluded.trigger_event, status=excluded.status",
                (f"{job_id}:{c['vendor']}:{c['name']}", job_id, c["name"], c["vendor"],
                 c["due_date"], c["trigger_event"], c["source_doc"], c["status"]))
    conn.close()
    return clocks


def extension_request(vendor: str, clocks: list, energization: date):
    """The storage extension notice, written by Python. None if not needed."""
    by_name = {c["name"]: c for c in clocks}
    notice, limit = by_name.get("extension_notice"), by_name.get("storage_limit")
    if not notice or notice["status"] != "fired":
        return None
    when = f"{energization.day} {energization:%B %Y}"
    return {
        "payload": {"document": limit["source_doc"], "message": (
            f"We request a storage extension. Energization is now {when}, after the "
            f"storage limit of {limit['due_date']} under {limit['source_doc']}. "
            "Please confirm the extension in writing.")},
        "review": {"warnings": [f"Must reach {vendor} by {notice['due_date']}"]},
        "ref": f"storage-extension:{energization.isoformat()}",
    }
