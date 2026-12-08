"""
overseer/mailbox.py — Simulated external transport (a vendor's inbox)

Kept in its own SQLite file: it stands for a system outside Overseer.
It deliberately does NOT reject duplicate keys, so a double send is visible.

A real transport must offer the same two calls. was_delivered() is what makes a
restart safe: a kill can land after a send but before the outbox records it.
"""
import json
import os
import smtplib
import sqlite3
from contextlib import closing
from pathlib import Path
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


class Mailbox:
    def __init__(self, path):
        self.path = str(path)
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS delivered (key TEXT, recipient TEXT, payload TEXT)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_delivered_key ON delivered(key)")

    def _conn(self):
        return sqlite3.connect(self.path)

    def was_delivered(self, key: str) -> bool:
        with closing(self._conn()) as conn:
            return conn.execute("SELECT 1 FROM delivered WHERE key=?", (key,)).fetchone() is not None

    def send(self, key: str, recipient: str, payload: dict):
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO delivered VALUES (?, ?, ?)",
                         (key, recipient, json.dumps(payload)))

    def _forget(self, key: str):
        with closing(self._conn()) as conn, conn:
            conn.execute("DELETE FROM delivered WHERE key=?", (key,))

    def delivered_keys(self) -> list:
        with closing(self._conn()) as conn:
            return [r[0] for r in conn.execute("SELECT key FROM delivered")]


class SmtpMailbox(Mailbox):
    """
    Extends Mailbox: records every delivery in SQLite (idempotency),
    then also sends a real email via SMTP when OVERSEER_SMTP_HOST is set.
    Recipient may be a comma-separated list; every address receives the email.
    If the email fails, the record is removed and the error raised, so the
    outbox keeps the message pending and retries it. Never sending twice wins
    over always sending: a kill between the record and the email loses it.
    """

    def send(self, key: str, recipient: str, payload: dict):
        super().send(key, recipient, payload)   # SQLite first — kill-safe
        try:
            self._smtp(recipient, payload)
        except Exception:
            self._forget(key)
            raise

    def _smtp(self, recipient: str, payload: dict):
        host     = os.getenv("OVERSEER_SMTP_HOST", "")
        user     = os.getenv("OVERSEER_SMTP_USER", "")
        password = os.getenv("OVERSEER_SMTP_PASS", "")
        if not (host and user and password):
            return
        port      = int(os.getenv("OVERSEER_SMTP_PORT", "587"))
        from_addr = os.getenv("OVERSEER_SMTP_FROM", user)

        addresses = [a.strip() for a in recipient.split(",") if a.strip()]
        message   = payload.get("message", "")
        doc       = payload.get("document", "")
        quote     = payload.get("source_quote", "")
        subject   = f"Project Helix – update on {doc}" if doc else "Project Helix – vendor update"

        body = (f"{message}\n\n"
                f"---\nSource document: {doc}\n"
                f"Relevant text: \"{quote}\"\n"
                "(This is an automated message from Overseer. "
                "Do not reply — this address is unmonitored.)")

        msg = MIMEMultipart()
        msg["From"]    = from_addr
        msg["To"]      = ", ".join(addresses)
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP(host, port, timeout=15) as s:
            s.starttls()
            s.login(user, password)
            s.sendmail(from_addr, addresses, msg.as_string())


def transport(path=None) -> Mailbox:
    """The one way to get a sender: real email when OVERSEER_SMTP_HOST is set."""
    path = path or os.getenv("OVERSEER_MAILBOX", str(Path(__file__).parent.parent / "mailbox.db"))
    return SmtpMailbox(path) if os.getenv("OVERSEER_SMTP_HOST") else Mailbox(path)
