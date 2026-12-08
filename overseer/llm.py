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
# The saved replies were made with seed 42; another seed gets its own, initially empty, cache.
_SEED = int(os.getenv("OVERSEER_SEED", "42"))
CACHE_FILE = Path(os.getenv("OVERSEER_DEMO_CACHE", str(
    Path(__file__).parent.parent / "demo_cache" / ("cache.json" if _SEED == 42 else f"cache-seed{_SEED}.json"))))
EMBED_CACHE_FILE = CACHE_FILE.with_name("embeddings.json")      # embeddings do not depend on the seed
TIMEOUT = float(os.getenv("OVERSEER_LLM_TIMEOUT", "300"))   # seconds; a hung server must not hang a job


def make_client(host: str | None = None, timeout: float = TIMEOUT) -> ollama.Client:
    return ollama.Client(host=host, timeout=timeout)


_client = make_client()
_embed_cache = None

PLANNER_MODEL = "qwen2.5:14b"
SPECIALIST_MODEL = "gemma4:e4b"
EMBED_MODEL = "nomic-embed-text"
# Rule 10: fixed seed and zero temperature for repeatable output
OPTIONS = {"seed": _SEED, "temperature": 0,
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

    response = _client.chat(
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

    response = _client.chat(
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


def call_vision(image_bytes: bytes, prompt: str | None = None,
                mime_type: str = "image/png") -> str:
    """Call gemma4:e4b with an image for visual analysis/OCR."""
    import base64
    if prompt is None:
        prompt = (
            "You are analyzing a document image for a procurement project. "
            "Extract and describe: any text visible, vendor names, prices, dates, "
            "quantities, specifications, or key information. Be concise and factual."
        )
    b64 = base64.b64encode(image_bytes).decode()
    key = _cache_key(SPECIALIST_MODEL, prompt + b64[:64])
    if DEMO_MODE:
        cache = _load_cache()
        if key in cache:
            return cache[key]
    response = _client.chat(
        model=SPECIALIST_MODEL,
        messages=[{"role": "user", "content": prompt, "images": [b64]}],
        options=OPTIONS,
        think=False,
    )
    result = response["message"]["content"]
    if DEMO_MODE:
        cache = _load_cache()
        cache[key] = result
        _save_cache(cache)
    return result


_whisper_model = None  # cached after first load


def transcribe_audio(audio_bytes: bytes, fmt: str = "webm") -> str:
    """Transcribe audio locally using faster-whisper (tiny model, CPU, fully offline)."""
    global _whisper_model
    import os, tempfile

    # Put imageio-ffmpeg's bundled binary on PATH so whisper can find it
    try:
        import imageio_ffmpeg as _iff
        _ffdir = os.path.dirname(_iff.get_ffmpeg_exe())
        if _ffdir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = _ffdir + os.pathsep + os.environ.get("PATH", "")
    except ImportError:
        pass

    from faster_whisper import WhisperModel
    if _whisper_model is None:
        _whisper_model = WhisperModel(
            os.getenv("OVERSEER_WHISPER_MODEL", "tiny"),
            device="cpu", compute_type="int8",
        )

    suffix = f".{fmt.lstrip('.')}" or ".webm"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(audio_bytes)
        tmp = f.name
    try:
        segs, _ = _whisper_model.transcribe(tmp, language="en", beam_size=1)
        return " ".join(s.text.strip() for s in segs).strip()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def embed(text: str) -> list[float]:
    """Embed text with nomic-embed-text. Demo mode reads and fills demo_cache/embeddings.json,
    so a demo runs with no model server at all once the cache is filled."""
    global _embed_cache
    key = _cache_key(EMBED_MODEL, text)
    if DEMO_MODE:
        if _embed_cache is None:
            _embed_cache = (json.loads(EMBED_CACHE_FILE.read_text(encoding="utf-8"))
                            if EMBED_CACHE_FILE.exists() else {})
        if key in _embed_cache:
            return _embed_cache[key]
    vector = _client.embeddings(model=EMBED_MODEL, prompt=text)["embedding"]
    if DEMO_MODE:
        _embed_cache[key] = vector
        tmp = EMBED_CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_embed_cache), encoding="utf-8")
        os.replace(tmp, EMBED_CACHE_FILE)
    return vector
