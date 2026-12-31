from __future__ import annotations

import asyncio
import json
import time
from typing import Dict, Optional

from ...core.plugin_loader import CallbackContext, CommandContext, PluginRegistry
from ...tools.api_tools import api_request, speed_test
from ...tools.github_tools import github_repo, github_trending
from ...utils.emoji import esc, pe
from ...utils.ui import (
    api_result_card,
    help_card,
    repo_card,
    speed_card,
    start_card,
    stats_card,
    trending_card,
)

_ALLOWED_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_TOOL_SEM = asyncio.Semaphore(4)
_TOOL_LAST: Dict[int, float] = {}
_TOOL_COOLDOWN_SEC = 2.0


def _allow_tool_call(uid: int) -> bool:
    now = time.monotonic()
    if len(_TOOL_LAST) > 1000:
        stale = [k for k, ts in _TOOL_LAST.items() if (now - ts) > 300.0]
        for k in stale:
            _TOOL_LAST.pop(k, None)
    last = _TOOL_LAST.get(uid, 0.0)
    if (now - last) < _TOOL_COOLDOWN_SEC:
        return False
    _TOOL_LAST[uid] = now
    return True


async def _cmd_start(ctx: CommandContext) -> None:
    rich, kb = start_card(ctx.router.bot_name, ctx.router.bot_username)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_help(ctx: CommandContext) -> None:
    rich, kb = help_card(ctx.router.bot_username)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_id(ctx: CommandContext) -> None:
    reply = ctx.message.get("reply_to_message") or {}
    r_from = reply.get("from") or {}
    target_line = ""
    if r_from.get("id"):
        target_line = f"<li>{pe('USER')} Replied User ID: <code>{int(r_from['id'])}</code></li>"
    rich = (
        f"<h3>{pe('INFO')} Identifiers</h3>"
        f"<ul>"
        f"<li>{pe('USER')} Your ID: <code>{ctx.user_id}</code></li>"
        f"<li>{pe('CHAT_BUBBLE')} Chat ID: <code>{ctx.chat_id}</code></li>"
        f"{target_line}"
        f"</ul>"
    )
    await ctx.reply(rich, rich=True)


