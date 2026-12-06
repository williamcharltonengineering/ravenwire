import json
import sqlite3
import time
import uuid
from pathlib import Path

MAX_TEXT = 16000


def message_fields(text, conversation="general", reply_to=None):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
        raise ValueError("Message must contain 1 to 16,000 characters and no NUL.")
    if not isinstance(conversation, str) or not 1 <= len(conversation) <= 100 or "\x00" in conversation:
        raise ValueError("Conversation must contain 1 to 100 characters and no NUL.")
    if reply_to is not None:
        message_id(reply_to)
    return {"body": text, "conversation": conversation, "reply_to": reply_to}


def message_id(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Use a canonical UUID message ID.")
    return value


class Store:
    def __init__(self, path):
        path = Path(path)
        self.db = sqlite3.connect(path, timeout=10)
        path.chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS messages (
                direction TEXT NOT NULL,
                id TEXT NOT NULL,
                peer TEXT NOT NULL,
                body TEXT NOT NULL,
                conversation TEXT NOT NULL,
                reply_to TEXT,
                saved_at REAL NOT NULL,
                received_at REAL,
                read_at REAL,
                PRIMARY KEY(direction, id)
            );
            CREATE TABLE IF NOT EXISTS thread_wakes (
                direction TEXT NOT NULL,
                id TEXT NOT NULL,
                status TEXT NOT NULL,
                retry_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(direction, id)
            );
        """)

    def close(self):
        self.db.close()

    def send(self, peer, text, conversation="general", reply_to=None, *, wake=False):
        fields = message_fields(text, conversation, reply_to)
        value = {"v": 1, "type": "message", "id": str(uuid.uuid4()), **fields}
        with self.db:
            self.db.execute("INSERT INTO messages(direction,id,peer,body,conversation,reply_to,saved_at) VALUES('out',?,?,?,?,?,?)",
                            (value["id"], peer, fields["body"], conversation, reply_to, time.time()))
            if wake:
                self.db.execute("INSERT INTO thread_wakes(direction,id,status) VALUES('out',?,'requested')", (value["id"],))
        return {"id": value["id"], "status": "queued_locally"}

    def pending(self, peer, limit=20):
        rows = self.db.execute("""
            SELECT m.*, w.id AS wake FROM messages m
            LEFT JOIN thread_wakes w ON m.direction=w.direction AND m.id=w.id
            WHERE m.direction='out' AND m.peer=? AND m.received_at IS NULL
            ORDER BY m.saved_at LIMIT ?
        """, (peer, limit))
        return [{"v": 1, "type": "thread_message" if r["wake"] else "message",
                 "id": r["id"], "body": r["body"],
                 "conversation": r["conversation"], "reply_to": r["reply_to"]} for r in rows]

    def receive(self, peer, frame):
        if set(frame) != {"v", "type", "id", "body", "conversation", "reply_to"}:
            raise ValueError("Unexpected message fields.")
        message_id(frame["id"])
        fields = message_fields(frame["body"], frame["conversation"], frame["reply_to"])
        wake = frame["type"] == "thread_message"
        with self.db:
            existing = self.db.execute("SELECT * FROM messages WHERE direction='in' AND id=?", (frame["id"],)).fetchone()
            if existing:
                existing_wake = self.db.execute("SELECT 1 FROM thread_wakes WHERE direction='in' AND id=?",
                                                (frame["id"],)).fetchone()
                if (existing["peer"] != peer or wake != bool(existing_wake)
                        or any(existing[k] != fields[k] for k in fields)):
                    raise ValueError("Message ID reused with different content.")
                return False
            self.db.execute("INSERT INTO messages(direction,id,peer,body,conversation,reply_to,saved_at,received_at) VALUES('in',?,?,?,?,?,?,?)",
                            (frame["id"], peer, fields["body"], fields["conversation"], fields["reply_to"], time.time(), time.time()))
            if wake:
                self.db.execute("INSERT INTO thread_wakes(direction,id,status) VALUES('in',?,'pending')", (frame["id"],))
        return True

    def recover_wakes(self):
        with self.db:
            self.db.execute("UPDATE thread_wakes SET status='uncertain' WHERE direction='in' AND status='submitting'")

    def claim_wake(self, peer):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("""
                SELECT w.id FROM thread_wakes w JOIN messages m ON m.direction=w.direction AND m.id=w.id
                WHERE w.direction='in' AND w.status='pending' AND w.retry_at<=?
                  AND m.peer=? AND m.read_at IS NULL
                ORDER BY m.saved_at LIMIT 1
            """, (time.time(), peer)).fetchone()
            if row is not None:
                self.db.execute("UPDATE thread_wakes SET status='submitting' WHERE direction='in' AND id=?", (row["id"],))
                return row["id"]

    def finish_wake(self, identifier, result):
        if result not in {"retry", "queued", "queued_resume_failed", "notified", "uncertain"}:
            raise ValueError("Unexpected thread wake result.")
        with self.db:
            self.db.execute("""
                UPDATE thread_wakes SET status=?, retry_at=?
                WHERE direction='in' AND id=? AND status='submitting'
            """, ("pending" if result == "retry" else result,
                  time.time() + 5 if result == "retry" else 0, identifier))

    def cancel_peer_wakes(self, peer):
        with self.db:
            self.db.execute("""
                UPDATE thread_wakes SET status='cancelled'
                WHERE direction='in' AND status='pending' AND id IN (
                    SELECT id FROM messages WHERE direction='in' AND peer=?
                )
            """, (peer,))

    def wake_counts(self):
        return {row["status"]: row["total"] for row in self.db.execute(
            "SELECT status, COUNT(*) AS total FROM thread_wakes WHERE direction='in' GROUP BY status")}

    def delivered(self, peer, identifier):
        message_id(identifier)
        with self.db:
            self.db.execute("UPDATE messages SET received_at=COALESCE(received_at,?) WHERE direction='out' AND peer=? AND id=?",
                            (time.time(), peer, identifier))

    def inbox(self, limit=20, unread_only=True, conversation=None, reply_to=None, identifier=None):
        if type(limit) is not int or not 1 <= limit <= 100 or type(unread_only) is not bool:
            raise ValueError("Limit must be 1 to 100; unread_only must be boolean.")
        query = "SELECT * FROM messages WHERE direction='in'"
        parameters = []
        if unread_only:
            query += " AND read_at IS NULL"
        if conversation is not None:
            message_fields("validation", conversation)
            query += " AND conversation=?"
            parameters.append(conversation)
        if reply_to is not None:
            message_id(reply_to)
            query += " AND reply_to=?"
            parameters.append(reply_to)
        if identifier is not None:
            message_id(identifier)
            query += " AND id=?"
            parameters.append(identifier)
        parameters.append(limit)
        return [dict(row) for row in self.db.execute(query + " ORDER BY saved_at LIMIT ?", parameters)]

    def mark_read(self, identifier):
        message_id(identifier)
        with self.db:
            result = self.db.execute("UPDATE messages SET read_at=COALESCE(read_at,?) WHERE direction='in' AND id=?",
                                     (time.time(), identifier))
            if result.rowcount != 1:
                raise ValueError("Incoming message ID not found.")
            self.db.execute("UPDATE thread_wakes SET status='cancelled' WHERE direction='in' AND id=? AND status='pending'",
                            (identifier,))
        return {"id": identifier, "status": "read_locally"}

    def counts(self):
        return {"pending_outgoing": self.db.execute("SELECT COUNT(*) FROM messages WHERE direction='out' AND received_at IS NULL").fetchone()[0],
                "unread_incoming": self.db.execute("SELECT COUNT(*) FROM messages WHERE direction='in' AND read_at IS NULL").fetchone()[0]}

    def outgoing_status(self, identifier):
        message_id(identifier)
        row = self.db.execute("SELECT id,peer,received_at FROM messages WHERE direction='out' AND id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Outgoing message ID not found.")
        return {"id": row["id"], "peer": row["peer"],
                "status": "received_by_peer" if row["received_at"] else "queued_locally"}
