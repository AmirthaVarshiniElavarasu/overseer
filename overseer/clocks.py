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
from overseer.planner import recipient_for
from overseer.specialists import ENERGIZATION, _env_date

SIM_START = _env_date("OVERSEER_SIM_START", date(2026, 12, 1))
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
    clause = "storage_limit_months" in facts or "extension_notice_days" in facts
    unknown = clause and not ("site_delivery_date" in facts and "storage_limit_months" in facts)
    if "warranty_months" in facts:
        expiry = (energization + relativedelta(months=int(facts["warranty_months"]))
                  - timedelta(days=suspended))
        if unknown:
            # suspended days cannot be counted, so the real expiry may be earlier
            clocks.append(_clock("warranty_expiry", expiry,
                                 "latest possible: storage dates unknown", "unverified"))
        else:
            clocks.append(_clock("warranty_expiry", expiry, trigger))
    return clocks


def compute_clocks(job_id: str, day: int) -> list:
    """All clocks as they stand at the end of a day. Pure: it writes nothing."""
    texts, arrived = {}, {}
    for event in _rows("SELECT day, payload FROM events WHERE job_id=? AND day<=?"
                       " AND event_type='document_received'", job_id, day):
        payload = json.loads(event["payload"])
        texts[payload["doc_name"]] = payload.get("text")
        arrived[payload["doc_name"]] = event["day"]

    vendors = {}
    facts_in_order = sorted(
        (f for f in _rows("SELECT * FROM facts WHERE job_id=? AND superseded_by IS NULL", job_id)
         if f["doc_name"] in texts),
        key=lambda f: (arrived[f["doc_name"]], f["doc_name"], f["id"]))
    for fact in facts_in_order:         # the document that arrived later wins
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
            try:
                _doc_text = texts[doc] or reader.read_text(reader.DATA / doc)
            except (FileNotFoundError, OSError):
                _doc_text = ""
            issued = document_date(_doc_text)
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


def live_warnings(approval: dict) -> list:
    """
    Warnings worked out when a human looks, not when the request was made:
    a quote can lapse while an order waits.
    """
    if approval["action_type"] not in ("send_po", "send_commitment"):
        return []
    recipient = json.loads(approval["payload"])["recipient"]
    day = _rows("SELECT COALESCE(MAX(step_number), 0) AS day FROM plan_steps WHERE job_id=?",
                approval["job_id"])[0]["day"]
    return [f"{c['vendor']} quote expired on {c['due_date']} ({c['source_doc']})"
            for c in compute_clocks(approval["job_id"], day)
            if c["name"] == "quote_validity" and c["status"] == "fired"
            and recipient_for(c["vendor"]) == recipient]


def extension_request(vendor: str, clocks: list, energization: date, today: date | None = None):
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
        "review": {"warnings": [
            f"The notice date {notice['due_date']} has passed. Send it now and ask {vendor} to accept it late"
            if today and date.fromisoformat(notice["due_date"]) < today
            else f"Must reach {vendor} by {notice['due_date']}"]},
        "ref": f"storage-extension:{energization.isoformat()}",
    }
