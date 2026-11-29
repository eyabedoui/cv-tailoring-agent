"""Local, owner-scoped persistence for the career workspace."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agent.config import SANDBOX_DIR


def now():
    return datetime.now(timezone.utc).isoformat()


class WorkspaceStore:
    def __init__(self, root=None):
        self.root = Path(root or Path(SANDBOX_DIR) / "workspaces").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS guests (owner TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS entries (
                    owner TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
                    data TEXT NOT NULL, body BLOB, updated TEXT NOT NULL,
                    PRIMARY KEY(owner, kind, id)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "workspace.sqlite3", timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def portal_directory(self, owner):
        # Keep paths below Windows limits in deeply nested checkouts.
        return self.root / hashlib.sha256(owner.encode()).hexdigest()[:32]

    def guest(self, owner, create=False):
        with self.connect() as db:
            if create:
                db.execute("INSERT OR IGNORE INTO guests VALUES (?)", (owner,))
            return db.execute("SELECT 1 FROM guests WHERE owner=?", (owner,)).fetchone() is not None

    def put(self, owner, kind, key, data, body=None):
        with self.connect() as db:
            db.execute(
                """INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(owner, kind, id) DO UPDATE SET data=excluded.data,
                   body=COALESCE(excluded.body, entries.body), updated=excluded.updated""",
                (owner, kind, key, json.dumps(data), body, now()),
            )
        return key

    def get(self, owner, kind, key):
        with self.connect() as db:
            row = db.execute(
                "SELECT data FROM entries WHERE owner=? AND kind=? AND id=?",
                (owner, kind, key),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, owner, kind):
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, data, updated FROM entries WHERE owner=? AND kind=? ORDER BY updated DESC",
                (owner, kind),
            ).fetchall()
        return [{"id": key, "updated": updated, **json.loads(data)} for key, data, updated in rows]

    def delete(self, owner, kind, key):
        with self.connect() as db:
            return db.execute(
                "DELETE FROM entries WHERE owner=? AND kind=? AND id=?", (owner, kind, key)
            ).rowcount > 0

    def document(self, owner, key):
        with self.connect() as db:
            row = db.execute(
                "SELECT data, body FROM entries WHERE owner=? AND kind='document' AND id=?",
                (owner, key),
            ).fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    def new_conversation(self, owner):
        key = uuid4().hex
        self.put(owner, "conversation", key, {"title": "New conversation", "events": [], "state": {}})
        return key
