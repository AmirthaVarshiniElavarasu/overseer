"""
overseer/llm.py — Local LLM calls via ollama
Rule 9: planner=qwen2.5:14b, specialists=gemma4:e4b, embeddings=nomic-embed-text
Rule 10: Demo mode caches every call by hash(prompt)
"""
import hashlib
import json
import os
from pathlib import Path

import ollama

DEMO_MODE = os.getenv("OVERSEER_DEMO", "0") == "1"
CACHE_FILE = Path(__file__).parent.parent / "demo_cache" / "cache.json"

PLANNER_MODEL = "qwen2.5:14b"
SPECIALIST_MODEL = "gemma4:e4b"
EMBED_MODEL = "nomic-embed-text"
# Rule 10: fixed seed and zero temperature for repeatable output
OPTIONS = {"seed": int(os.getenv("OVERSEER_SEED", "42")), "temperature": 0,
           "num_ctx": 8192}  # large enough that documents are not cut off


def _cache_key(model: str, prompt: str) -> str:
    return hashlib.sha256((model + prompt).encode()).hexdigest()


def _load_cache() -> dict:
    if CACHE_FILE.exists():
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    return {}


def _save_cache(cache: dict):
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename, so a kill cannot leave a half-written cache.
    tmp = CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    os.replace(tmp, CACHE_FILE)


def call_planner(prompt: str, json_mode: bool = False) -> str:
    """Call qwen2.5:14b. In demo mode, returns cached response."""
    key = _cache_key(PLANNER_MODEL, prompt)
    if DEMO_MODE:
        cache = _load_cache()
        if key in cache:
            return cache[key]

    response = ollama.chat(
        model=PLANNER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        options=OPTIONS,
        format="json" if json_mode else None,
    )
    result = response["message"]["content"]

    if DEMO_MODE:
        cache = _load_cache()
        cache[key] = result
        _save_cache(cache)

    return result


def call_specialist(prompt: str, json_mode: bool = False) -> str:
    """Call gemma4:e4b. In demo mode, returns cached response."""
    key = _cache_key(SPECIALIST_MODEL, prompt)
    if DEMO_MODE:
        cache = _load_cache()
        if key in cache:
            return cache[key]

    response = ollama.chat(
        model=SPECIALIST_MODEL,
        messages=[{"role": "user", "content": prompt}],
        options=OPTIONS,
        format="json" if json_mode else None,
        think=False,  # extraction does not need reasoning, and it is much slower
    )
    result = response["message"]["content"]

    if DEMO_MODE:
        cache = _load_cache()
        cache[key] = result
        _save_cache(cache)

    return result


def embed(text: str) -> list[float]:
    """Embed text with nomic-embed-text. No caching — embeddings are deterministic."""
    response = ollama.embeddings(model=EMBED_MODEL, prompt=text)
    return response["embedding"]
