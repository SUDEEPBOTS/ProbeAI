from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_OK_PATHS = {"/", "/health", "/healthz", "/ping"}


class HealthServer:
    def __init__(self, host: str, port: int, status_fn: Callable[[], dict]) -> None:
        self.host = host
        self.port = port
        self._status_fn = status_fn
        self._server: Optional[asyncio.AbstractServer] = None
        self.started_at = time.time()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        logger.info("Health server listening on %s:%d (GET/HEAD)", self.host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=3.0)
            except (asyncio.TimeoutError, Exception):
                pass
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not line:
                return
            req = line[:1024].decode("ascii", errors="ignore").strip()
            parts = req.split()
            if len(parts) < 2:
                return
            method = parts[0].upper()
            raw_path = parts[1]
            path = raw_path.split("?", 1)[0]

            for _ in range(64):
                hdr = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not hdr or hdr in {b"\r\n", b"\n"}:
                    break
            if path not in _OK_PATHS:
                body = b'{"error":"not_found"}'
                code = b"404 Not Found"
                extra = b""
            elif method not in {"GET", "HEAD"}:
                body = b'{"error":"method_not_allowed"}'
                code = b"405 Method Not Allowed"
                extra = b"Allow: GET, HEAD\r\n"
            else:
                try:
                    payload = self._status_fn()
                    body = json.dumps(payload).encode("utf-8")
                    code = b"200 OK" if payload.get("ok", True) else b"503 Service Unavailable"
                    extra = b"Cache-Control: no-store\r\n"
                except Exception:
                    logger.exception("Health status callback failed")
                    body = b'{"ok":false,"error":"internal_error"}'
                    code = b"500 Internal Server Error"
                    extra = b"Cache-Control: no-store\r\n"
            headers = (
                b"HTTP/1.1 " + code + b"\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
                + extra
                + b"Connection: close\r\n\r\n"
            )
            writer.write(headers if method == "HEAD" else headers + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
