"""
scripts/add_users_table.py — create the users table in overseer.db.

Adds the users table and indexes without touching any existing table.
Safe to run multiple times (CREATE IF NOT EXISTS).

    python scripts/add_users_table.py
    python scripts/add_users_table.py --create-admin
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from overseer.db import get_conn


USERS_DDL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','manager','junior')),
    reports_to TEXT REFERENCES users(id),
    password_hash TEXT NOT NULL,
    setup_token TEXT,
    setup_token_expires TEXT,
    setup_token_attempts INTEGER DEFAULT 0,
    created_at TEXT,
    created_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
    ON users(username);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_setup_token
    ON users(setup_token) WHERE setup_token IS NOT NULL;
"""


def migrate():
    conn = get_conn()
    conn.executescript(USERS_DDL)
    conn.commit()
    conn.close()
    print("users table ready.")


def main():
    parser = argparse.ArgumentParser(description="Create the users table in overseer.db")
    parser.add_argument("--create-admin", action="store_true",
                        help="Create a first admin user and print the setup URL")
    parser.add_argument("--username", default="admin",
                        help="Admin username (default: admin)")
    args = parser.parse_args()

    migrate()

    if args.create_admin:
        from overseer.auth import create_user, users_exist
        if users_exist():
            print("Users already exist — skipping admin creation.")
            return
        user_id, token = create_user(args.username, "admin", None, "bootstrap")
        print(f"Admin user '{args.username}' created.")
        print(f"Setup URL: http://127.0.0.1:8000/setup?token={token}")
        print("Share this URL with the admin user to set their password.")


if __name__ == "__main__":
    main()