async def _run_repo(ctx: CommandContext, target: str) -> None:
    async with _TOOL_SEM:
        data = await github_repo(ctx.router.http, target)
        try:
            await ctx.db.log_tool(ctx.chat_id, ctx.user_id, "github_repo")
        except Exception:
            pass
        rich, kb = repo_card(data)
        await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_repo(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/repo owner/repo</code></p>", rich=True)
        return
    if not _allow_tool_call(ctx.user_id):
        return
    ctx.router.spawn(_run_repo(ctx, ctx.args[0]))


async def _run_trending(ctx: CommandContext, lang: str, period: str) -> None:
    async with _TOOL_SEM:
        data = await github_trending(ctx.router.http, language=lang, period=period, limit=6)
        try:
            await ctx.db.log_tool(ctx.chat_id, ctx.user_id, "github_trending")
        except Exception:
            pass
        rich, kb = trending_card(data)
        await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_trending(ctx: CommandContext) -> None:
    if not _allow_tool_call(ctx.user_id):
        return
    lang = ""
    period = "weekly"
    for arg in ctx.args[:2]:
        low = arg.lower()
        if low in {"daily", "weekly", "monthly"}:
            period = low
        else:
            lang = arg
    ctx.router.spawn(_run_trending(ctx, lang, period))


async def _run_speed(ctx: CommandContext, url: str) -> None:
    async with _TOOL_SEM:
        sent = await ctx.reply(f"{pe('REFRESH')} Running 3-probe latency check on <code>{esc(url[:80])}</code>...", rich=False)
        data = await speed_test(ctx.router.http, url, probes=3)
        try:
            await ctx.db.log_tool(ctx.chat_id, ctx.user_id, "speed_test")
        except Exception:
            pass
        rich, kb = speed_card(data)
        msg_id = int(sent.get("message_id", 0)) if isinstance(sent, dict) else 0
        final_sent = await ctx.reply(rich, reply_markup=kb, rich=True)
        if msg_id and final_sent:
            try:
                await ctx.api.delete_message(ctx.chat_id, msg_id)
            except Exception:
                pass
            return
        if msg_id and not final_sent:
            await ctx.router._edit_card(ctx.chat_id, msg_id, rich, kb)


async def _cmd_speed(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/speed https://example.com</code></p>", rich=True)
        return
    if not _allow_tool_call(ctx.user_id):
        return
    ctx.router.spawn(_run_speed(ctx, ctx.args[0]))


async def _run_api(ctx: CommandContext, method: str, url: str, body_json: Optional[object], allow_writes: bool) -> None:
    async with _TOOL_SEM:
        sent = await ctx.reply(f"{pe('REFRESH')} Sending <code>{esc(method)}</code> request...", rich=False)
        data = await api_request(
            ctx.router.http,
            method,
            url,
            body_json=body_json,
            allow_writes=allow_writes,
        )
        try:
            await ctx.db.log_tool(ctx.chat_id, ctx.user_id, "api_request")
        except Exception:
            pass
        rich, kb = api_result_card(data, owner_uid=ctx.user_id)
        msg_id = int(sent.get("message_id", 0)) if isinstance(sent, dict) else 0
        final_sent = await ctx.reply(rich, reply_markup=kb, rich=True)
        if msg_id and final_sent:
            try:
                await ctx.api.delete_message(ctx.chat_id, msg_id)
            except Exception:
                pass
            return
        if msg_id and not final_sent:
            await ctx.router._edit_card(ctx.chat_id, msg_id, rich, kb)


async def _cmd_api(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(
            f"<p>{pe('INFO')} Usage: <code>/api GET https://httpbin.org/get</code> or <code>/api POST &lt;url&gt; {{\"k\":\"v\"}}</code></p>",
            rich=True,
        )
        return
    first = ctx.args[0].upper()
    if first in _ALLOWED_METHODS:
        if len(ctx.args) < 2:
            await ctx.reply(f"<p>{pe('WARNING')} Missing URL.</p>", rich=True)
            return
        method = first
        url = ctx.args[1]
        rest = " ".join(ctx.args[2:]).strip()
    else:
        method = "GET"
        url = ctx.args[0]
        rest = " ".join(ctx.args[1:]).strip()

    is_anon = bool(ctx.sender_chat_id == ctx.chat_id)
    can_write = await ctx.router.user_can_write(ctx.chat_id, ctx.user_id, ctx.is_group, is_anon=is_anon)
    if method in _WRITE_METHODS and not can_write:
        await ctx.reply(f"<p>{pe('LOCK')} {esc(method)} requests are restricted to bot owners/staff.</p>", rich=True)
        return

    body_json: Optional[object] = None
    if rest:
        try:
            body_json = json.loads(rest)
        except json.JSONDecodeError:
            await ctx.reply(f"<p>{pe('WARNING')} Invalid JSON body.</p>", rich=True)
            return

    if not _allow_tool_call(ctx.user_id):
        return
    ctx.router.spawn(_run_api(ctx, method, url, body_json, can_write or (method not in _WRITE_METHODS)))


async def _cmd_stats(ctx: CommandContext) -> None:
    st = await ctx.db.stats()
    rich, kb = stats_card(st, ctx.router.registry.loaded_plugins, len(ctx.router.registry.failed_plugins), owner_uid=ctx.user_id)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cb_nav(ctx: CallbackContext) -> None:
    action = ctx.data[4:]
    if action == "close" or action.startswith("close:"):
        if action.startswith("close:"):
            raw_uid = action.split(":", 1)[1]
            try:
                owner_uid = int(raw_uid)
            except ValueError:
                owner_uid = 0
            if owner_uid and ctx.user_id != owner_uid and not ctx.is_staff:
                is_admin = await ctx.router._is_group_admin(ctx.chat_id, ctx.user_id) if ctx.is_group else False
                if not is_admin:
                    await ctx.answer("Only the requester or an admin can close this.", show_alert=True)
                    return
        await ctx.answer()
        try:
            await ctx.api.delete_message(ctx.chat_id, ctx.msg_id)
        except Exception:
            pass
        return
    if action == "home":
        await ctx.answer()
        rich, kb = start_card(ctx.router.bot_name, ctx.router.bot_username)
        await ctx.edit(rich, kb)
        return
    if action == "help":
        await ctx.answer()
        rich, kb = help_card(ctx.router.bot_username)
        await ctx.edit(rich, kb)
        return
    if action.startswith("trending:"):
        if not _allow_tool_call(ctx.user_id):
            await ctx.answer("Slow down a moment.")
            return
        period = action.split(":", 1)[1]
        if period not in {"daily", "weekly", "monthly"}:
            period = "weekly"
        await ctx.answer(f"Loading {period}...")
        async with _TOOL_SEM:
            data = await github_trending(ctx.router.http, period=period, limit=6)
        rich, kb = trending_card(data)
        await ctx.edit(rich, kb)
        return
    await ctx.answer()


def setup(registry: PluginRegistry) -> None:
    registry.command("start", description="Open ProbeAI overview")(_cmd_start)
    registry.command("help", description="Command reference")(_cmd_help)
    registry.command("id", "chatid", description="Show user and chat IDs")(_cmd_id)
    registry.command("repo", description="Inspect a GitHub repository")(_cmd_repo)
    registry.command("trending", description="Trending new GitHub repositories")(_cmd_trending)
    registry.command("speed", description="Run DNS + latency + throughput test")(_cmd_speed)
    registry.command("api", description="Test an HTTP API endpoint")(_cmd_api)
    registry.command("stats", description="Runtime usage summary", staff_only=True)(_cmd_stats)
    registry.callback("nav:")(_cb_nav)
