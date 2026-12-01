import pytest

from overseer.db import init_db


@pytest.fixture(autouse=True)
def temp_state(tmp_path, monkeypatch):
    """Every test gets its own database. Tests never touch the real overseer.db."""
    monkeypatch.setenv("OVERSEER_DB", str(tmp_path / "overseer.db"))
    monkeypatch.setenv("OVERSEER_CHROMA", str(tmp_path / "chroma"))
    init_db()
    return tmp_path
