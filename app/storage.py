"""Persistent dual storage (SQLite WAL default or PostgreSQL via DATABASE_URL) with encrypted payloads."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

_STORAGE_LOGGER = logging.getLogger("serenemind-ai.storage")


@dataclass(frozen=True)
class UserRow:
    id: str
    email: str
    full_name: str
    password_hash: str
    created_at: str


@dataclass(frozen=True)
class EncryptedChatRow:
    id: str
    user_id: str
    user_cipher: str
    bot_cipher: str
    emotion: str
    crisis: bool
    source: str
    created_at: str


@dataclass(frozen=True)
class EncryptedMoodRow:
    id: str
    user_id: str
    mood_score: int
    anxiety_score: int
    energy_score: int
    tags: list[str]
    note_cipher: str
    created_at: str


class StorageBackend(Protocol):
    def migrate(self) -> None: ...
    def ping(self) -> None: ...
    def close(self) -> None: ...
    def create_user(self, email: str, full_name: str, password_hash: str) -> UserRow: ...
    def get_user_by_email(self, email: str) -> UserRow | None: ...
    def get_user_by_id(self, user_id: str) -> UserRow | None: ...
    def save_message(
        self,
        user_id: str,
        user_cipher: str,
        bot_cipher: str,
        emotion: str,
        crisis: bool,
        source: str,
    ) -> EncryptedChatRow: ...
    def list_messages(self, user_id: str, limit: int = 50) -> list[EncryptedChatRow]: ...
    def clear_messages(self, user_id: str) -> int: ...
    def save_mood(
        self,
        user_id: str,
        mood_score: int,
        anxiety_score: int,
        energy_score: int,
        tags: list[str],
        note_cipher: str,
    ) -> EncryptedMoodRow: ...
    def list_moods(self, user_id: str, limit: int = 30) -> list[EncryptedMoodRow]: ...
    def delete_mood(self, mood_id: str, user_id: str) -> bool: ...


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SqliteStorage:
    def __init__(self, db_path: str) -> None:
        self._lock = threading.RLock()
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

    def migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    user_cipher TEXT NOT NULL,
                    bot_cipher TEXT NOT NULL,
                    emotion TEXT NOT NULL,
                    crisis INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_user_created ON messages(user_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS mood_checkins (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    mood_score INTEGER NOT NULL,
                    anxiety_score INTEGER NOT NULL,
                    energy_score INTEGER NOT NULL,
                    tags_json TEXT NOT NULL,
                    note_cipher TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mood_user_created ON mood_checkins(user_id, created_at DESC);
                """
            )
            self._conn.commit()

    def ping(self) -> None:
        with self._lock:
            self._conn.execute("SELECT 1").fetchone()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def create_user(self, email: str, full_name: str, password_hash: str) -> UserRow:
        row = UserRow(
            id=f"usr_{uuid.uuid4().hex[:16]}",
            email=email.strip().lower(),
            full_name=full_name.strip(),
            password_hash=password_hash,
            created_at=_now_iso(),
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO users (id, email, full_name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (row.id, row.email, row.full_name, row.password_hash, row.created_at),
            )
            self._conn.commit()
        return row

    def get_user_by_email(self, email: str) -> UserRow | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, email, full_name, password_hash, created_at FROM users WHERE email = ?",
                (email.strip().lower(),),
            ).fetchone()
        return UserRow(cur["id"], cur["email"], cur["full_name"], cur["password_hash"], cur["created_at"]) if cur else None

    def get_user_by_id(self, user_id: str) -> UserRow | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, email, full_name, password_hash, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return UserRow(cur["id"], cur["email"], cur["full_name"], cur["password_hash"], cur["created_at"]) if cur else None

    def save_message(
        self,
        user_id: str,
        user_cipher: str,
        bot_cipher: str,
        emotion: str,
        crisis: bool,
        source: str,
    ) -> EncryptedChatRow:
        row = EncryptedChatRow(
            id=f"msg_{uuid.uuid4().hex[:16]}",
            user_id=user_id,
            user_cipher=user_cipher,
            bot_cipher=bot_cipher,
            emotion=emotion,
            crisis=crisis,
            source=source,
            created_at=_now_iso(),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO messages (id, user_id, user_cipher, bot_cipher, emotion, crisis, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (row.id, row.user_id, row.user_cipher, row.bot_cipher, row.emotion, 1 if row.crisis else 0, row.source, row.created_at),
            )
            self._conn.commit()
        return row

    def list_messages(self, user_id: str, limit: int = 50) -> list[EncryptedChatRow]:
        safe_limit = max(1, min(limit, 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, user_id, user_cipher, bot_cipher, emotion, crisis, source, created_at
                FROM messages WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?
                """,
                (user_id, safe_limit),
            ).fetchall()
        # Query fetches the newest N turns; reverse to return chronological order.
        rows.reverse()
        return [
            EncryptedChatRow(
                id=r["id"],
                user_id=r["user_id"],
                user_cipher=r["user_cipher"],
                bot_cipher=r["bot_cipher"],
                emotion=r["emotion"],
                crisis=bool(r["crisis"]),
                source=r["source"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def clear_messages(self, user_id: str) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
            self._conn.commit()
            return int(cur.rowcount or 0)

    def save_mood(
        self,
        user_id: str,
        mood_score: int,
        anxiety_score: int,
        energy_score: int,
        tags: list[str],
        note_cipher: str,
    ) -> EncryptedMoodRow:
        row = EncryptedMoodRow(
            id=f"mood_{uuid.uuid4().hex[:16]}",
            user_id=user_id,
            mood_score=mood_score,
            anxiety_score=anxiety_score,
            energy_score=energy_score,
            tags=list(tags),
            note_cipher=note_cipher,
            created_at=_now_iso(),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO mood_checkins (id, user_id, mood_score, anxiety_score, energy_score, tags_json, note_cipher, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (row.id, row.user_id, row.mood_score, row.anxiety_score, row.energy_score, json.dumps(row.tags), row.note_cipher, row.created_at),
            )
            self._conn.commit()
        return row

    def list_moods(self, user_id: str, limit: int = 30) -> list[EncryptedMoodRow]:
        safe_limit = max(1, min(limit, 100))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, user_id, mood_score, anxiety_score, energy_score, tags_json, note_cipher, created_at
                FROM mood_checkins WHERE user_id = ? ORDER BY created_at DESC LIMIT ?
                """,
                (user_id, safe_limit),
            ).fetchall()
        return [
            EncryptedMoodRow(
                id=r["id"],
                user_id=r["user_id"],
                mood_score=int(r["mood_score"]),
                anxiety_score=int(r["anxiety_score"]),
                energy_score=int(r["energy_score"]),
                tags=json.loads(r["tags_json"]),
                note_cipher=r["note_cipher"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def delete_mood(self, mood_id: str, user_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM mood_checkins WHERE id = ? AND user_id = ?", (mood_id, user_id))
            self._conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)


class PostgresStorage:
    """PostgreSQL backend opening per-operation rolled-back transactions to survive network/constraint faults."""

    def __init__(self, database_url: str, ssl: bool = False, *, connect_fn=None) -> None:
        self._dsn = database_url
        self._ssl = ssl
        self._connect_fn = connect_fn

    def _connect(self):
        if self._connect_fn is not None:
            return self._connect_fn(self._dsn)
        import psycopg  # type: ignore[import-not-found]
        from psycopg.rows import dict_row  # type: ignore[import-not-found]

        kwargs = {"sslmode": "require"} if self._ssl else {}
        return psycopg.connect(self._dsn, row_factory=dict_row, autocommit=False, **kwargs)

    def _run_tx(self, fn):
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                result = fn(cur)
            conn.commit()
            return result
        except Exception:
            try:
                conn.rollback()
            except Exception as rb_exc:
                _STORAGE_LOGGER.warning("postgres rollback failed: %s", rb_exc)
            raise
        finally:
            try:
                conn.close()
            except Exception as cl_exc:
                _STORAGE_LOGGER.warning("postgres close failed: %s", cl_exc)

    def migrate(self) -> None:
        def op(cur):
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    user_cipher TEXT NOT NULL,
                    bot_cipher TEXT NOT NULL,
                    emotion TEXT NOT NULL,
                    crisis BOOLEAN NOT NULL DEFAULT FALSE,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_user_created ON messages(user_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS mood_checkins (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    mood_score INTEGER NOT NULL,
                    anxiety_score INTEGER NOT NULL,
                    energy_score INTEGER NOT NULL,
                    tags_json TEXT NOT NULL,
                    note_cipher TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mood_user_created ON mood_checkins(user_id, created_at DESC);
                """
            )
        self._run_tx(op)

    def ping(self) -> None:
        def op(cur):
            cur.execute("SELECT 1")
            cur.fetchone()
        self._run_tx(op)

    def close(self) -> None:
        return None

    def create_user(self, email: str, full_name: str, password_hash: str) -> UserRow:
        row = UserRow(
            id=f"usr_{uuid.uuid4().hex[:16]}",
            email=email.strip().lower(),
            full_name=full_name.strip(),
            password_hash=password_hash,
            created_at=_now_iso(),
        )
        def op(cur):
            cur.execute(
                "INSERT INTO users (id, email, full_name, password_hash, created_at) VALUES (%s, %s, %s, %s, %s)",
                (row.id, row.email, row.full_name, row.password_hash, row.created_at),
            )
        self._run_tx(op)
        return row

    def get_user_by_email(self, email: str) -> UserRow | None:
        def op(cur):
            cur.execute(
                "SELECT id, email, full_name, password_hash, created_at FROM users WHERE email = %s",
                (email.strip().lower(),),
            )
            return cur.fetchone()
        r = self._run_tx(op)
        return UserRow(r["id"], r["email"], r["full_name"], r["password_hash"], r["created_at"]) if r else None

    def get_user_by_id(self, user_id: str) -> UserRow | None:
        def op(cur):
            cur.execute(
                "SELECT id, email, full_name, password_hash, created_at FROM users WHERE id = %s",
                (user_id,),
            )
            return cur.fetchone()
        r = self._run_tx(op)
        return UserRow(r["id"], r["email"], r["full_name"], r["password_hash"], r["created_at"]) if r else None

    def save_message(
        self,
        user_id: str,
        user_cipher: str,
        bot_cipher: str,
        emotion: str,
        crisis: bool,
        source: str,
    ) -> EncryptedChatRow:
        row = EncryptedChatRow(
            id=f"msg_{uuid.uuid4().hex[:16]}",
            user_id=user_id,
            user_cipher=user_cipher,
            bot_cipher=bot_cipher,
            emotion=emotion,
            crisis=crisis,
            source=source,
            created_at=_now_iso(),
        )
        def op(cur):
            cur.execute(
                """
                INSERT INTO messages (id, user_id, user_cipher, bot_cipher, emotion, crisis, source, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (row.id, row.user_id, row.user_cipher, row.bot_cipher, row.emotion, row.crisis, row.source, row.created_at),
            )
        self._run_tx(op)
        return row

    def list_messages(self, user_id: str, limit: int = 50) -> list[EncryptedChatRow]:
        safe_limit = max(1, min(limit, 200))
        def op(cur):
            cur.execute(
                """
                SELECT id, user_id, user_cipher, bot_cipher, emotion, crisis, source, created_at
                FROM messages WHERE user_id = %s ORDER BY created_at DESC LIMIT %s
                """,
                (user_id, safe_limit),
            )
            return cur.fetchall()
        rows = list(self._run_tx(op))
        rows.reverse()
        return [
            EncryptedChatRow(
                id=r["id"],
                user_id=r["user_id"],
                user_cipher=r["user_cipher"],
                bot_cipher=r["bot_cipher"],
                emotion=r["emotion"],
                crisis=bool(r["crisis"]),
                source=r["source"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def clear_messages(self, user_id: str) -> int:
        def op(cur):
            cur.execute("DELETE FROM messages WHERE user_id = %s", (user_id,))
            return int(cur.rowcount or 0)
        return int(self._run_tx(op))

    def save_mood(
        self,
        user_id: str,
        mood_score: int,
        anxiety_score: int,
        energy_score: int,
        tags: list[str],
        note_cipher: str,
    ) -> EncryptedMoodRow:
        row = EncryptedMoodRow(
            id=f"mood_{uuid.uuid4().hex[:16]}",
            user_id=user_id,
            mood_score=mood_score,
            anxiety_score=anxiety_score,
            energy_score=energy_score,
            tags=list(tags),
            note_cipher=note_cipher,
            created_at=_now_iso(),
        )
        def op(cur):
            cur.execute(
                """
                INSERT INTO mood_checkins (id, user_id, mood_score, anxiety_score, energy_score, tags_json, note_cipher, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (row.id, row.user_id, row.mood_score, row.anxiety_score, row.energy_score, json.dumps(row.tags), row.note_cipher, row.created_at),
            )
        self._run_tx(op)
        return row

    def list_moods(self, user_id: str, limit: int = 30) -> list[EncryptedMoodRow]:
        safe_limit = max(1, min(limit, 100))
        def op(cur):
            cur.execute(
                """
                SELECT id, user_id, mood_score, anxiety_score, energy_score, tags_json, note_cipher, created_at
                FROM mood_checkins WHERE user_id = %s ORDER BY created_at DESC LIMIT %s
                """,
                (user_id, safe_limit),
            )
            return cur.fetchall()
        rows = self._run_tx(op)
        return [
            EncryptedMoodRow(
                id=r["id"],
                user_id=r["user_id"],
                mood_score=int(r["mood_score"]),
                anxiety_score=int(r["anxiety_score"]),
                energy_score=int(r["energy_score"]),
                tags=json.loads(r["tags_json"]),
                note_cipher=r["note_cipher"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def delete_mood(self, mood_id: str, user_id: str) -> bool:
        def op(cur):
            cur.execute("DELETE FROM mood_checkins WHERE id = %s AND user_id = %s", (mood_id, user_id))
            return bool(cur.rowcount and cur.rowcount > 0)
        return bool(self._run_tx(op))


def create_storage(sqlite_path: str, database_url: str | None = None, postgres_ssl: bool = False) -> StorageBackend:
    if database_url:
        return PostgresStorage(database_url, ssl=postgres_ssl)
    return SqliteStorage(sqlite_path)
