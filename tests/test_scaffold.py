"""P1: database and ChromaDB initialise correctly."""
from overseer.db import get_conn, init_db
from overseer.vectors import get_collections

TABLES = {"jobs", "plan_steps", "events", "facts", "decisions", "decision_facts",
          "clocks", "outbox", "approvals", "action_log"}


def test_all_tables_exist_and_init_is_repeatable():
    init_db()
    init_db()
    conn = get_conn()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert TABLES <= names


def test_chroma_collections_persist():
    docs, facts = get_collections()
    docs.upsert(ids=["c1"], documents=["Breaker by TEST-SUB-A"], embeddings=[[1.0, 0.0]],
                metadatas=[{"vendor": "TEST-VENDOR-B"}])
    docs, facts = get_collections()
    assert docs.name == "vendor_docs" and facts.name == "facts"
    assert docs.count() == 1
