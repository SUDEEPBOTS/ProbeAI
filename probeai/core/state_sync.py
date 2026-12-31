from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sqlite3
import tempfile
import zlib
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_MAX_RESTORE_BYTES = 64 * 1024 * 1024
_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS bot_state_snapshots (
    bot_name TEXT PRIMARY KEY,
    blob BYTEA NOT NULL,
    digest TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


def _db_dsn() -> str:
    dsn = (os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or "").strip()
    if not dsn:
        return ""
    if not dsn.startswith(("postgres://", "postgresql://")):
        return ""
    if "sslmode=" not in dsn and "localhost" not in dsn and "127.0.0.1" not in dsn:
        sep = "&" if "?" in dsn else "?"
        dsn = f"{dsn}{sep}sslmode=require"
    return dsn


def _backup_and_compress(db_path: str) -> bytes:
    src = sqlite3.connect(db_path, timeout=5.0)
    fd, tmp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp_name)
        try:
            src.backup(dst)
        finally:
            dst.close()
        raw = Path(tmp_name).read_bytes()
        return zlib.compress(raw, level=6)
    finally:
        src.close()
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _decompress_and_restore(blob: bytes, db_path: str) -> bool:
    try:
        decomp = zlib.decompressobj()
        raw = decomp.decompress(blob, max_length=_MAX_RESTORE_BYTES)
        if decomp.unconsumed_tail:
            return False
        tail = decomp.flush(1024)
        if len(raw) + len(tail) > _MAX_RESTORE_BYTES or not decomp.eof:
            return False
        raw += tail
    except zlib.error:
        return False
    if len(raw) < 100 or not raw.startswith(b"SQLite format 3\x00"):
        return False
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=parent, suffix=".restore.db")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        chk = sqlite3.connect(tmp_name)
        try:
            res = chk.execute("PRAGMA integrity_check").fetchone()
            if not res or str(res[0]).lower() != "ok":
                return False
        finally:
            chk.close()
        for suffix in ("-wal", "-shm"):
            side = f"{db_path}{suffix}"
            if os.path.exists(side):
                try:
                    os.unlink(side)
                except OSError:
                    pass
        os.replace(tmp_name, db_path)
        return True
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        return False


def _pg_pull_sync(dsn: str, bot_name: str) -> Optional[bytes]:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=12) as conn:
        with conn.cursor() as cur:
            cur.execute(_TABLE_SQL)
            cur.execute(
                "SELECT blob FROM bot_state_snapshots WHERE bot_name = %s",
                (bot_name,),
            )
            row = cur.fetchone()
        conn.commit()
        if not row or not row[0]:
            return None
        return bytes(row[0])


def _pg_push_sync(dsn: str, bot_name: str, blob: bytes, digest: str) -> None:
    import psycopg

    with psycopg.connect(dsn, connect_timeout=12) as conn:
        with conn.cursor() as cur:
            cur.execute(_TABLE_SQL)
            cur.execute(
                "INSERT INTO bot_state_snapshots (bot_name, blob, digest, updated_at) "
                "VALUES (%s, %s, %s, NOW()) "
                "ON CONFLICT (bot_name) DO UPDATE "
                "SET blob = EXCLUDED.blob, digest = EXCLUDED.digest, updated_at = NOW()",
                (bot_name, blob, digest),
            )
        conn.commit()


class StateSync:
    def __init__(self, db_path: str, bot_name: str, interval_sec: float = 20.0) -> None:
        self.db_path = db_path
        self.bot_name = bot_name
        self.interval_sec = max(15.0, float(interval_sec))
        self._dsn = _db_dsn()
        self._last_digest: str = ""
        self._dirty: bool = False
        self._task: Optional[asyncio.Task] = None

    @property
    def enabled(self) -> bool:
        return bool(self._dsn)

    def mark_dirty(self) -> None:
        self._dirty = True

    async def pull(self) -> bool:
        if not self.enabled:
            return False
        try:
            blob = await asyncio.to_thread(_pg_pull_sync, self._dsn, self.bot_name)
            if not blob:
                logger.info("No remote Postgres state yet for %s", self.bot_name)
                return False
            restored = await asyncio.to_thread(_decompress_and_restore, blob, self.db_path)
            if restored:
                self._last_digest = hashlib.sha256(blob).hexdigest()
                logger.info("Restored %s state from Supabase Postgres (%d bytes)", self.bot_name, len(blob))
                return True
            logger.warning("Remote Postgres state for %s failed integrity check", self.bot_name)
            return False
        except Exception as exc:
            logger.warning("State pull error for %s: %s", self.bot_name, type(exc).__name__)
            return False

    async def push(self, *, force: bool = False) -> bool:
        if not self.enabled or not os.path.exists(self.db_path):
            return False
        try:
            blob = await asyncio.to_thread(_backup_and_compress, self.db_path)
        except Exception as exc:
            logger.warning("State snapshot error for %s: %s", self.bot_name, type(exc).__name__)
            return False
        digest = hashlib.sha256(blob).hexdigest()
        if not force and digest == self._last_digest:
            return False
        try:
            await asyncio.to_thread(_pg_push_sync, self._dsn, self.bot_name, blob, digest)
            self._last_digest = digest
            self._dirty = False
            logger.debug("Synced %s state to Supabase Postgres (%d bytes)", self.bot_name, len(blob))
            return True
        except Exception as exc:
            logger.warning("State push error for %s: %s", self.bot_name, type(exc).__name__)
            return False

    def start(self, stop_event: asyncio.Event) -> None:
        if not self.enabled or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop(stop_event))

    async def _loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.interval_sec)
            except asyncio.TimeoutError:
                await self.push()

    async def stop_and_flush(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self.enabled:
            await self.push(force=True)
