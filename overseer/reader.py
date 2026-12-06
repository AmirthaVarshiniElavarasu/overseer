"""
overseer/reader.py — Step 1, Read: extract text, chunk it, store it in ChromaDB.
Chunk sizes count words, as a stand-in for tokens.
"""
import os
from functools import lru_cache
from pathlib import Path

import pdfplumber
from docx import Document

DATA = Path(__file__).parent.parent / "data" / os.getenv("OVERSEER_DATA_DIR", "helix")


def read_text(path) -> str:
    """Cached until the file changes: parsing a PDF is slow."""
    path = Path(path)
    return _parse(path, path.stat().st_mtime_ns)


@lru_cache(maxsize=256)
def _parse(path: Path, modified: int) -> str:
    if path.suffix == ".pdf":
        with pdfplumber.open(path) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    if path.suffix == ".docx":
        return "\n".join(p.text for p in Document(path).paragraphs)
    return path.read_text(encoding="utf-8")


def chunk(text: str, size: int = 500, overlap: int = 50) -> list:
    words = text.split()
    step = size - overlap
    return [" ".join(words[i:i + size]) for i in range(0, max(len(words) - overlap, 1), step)]


def store(collection, embed, job_id: str, event: dict):
    """Safe to repeat: chunk ids are fixed, so upsert overwrites."""
    pieces = chunk(event["text"])
    name = event["doc_name"]
    collection.upsert(
        ids=[f"{job_id}:{name}:{i}" for i in range(len(pieces))],
        documents=pieces,
        embeddings=[embed(p) for p in pieces],
        metadatas=[{"vendor": event["vendor"], "doc_name": name, "job_id": job_id,
                    "doc_type": name.split("_")[0]} for _ in pieces],
    )
