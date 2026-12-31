from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List

from ..tools.email_tools import list_received_emails
from ..tools.github_tools import github_trending
from ..utils.emoji import esc, pe
from ..utils.ui import trending_card
from .net_guard import redact_url, safe_stream_request

logger = logging.getLogger(__name__)


def _pack_seen_ids(ids: List[str], limit_chars: int = 195) -> str:
    kept: List[str] = []
    used = 0
    for eid in ids:
        clean = eid.strip()
        if not clean or clean in kept:
            continue
        add_len = len(clean) + (1 if kept else 0)
        if used + add_len > limit_chars:
            break
        kept.append(clean)
        used += add_len
    return ",".join(kept)


class Scheduler:
    def __init__(self, router: Any, *, tick_sec: float = 30.0) -> None:
        self.router = router
        self.tick_sec = tick_sec
        self._task: asyncio.Task | None = None
        self._running = False

    def start(self, stop_event: asyncio.Event) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(stop_event))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.tick_sec)
                break
            except asyncio.TimeoutError:
                await self.run_due()

    async def run_due(self) -> None:
        if self._running:
            return
        self._running = True
        try:
            due = await self.router.db.due_monitors(limit=8)
        except Exception:
            self._running = False
            logger.exception("Scheduler due_monitors failed")
            return
        try:
            for mon in due:
                try:
                    await asyncio.wait_for(self._run_one(mon), timeout=20.0)
                except asyncio.TimeoutError:
                    logger.warning("Monitor #%s timed out", mon.get("id"))
                    await self.router.db.update_monitor_state(
                        int(mon["id"]),
                        str(mon.get("last_state") or ""),
                        300,
                    )
                except Exception:
                    logger.exception("Monitor #%s failed", mon.get("id"))
                    try:
                        await self.router.db.update_monitor_state(
                            int(mon["id"]),
                            str(mon.get("last_state") or ""),
                            max(300, int(mon.get("interval_sec") or 300)),
                        )
                    except Exception:
                        pass
        finally:
            self._running = False

    async def _run_one(self, mon: Dict[str, Any]) -> None:
        mid = int(mon["id"])
        chat_id = int(mon["chat_id"])
        kind = str(mon["kind"])
        target = str(mon["target"])
        interval = int(mon["interval_sec"])
        prev = str(mon.get("last_state") or "")

        if kind == "url":
            t0 = time.monotonic()
            resp, _body, final_url, err = await safe_stream_request(
                self.router.http,
                "GET",
                target,
                headers={"User-Agent": "ProbeAI-Monitor/1.0"},
                max_bytes=16_384,
                timeout_sec=8.0,
            )
            ms = int((time.monotonic() - t0) * 1000)
            is_up = bool(resp is not None and not err and 200 <= resp.status_code < 400)
            new_state = "up" if is_up else f"down:{resp.status_code if resp else 'err'}"
            safe_u = esc(redact_url(final_url or target)[:200])
            if prev.startswith("down") and is_up:
                sent = await self.router._send_temp(
                    chat_id,
                    f"<h3>{pe('CHECK')} Endpoint Recovered</h3>"
                    f"<p><code>{safe_u}</code></p>"
                    f"<p>Status: <b>HTTP {resp.status_code}</b> · {pe('TIMER')} {ms} ms</p>",
                    rich=True,
                )
                await self.router.db.update_monitor_state(mid, new_state if sent else prev, interval if sent else 60)
            elif (prev in {"", "up"}) and not is_up:
                reason = f"HTTP {resp.status_code}" if resp is not None else esc((err or "unreachable")[:80])
                sent = await self.router._send_temp(
                    chat_id,
                    f"<h3>{pe('WARNING')} Endpoint Down Alert</h3>"
                    f"<p><code>{safe_u}</code></p>"
                    f"<p>Reason: <b>{reason}</b> · {pe('TIMER')} {ms} ms</p>",
                    rich=True,
                )
                await self.router.db.update_monitor_state(mid, new_state if sent else prev, interval if sent else 60)
            else:
                await self.router.db.update_monitor_state(mid, new_state, interval)
            return

        if kind == "trending":
            parts = target.split("|", 1)
            lang = parts[0].strip() if parts else ""
            period = parts[1].strip() if len(parts) > 1 and parts[1].strip() in {"daily", "weekly", "monthly"} else "daily"
            data = await github_trending(self.router.http, language=lang, period=period, limit=6)
            if not data.get("ok"):
                await self.router.db.update_monitor_state(mid, "err", 300)
                return
            rich, kb = trending_card(data)
            sent = await self.router._send_temp(chat_id, rich, reply_markup=kb, rich=True)
            await self.router.db.update_monitor_state(mid, "ok" if sent else "send_err", interval if sent else 300)
            return

        if kind == "inbox":
            api_key = self.router.config.resend_api_key
            if not api_key:
                await self.router.db.update_monitor_state(mid, prev, interval)
                return
            data = await list_received_emails(self.router.http, api_key, limit=5)
            if not data.get("ok"):
                await self.router.db.update_monitor_state(mid, prev, interval)
                return
            emails: List[Dict[str, str]] = [it for it in (data.get("emails") or []) if str(it.get("id") or "").strip()]
            if not emails:
                await self.router.db.update_monitor_state(mid, prev or "seed:none", interval)
                return
            seen_ids = set(x.strip() for x in prev.split(",") if x.strip()) if prev and prev != "seed:none" else set()
            if not prev:
                packed = _pack_seen_ids([str(it["id"]) for it in emails])
                await self.router.db.update_monitor_state(mid, packed, interval)
                return
            if prev == "seed:none":
                new_items = emails[:5]
            else:
                new_items = [it for it in emails if str(it["id"]) not in seen_ids]
            if not new_items:
                await self.router.db.update_monitor_state(mid, prev, interval)
                return
            rows = [
                f"<li><b>{esc(it['subject'])}</b><br>From: <code>{esc(it['from'])}</code><br>ID: <code>{esc(it['id'])}</code></li>"
                for it in new_items[:5]
            ]
            sent = await self.router._send_temp(
                chat_id,
                f"<h3>{pe('INFO')} New Email Reply ({len(new_items)})</h3>"
                f"<ul>{''.join(rows)}</ul>"
                f"<p><i>Use <code>/readmail &lt;id&gt;</code> to read.</i></p>",
                rich=True,
            )
            if sent:
                merged = [str(it["id"]) for it in emails] + [x.strip() for x in prev.split(",") if x.strip() and x.strip() != "seed:none"]
                await self.router.db.update_monitor_state(mid, _pack_seen_ids(merged), interval)
            else:
                await self.router.db.update_monitor_state(mid, prev, 60)
