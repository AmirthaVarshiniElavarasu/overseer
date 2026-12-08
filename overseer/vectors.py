"""
overseer/vectors.py — ChromaDB collections
Embeddings are always passed in (from llm.embed), so Chroma never downloads a model.
"""
import os
from pathlib import Path

import chromadb
from chromadb.config import Settings

DEFAULT_PATH = Path(__file__).parent.parent / "overseer_chroma"


def get_collections():
    """Return (vendor_docs, facts), creating them if needed."""
    client = chromadb.PersistentClient(
        path=os.getenv("OVERSEER_CHROMA", str(DEFAULT_PATH)),
        settings=Settings(anonymized_telemetry=False),
    )
    return tuple(
        client.get_or_create_collection(name, embedding_function=None)
        for name in ("vendor_docs", "facts")
    )


def query_similar(collection, embed_fn, query_text: str, job_id: str,
                  n_results: int = 8) -> list:
    """
    Return chunks from vendor_docs that are semantically close to query_text.
    Each result is {"text": ..., "vendor": ..., "doc_name": ...}.
    Returns [] if the collection is empty or has no entries for this job.
    """
    total = collection.count()
    if total == 0:
        return []
    # ChromaDB requires n_results <= number of items matching the where clause
    try:
        vector = embed_fn(query_text)
        results = collection.query(
            query_embeddings=[vector],
            n_results=min(n_results, total),
            where={"job_id": job_id},
            include=["documents", "metadatas"])
    except Exception:
        return []
    out = []
    for text, meta in zip(results["documents"][0], results["metadatas"][0]):
        out.append({"text": text, "vendor": meta.get("vendor", ""),
                    "doc_name": meta.get("doc_name", "")})
    return out
