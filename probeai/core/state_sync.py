from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import tempfile
import zlib
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


def _sync_cfg(bot_name: str) -> tuple[str, str]:
    url = os.getenv("STATE_SYNC_URL", "").strip().rstrip("/")
    tok = os.getenv("STATE_SYNC_TOKEN", "").strip()
    if not url or not tok:
        return "", ""
    if not url.startswith("https://"):
        return "", ""
    return f"{url}/snap/{bot_name}", tok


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


_MAX_RESTORE_BYTES = 64 * 1024 * 1024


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


class StateSync:
    def __init__(self, db_path: str, bot_name: str, interval_sec: float = 20.0) -> None:
        self.db_path = db_path
        self.bot_name = bot_name
        self.interval_sec = interval_sec
        self._endpoint, self._token = _sync_cfg(bot_name)
        self._last_digest: int = 0
        self._dirty: bool = False
        self._task: Optional[asyncio.Task] = None
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def enabled(self) -> bool:
        return bool(self._endpoint and self._token)

    def mark_dirty(self) -> None:
        self._dirty = True

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=6.0), follow_redirects=False)
        return self._client

    async def pull(self) -> bool:
        if not self.enabled:
            return False
        try:
            r = await self._get_client().get(
                self._endpoint,
                headers={"Authorization": f"Bearer {self._token}"},
            )
            if r.status_code == 404:
                logger.info("No remote state snapshot yet for %s", self.bot_name)
                return False
            if r.status_code != 200 or not r.content:
                logger.warning("State pull failed for %s: HTTP %d", self.bot_name, r.status_code)
                return False
            ok = await asyncio.to_thread(_decompress_and_restore, r.content, self.db_path)
            if ok:
                self._last_digest = zlib.crc32(r.content)
                logger.info("Restored %s state from Cloudflare KV (%d bytes)", self.bot_name, len(r.content))
            else:
                logger.warning("Remote snapshot for %s failed integrity check", self.bot_name)
            return ok
        except Exception as exc:
            logger.warning("State pull error for %s: %s", self.bot_name, type(exc).__name__)
            return False

    async def push(self, *, force: bool = False) -> bool:
        if not self.enabled or not os.path.exists(self.db_path):
            return False
        try:
            blob = await asyncio.to_thread(_backup_and_compress, self.db_path)
            digest = zlib.crc32(blob)
            if not force and not self._dirty and digest == self._last_digest:
                return False
            if not force and digest == self._last_digest:
                self._dirty = False
                return False
            r = await self._get_client().put(
                self._endpoint,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Content-Type": "application/octet-stream",
                },
                content=blob,
            )
            if r.status_code in {200, 204}:
                self._last_digest = digest
                self._dirty = False
                logger.debug("Synced %s state to Cloudflare KV (%d bytes)", self.bot_name, len(blob))
                return True
            logger.warning("State push failed for %s: HTTP %d", self.bot_name, r.status_code)
            return False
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
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
