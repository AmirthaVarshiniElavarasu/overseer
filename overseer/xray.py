"""
overseer/xray.py — X-Ray / Common Cause (P8)

Which companies do several of our vendors depend on? Names come from verified
facts, backed by an exact scan of the documents in case the model missed one.
Matching is exact (Rule 1): a differently spelled or unnamed factory is not
found. Disruption length and probability are ASSUMPTIONS.
"""
import json
import os
import re
from datetime import date, timedelta

import networkx as nx
import numpy as np

from overseer import reader
from overseer.db import get_conn
from overseer.forecast import (DELAY_COST_PER_DAY_INR, MITIGATION_COST_INR,
                               value_of_information)
from overseer.specialists import ENERGIZATION

_SUB_RAW = os.getenv("OVERSEER_SUB_PATTERN",
                     r"Bharatiya-Controls|Indus-Pumps|National-Coatings|Rajputana-Steel")
SUB = re.compile(rf"\b(?:{_SUB_RAW})\b")
DISRUPTION_DAYS = 56
DISRUPTION_PROBABILITY = 0.2


def _rows(sql, *args) -> list:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def find_links(job_id: str, day: int, embed=None, vendor_docs=None) -> list:
    """
    One (vendor, supplier) link per document line, from documents up to this day.
    When embed and vendor_docs are provided, also runs a semantic search through
    ChromaDB for chunks about sub-suppliers, catching references the regex misses.
    """
    from overseer.vectors import query_similar

    docs, links = {}, {}
    for event in _rows("SELECT vendor, payload FROM events WHERE job_id=? AND day<=?"
                       " AND event_type='document_received' ORDER BY day, id", job_id, day):
        payload = json.loads(event["payload"])
        docs[payload["doc_name"]] = (event["vendor"], payload.get("text"))

    def add(vendor, sub, doc, quote):
        links.setdefault((vendor, sub, doc),
                         {"vendor": vendor, "sub": sub, "doc_name": doc, "source_text": quote})

    for fact in _rows("SELECT * FROM facts WHERE job_id=? AND field='sub_supplier'"
                      " AND superseded_by IS NULL ORDER BY id", job_id):
        if fact["doc_name"] in docs:
            add(fact["vendor"], fact["value"], fact["doc_name"], fact["source_text"])
    for name, (vendor, text) in docs.items():
        try:
            _doc_text = text or reader.read_text(reader.DATA / name)
        except (FileNotFoundError, OSError):
            _doc_text = ""
        for line in _doc_text.splitlines():
            for sub in SUB.findall(line):
                add(vendor, sub, name, " ".join(line.split()))

    # semantic pass: find chunks about sub-suppliers that the regex may have missed
    if embed and vendor_docs:
        query = "sub-supplier manufacturer component made by another company factory"
        for chunk in query_similar(vendor_docs, embed, query, job_id, n_results=10):
            for sub in SUB.findall(chunk["text"]):
                add(chunk["vendor"], sub, chunk["doc_name"],
                    " ".join(chunk["text"].split())[:200])

    return [links[key] for key in sorted(links)]


def build_graph(links: list) -> nx.Graph:
    graph = nx.Graph()
    for link in links:
        graph.add_node(link["vendor"], kind="vendor")
        graph.add_node(link["sub"], kind="sub")
        graph.add_edge(link["vendor"], link["sub"])
    return graph


def shared_suppliers(graph: nx.Graph) -> dict:
    """supplier -> the vendors that depend on it, where there are two or more."""
    return {node: sorted(graph.neighbors(node))
            for node, kind in sorted(graph.nodes(data="kind"))
            if kind == "sub" and graph.degree(node) > 1}


def joint_risk(vendors: list, forecasts: list, disruption_days=DISRUPTION_DAYS,
               probability=DISRUPTION_PROBABILITY, day_cost=DELAY_COST_PER_DAY_INR,
               mitigation_cost=MITIGATION_COST_INR) -> dict:
    """
    If the shared supplier stops, every linked order slips together, so the
    project is late by the worst of them, not by their sum.
    """
    dates = {f["vendor"]: f["adjusted_date"] for f in forecasts}
    known = [date.fromisoformat(dates[v]) for v in vendors if dates.get(v)]
    result = {"unforecastable": [v for v in vendors if not dates.get(v)],
              "late_days_if_disrupted": None, "question_value_inr": None}
    if not known:
        return result

    def late(extra):
        return max(0, max((d + timedelta(days=extra) - ENERGIZATION).days for d in known))

    runs = 100
    hit = round(probability * runs)
    scenarios = np.array([late(disruption_days)] * hit + [late(0)] * (runs - hit))
    result.update(late_days_if_disrupted=late(disruption_days),
                  question_value_inr=value_of_information(scenarios, day_cost, mitigation_cost))
    return result


def analyse(job_id: str, day: int, forecasts: list,
            embed=None, vendor_docs=None) -> tuple:
    """(shared suppliers with evidence and risk, all links)."""
    links = find_links(job_id, day, embed=embed, vendor_docs=vendor_docs)
    shared = []
    for sub, vendors in shared_suppliers(build_graph(links)).items():
        shared.append({"sub": sub, "vendors": vendors,
                       "evidence": [link for link in links if link["sub"] == sub],
                       **joint_risk(vendors, forecasts)})
    return shared, links


def capacity_question(sub: str, evidence: dict) -> dict:
    """To one vendor, quoting only that vendor's own document."""
    return {"document": evidence["doc_name"], "source_quote": evidence["source_text"],
            "message": (
                f"Regarding {evidence['doc_name']}, which states: "
                f"\"{evidence['source_text']}\" Please confirm the capacity and schedule of "
                f"{sub} for our order, and any alternative source. "
                "This is a question only, not an order or an approval.")}
