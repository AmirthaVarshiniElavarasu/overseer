"""
overseer/mailbox.py — Simulated external transport (a vendor's inbox)

Kept in its own SQLite file: it stands for a system outside Overseer.
It deliberately does NOT reject duplicate keys, so a double send is visible.

A real transport must offer the same two calls. was_delivered() is what makes a
restart safe: a kill can land after a send but before the outbox records it.
"""
import json
import sqlite3
from contextlib import closing


class Mailbox:
    def __init__(self, path):
        self.path = str(path)
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS delivered (key TEXT, recipient TEXT, payload TEXT)"
            )

    def _conn(self):
        return sqlite3.connect(self.path)

    def was_delivered(self, key: str) -> bool:
        with closing(self._conn()) as conn:
            return conn.execute("SELECT 1 FROM delivered WHERE key=?", (key,)).fetchone() is not None

    def send(self, key: str, recipient: str, payload: dict):
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO delivered VALUES (?, ?, ?)",
                         (key, recipient, json.dumps(payload)))

    def delivered_keys(self) -> list:
        with closing(self._conn()) as conn:
            return [r[0] for r in conn.execute("SELECT key FROM delivered")]
