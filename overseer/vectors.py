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
