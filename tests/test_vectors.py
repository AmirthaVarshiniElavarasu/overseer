"""ChromaDB query_similar and X-Ray semantic search integration."""
import pytest

from overseer.vectors import get_collections, query_similar
from tests.fakes import fake_embed


def _store(collection, doc_id, text, vendor, job_id):
    collection.upsert(
        ids=[doc_id],
        documents=[text],
        embeddings=[fake_embed(text)],
        metadatas=[{"vendor": vendor, "doc_name": "test.pdf",
                    "chunk": 0, "job_id": job_id}])


def test_query_similar_empty_collection_returns_empty():
    vendor_docs, _ = get_collections()
    result = query_similar(vendor_docs, fake_embed, "sub-supplier factory", "j1")
    assert result == []


def test_query_similar_returns_stored_chunks():
    vendor_docs, _ = get_collections()
    _store(vendor_docs, "chunk-1", "Circuit breaker sourced from TEST-SUB-A",
           "TEST-VENDOR-B", "j1")
    results = query_similar(vendor_docs, fake_embed, "sub-supplier factory", "j1")
    assert len(results) >= 1
    assert any("TEST-SUB-A" in r["text"] for r in results)


def test_query_similar_filters_by_job_id():
    vendor_docs, _ = get_collections()
    _store(vendor_docs, "chunk-job1", "Core wound by TEST-SUB-A", "TEST-VENDOR-D", "job1")
    _store(vendor_docs, "chunk-job2", "Core wound by TEST-SUB-B", "TEST-VENDOR-D", "job2")
    results = query_similar(vendor_docs, fake_embed, "sub-supplier", "job1")
    texts = [r["text"] for r in results]
    assert any("TEST-SUB-A" in t for t in texts)
    assert not any("TEST-SUB-B" in t for t in texts)


def test_query_similar_result_has_required_keys():
    vendor_docs, _ = get_collections()
    _store(vendor_docs, "chunk-keys", "Transformer core by TEST-SUB-A",
           "TEST-VENDOR-D", "j_keys")
    results = query_similar(vendor_docs, fake_embed, "transformer sub-supplier", "j_keys")
    assert results
    r = results[0]
    assert "text" in r and "vendor" in r and "doc_name" in r


def test_find_links_uses_chroma_when_no_regex_match():
    """
    If the SUB regex doesn't match raw text but ChromaDB returns a relevant chunk,
    the link is still found when semantic search is enabled.
    """
    from overseer.xray import find_links
    vendor_docs, _ = get_collections()
    # Store a chunk about a sub-supplier (regex will also catch this in raw text via event,
    # but here we test the semantic path by ensuring the collection is populated)
    _store(vendor_docs, "sem-chunk",
           "Main transformer core wound by Bharatiya-Controls in their dedicated facility",
           "TEST-VENDOR-D", "j_sem")
    # find_links with no events in DB → empty results from regex, but semantic hits
    links = find_links("j_sem", 0, embed=fake_embed, vendor_docs=vendor_docs)
    assert any(lnk["sub"] == "Bharatiya-Controls" for lnk in links)
