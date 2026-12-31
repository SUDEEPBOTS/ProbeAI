from __future__ import annotations

import re

from ...core.net_guard import redact_url, validate_public_url
from ...core.plugin_loader import CommandContext, PluginRegistry
from ...core.safety import is_blocked_url
from ...utils.emoji import button, esc, pe, small_caps

_INTERVAL_RE = re.compile(r"^([0-9]{1,5})([smhd])$", re.I | re.ASCII)


def parse_interval(raw: str, default_sec: int) -> int:
    s = (raw or "").strip()
    if not s:
        return default_sec
    m = _INTERVAL_RE.fullmatch(s)
    if not m:
        return default_sec
    val = int(m.group(1))
    if val <= 0:
        return default_sec
    unit = m.group(2).lower()
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    return val * mult


def is_valid_interval(raw: str) -> bool:
    m = _INTERVAL_RE.fullmatch((raw or "").strip())
    return bool(m and int(m.group(1)) > 0)


def _fmt_interval(sec: int) -> str:
    if sec >= 86400 and sec % 86400 == 0:
        return f"{sec // 86400}d"
    if sec >= 3600 and sec % 3600 == 0:
        return f"{sec // 3600}h"
    if sec >= 60 and sec % 60 == 0:
        return f"{sec // 60}m"
    return f"{sec}s"


async def _cmd_watch(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(
            f"<h3>{pe('BELL_NOTIFY')} Monitors &amp; Alerts</h3>"
            f"<ul>"
            f"<li><code>/watch url &lt;https://...&gt; [5m|15m|1h]</code> — Uptime down/recovery alerts</li>"
            f"<li><code>/watch trending [lang] [daily|weekly]</code> — Scheduled trending digest</li>"
            f"<li><code>/watch inbox [5m|15m]</code> — Ping on new email replies</li>"
            f"</ul>",
            rich=True,
        )
        return

    kind = ctx.args[0].lower()
    if kind == "url":
        if len(ctx.args) < 2:
            await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/watch url &lt;https://...&gt; [5m|1h]</code></p>", rich=True)
            return
        url = ctx.args[1].strip()
        if len(url) > 300:
            await ctx.reply(f"<p>{pe('WARNING')} URL must be 300 characters or fewer.</p>", rich=True)
            return
        if is_blocked_url(url):
            await ctx.reply(f"<p>{pe('SHIELD')} Blocked domain cannot be monitored.</p>", rich=True)
            return
        ok, err, _ = await validate_public_url(url)
        if not ok:
            await ctx.reply(f"<p>{pe('WARNING')} {esc(err)}</p>", rich=True)
            return
        if len(ctx.args) > 2 and not is_valid_interval(ctx.args[2]):
            await ctx.reply(f"<p>{pe('WARNING')} Invalid interval. Use e.g. <code>5m</code>, <code>15m</code>, <code>1h</code>.</p>", rich=True)
            return
        interval = max(300, min(86400, parse_interval(ctx.args[2] if len(ctx.args) > 2 else "5m", 300)))
        res = await ctx.db.add_monitor(ctx.user_id, ctx.chat_id, "url", url, interval)
    elif kind == "trending":
        lang = ""
        period = "daily"
        for arg in ctx.args[1:3]:
            low = arg.lower()
            if low in {"daily", "weekly", "monthly"}:
                period = low
            else:
                lang = re.sub(r"[^A-Za-z0-9+#._-]", "", arg).lower()[:24]
        interval = 86400 if period == "daily" else (604800 if period == "weekly" else 2592000)
        res = await ctx.db.add_monitor(ctx.user_id, ctx.chat_id, "trending", f"{lang}|{period}", interval)
    elif kind == "inbox":
        if not ctx.config.resend_api_key:
            await ctx.reply(f"<p>{pe('WARNING')} Email is not configured.</p>", rich=True)
            return
        if len(ctx.args) > 1 and not is_valid_interval(ctx.args[1]):
            await ctx.reply(f"<p>{pe('WARNING')} Invalid interval. Use e.g. <code>5m</code>, <code>15m</code>, <code>1h</code>.</p>", rich=True)
            return
        interval = max(300, min(3600, parse_interval(ctx.args[1] if len(ctx.args) > 1 else "5m", 300)))
        res = await ctx.db.add_monitor(ctx.user_id, ctx.chat_id, "inbox", "inbox", interval)
    else:
        await ctx.reply(f"<p>{pe('WARNING')} Unknown monitor type. Use <code>url</code>, <code>trending</code>, or <code>inbox</code>.</p>", rich=True)
        return

    if res.get("ok"):
        await ctx.reply(
            f"<p>{pe('CHECK')} Monitor <code>#{res['id']}</code> added (<b>{esc(res['kind'])}</b> · every <b>{_fmt_interval(res['interval_sec'])}</b>).</p>",
            rich=True,
        )
    else:
        await ctx.reply(f"<p>{pe('WARNING')} {esc(res.get('error', 'Failed to add monitor.'))}</p>", rich=True)


async def _cmd_watches(ctx: CommandContext) -> None:
    items = await ctx.db.list_monitors(ctx.user_id)
    if not items:
        await ctx.reply(f"<p>{pe('INFO')} No active monitors. Use <code>/watch</code> to add one.</p>", rich=True)
        return
    rows = [
        f"<li><code>#{it['id']}</code> <b>{esc(it['kind'])}</b> · <code>{esc(redact_url(it['target'])[:60])}</code> · every {_fmt_interval(int(it['interval_sec']))}"
        + (f" · <i>{esc(it['last_state'][:24])}</i>" if it.get("last_state") else "")
        + "</li>"
        for it in items
    ]
    kb = {
        "inline_keyboard": [
            [button(small_caps("close"), callback_data=f"nav:close:{ctx.user_id}", icon="CLOSE", style="danger")]
        ]
    }
    await ctx.reply(
        f"<h3>{pe('BELL_NOTIFY')} Active Monitors ({len(rows)})</h3><ul>{''.join(rows)}</ul>",
        reply_markup=kb,
        rich=True,
    )


async def _cmd_unwatch(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/unwatch &lt;id&gt;</code></p>", rich=True)
        return
    try:
        mid = int(ctx.args[0].lstrip("#"))
    except ValueError:
        await ctx.reply(f"<p>{pe('WARNING')} Invalid monitor ID.</p>", rich=True)
        return
    ok = await ctx.db.delete_monitor(ctx.user_id, mid)
    if ok:
        await ctx.reply(f"<p>{pe('CHECK')} Removed monitor <code>#{mid}</code>.</p>", rich=True)
    else:
        await ctx.reply(f"<p>{pe('WARNING')} Monitor <code>#{mid}</code> not found.</p>", rich=True)


def setup(registry: PluginRegistry) -> None:
    registry.command("watch", description="Add uptime, trending, or inbox monitor (owner DM)", owner_only=True, dm_only=True)(_cmd_watch)
    registry.command("watches", description="List active monitors (owner DM)", owner_only=True, dm_only=True)(_cmd_watches)
    registry.command("unwatch", description="Remove a monitor by ID (owner DM)", owner_only=True, dm_only=True)(_cmd_unwatch)
