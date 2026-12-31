from __future__ import annotations

import asyncio
import logging
import os
import signal
import time

from config import Config, parse_ascii_int
from .core.api import TelegramAPI, TelegramAPIError
from .core.db import Database
from .core.net_guard import register_runtime_secrets
from .core.plugin_loader import PluginRegistry
from .core.router import Router
from .core.scheduler import Scheduler
from .core.state_sync import StateSync
from .utils.emoji import configure_emoji_mode, configure_rich_mode, custom_emojis_active, rich_messages_active, sync_sticker_packs
from .web.health import HealthServer


async def _run() -> None:
    cfg = Config.from_env()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("primp").setLevel(logging.WARNING)
    logging.getLogger("ddgs").setLevel(logging.WARNING)
    logger = logging.getLogger("probeai")

    ready = False
    started_at = time.time()
    api_ref: list[TelegramAPI] = []
    sync_ref: list[StateSync] = []

    def status_payload() -> dict:
        api_obj = api_ref[0] if api_ref else None
        sync_obj = sync_ref[0] if sync_ref else None
        return {
            "ok": True,
            "service": "probeai",
            "ready": ready,
            "uptime_s": int(time.time() - started_at),
            "emoji_active": custom_emojis_active(),
            "rich_active": rich_messages_active(),
            "state_sync": bool(sync_obj and sync_obj.enabled),
            "api_errors": api_obj.metrics.errors if api_obj else 0,
            "last_rtt_ms": api_obj.metrics.last_rtt_ms if api_obj else 0.0,
        }

    health = HealthServer(cfg.host, cfg.port, status_payload)
    await health.start()

    stop_event = None
    scheduler = None
    router = None
    state_sync = None
    api = None
    db = None

    try:
        cfg.validate()
        register_runtime_secrets((
            cfg.bot_token,
            cfg.groq_api_key,
            cfg.cf_ai_token,
            cfg.github_token,
            cfg.resend_api_key,
            os.getenv("TAVILY_API_KEY", ""),
            os.getenv("BRAVE_SEARCH_API_KEY", ""),
            os.getenv("SERPER_API_KEY", ""),
            os.getenv("DATABASE_URL", ""),
            os.getenv("POSTGRES_URL", ""),
        ))
        configure_emoji_mode(cfg.emoji_mode)
        configure_rich_mode(cfg.rich_mode)

        state_sync = StateSync(cfg.db_path, "probeai", interval_sec=20.0)
        sync_ref.append(state_sync)
        await state_sync.pull()

        db = Database(cfg.db_path)
        api = TelegramAPI(cfg.bot_token, base_url=cfg.bot_api_base)
        api_ref.append(api)
        registry = PluginRegistry()
        registry.load_package_plugins("probeai.plugins")
        router = Router(cfg, api, db, registry)

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass

        me = await api.get_me()
        router.bot_id = int(me.get("id") or 0)
        router.bot_username = str(me.get("username") or "")
        router.bot_name = str(me.get("first_name") or "ProbeAI")
        logger.info("ProbeAI ready as @%s (id=%s)", router.bot_username, router.bot_id)

        try:
            cmds = [
                {"command": "start", "description": "Open ProbeAI overview"},
                {"command": "ask", "description": "Ask with live web, GitHub & API tools"},
                {"command": "repo", "description": "Inspect a GitHub repository"},
                {"command": "trending", "description": "Trending GitHub repositories"},
                {"command": "api", "description": "Test an HTTP API endpoint"},
                {"command": "speed", "description": "Measure DNS, RTT & throughput"},
                {"command": "aimem", "description": "Show conversation memory stats"},
                {"command": "aiclear", "description": "Clear conversation memory"},
                {"command": "mem", "description": "Persistent memory (DM)"},
                {"command": "skills", "description": "Saved reusable skills (DM)"},
                {"command": "run", "description": "Run a saved skill"},
                {"command": "watch", "description": "Uptime, trending & inbox alerts (DM)"},
                {"command": "id", "description": "Show user and chat IDs"},
                {"command": "help", "description": "Command reference"},
            ]
            await api.set_my_commands(cmds)
        except Exception:
            pass

        if cfg.sync_emoji_packs:
            router.spawn(sync_sticker_packs(api, cfg.sync_emoji_packs))

        scheduler = Scheduler(router, tick_sec=30.0)
        scheduler.start(stop_event)
        state_sync.start(stop_event)
        ready = True

        offset = 0
        try:
            saved = await db.get_state("update_offset", "0")
            parsed_off = parse_ascii_int(saved)
            offset = parsed_off if (parsed_off is not None and parsed_off >= 0) else 0
        except Exception:
            offset = 0

        while not stop_event.is_set():
            try:
                updates = await api.get_updates(
                    offset=offset,
                    timeout=cfg.poll_timeout,
                    allowed_updates=["message", "edited_message", "callback_query"],
                )
            except TelegramAPIError as exc:
                if exc.code == 401:
                    logger.error("Invalid BOT_TOKEN (401). Stopping.")
                    break
                if exc.code == 409:
                    logger.warning("Polling conflict (409). Backing off 5s.")
                    await asyncio.sleep(5.0)
                    continue
                if exc.retry_after:
                    await asyncio.sleep(float(exc.retry_after))
                    continue
                await asyncio.sleep(2.0)
                continue
            except Exception:
                await asyncio.sleep(2.0)
                continue

            for upd in updates:
                uid = int(upd.get("update_id") or 0)
                if uid >= offset:
                    offset = uid + 1
                try:
                    await router.handle_update(upd)
                except Exception:
                    logger.exception("Unhandled update error")
                try:
                    await db.set_state("update_offset", str(offset))
                except Exception:
                    pass
    finally:
        ready = False
        if stop_event is not None:
            stop_event.set()
        if scheduler is not None:
            await scheduler.stop()
        if router is not None:
            await router.close()
        if state_sync is not None:
            await state_sync.stop_and_flush()
        if api is not None:
            await api.close()
        if db is not None:
            db.close()
        await health.stop()


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
