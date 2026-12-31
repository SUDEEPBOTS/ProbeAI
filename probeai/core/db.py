from __future__ import annotations

import asyncio
import os
import sqlite3
import time


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = asyncio.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS global_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT NOT NULL DEFAULT 'private',
                title TEXT NOT NULL DEFAULT '',
                last_seen_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL DEFAULT 0,
                user_id INTEGER NOT NULL DEFAULT 0,
                tool TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    async def get_state(self, key: str, default: str = "") -> str:
        async with self._lock:
            row = self._conn.execute("SELECT value FROM global_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    async def set_state(self, key: str, value: str) -> None:
        async with self._lock:
            self._conn.execute(
                "INSERT INTO global_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._conn.commit()

    async def upsert_chat(self, chat_id: int, chat_type: str, title: str) -> None:
        now = int(time.time())
        async with self._lock:
            self._conn.execute(
                "INSERT INTO chats (chat_id, chat_type, title, last_seen_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET chat_type=excluded.chat_type, title=excluded.title, last_seen_at=excluded.last_seen_at",
                (int(chat_id), chat_type[:24], title[:128], now),
            )
            self._conn.commit()

    async def log_tool(self, chat_id: int, user_id: int, tool: str) -> None:
        now = int(time.time())
        async with self._lock:
            self._conn.execute(
                "INSERT INTO usage_log (chat_id, user_id, tool, created_at) VALUES (?, ?, ?, ?)",
                (int(chat_id), int(user_id), tool[:48], now),
            )
            self._conn.commit()

    async def stats(self) -> dict:
        async with self._lock:
            chats = self._conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
            calls = self._conn.execute("SELECT COUNT(*) FROM usage_log").fetchone()[0]
            return {"chats": int(chats), "tool_calls": int(calls)}
