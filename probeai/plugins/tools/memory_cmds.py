from __future__ import annotations

from ...core.net_guard import redact_secrets
from ...core.plugin_loader import CallbackContext, CommandContext, PluginRegistry
from ...core.safety import is_blocked_query, is_blocked_url
from ...utils.emoji import button, esc, pe, small_caps


async def _cmd_mem(ctx: CommandContext) -> None:
    if not ctx.args:
        items = await ctx.db.list_memories(ctx.user_id, limit=15)
        if not items:
            await ctx.reply(
                f"<h3>{pe('INFO')} Persistent Memory</h3>"
                f"<p>No saved memories yet.</p>"
                f"<p><i>Use <code>/mem save &lt;note&gt;</code>, <code>/mem find &lt;query&gt;</code>, or <code>/mem del &lt;id&gt;</code>.</i></p>",
                rich=True,
            )
            return
        rows = [
            f"<li><code>#{it['id']}</code> <i>({esc(it['kind'])})</i> — {esc(it['content'][:300])}</li>"
            for it in items
        ]
        kb = {
            "inline_keyboard": [
                [button(small_caps("close"), callback_data=f"nav:close:{ctx.user_id}", icon="CLOSE", style="danger")]
            ]
        }
        await ctx.reply(
            f"<h3>{pe('DATABASE')} Persistent Memory ({len(rows)})</h3><ul>{''.join(rows)}</ul>",
            reply_markup=kb,
            rich=True,
        )
        return

    sub = ctx.args[0].lower()
    rest = " ".join(ctx.args[1:]).strip()
    if sub in {"save", "add"}:
        kind = "fact"
        text = rest
        if text.lower().startswith("profile "):
            kind = "profile"
            text = text[8:].strip()
        if not text:
            await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/mem save [profile] &lt;note&gt;</code></p>", rich=True)
            return
        if is_blocked_query(text) or is_blocked_url(text):
            await ctx.reply(f"<p>{pe('SHIELD')} Blocked content cannot be stored in memory.</p>", rich=True)
            return
        res = await ctx.db.add_memory(ctx.user_id, redact_secrets(text), kind=kind, provenance="user_dm")
        if res.get("ok"):
            await ctx.reply(
                f"<p>{pe('CHECK')} Saved <code>#{res['id']}</code> ({esc(res['kind'])}): {esc(res['content'])}</p>",
                rich=True,
            )
        else:
            await ctx.reply(f"<p>{pe('WARNING')} {esc(res.get('error', 'Failed to save.'))}</p>", rich=True)
        return

    if sub in {"find", "search"}:
        if not rest:
            await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/mem find &lt;query&gt;</code></p>", rich=True)
            return
        items = await ctx.db.search_memories(ctx.user_id, rest, limit=8)
        if not items:
            await ctx.reply(f"<p>{pe('SEARCH')} No saved memories matched <code>{esc(rest[:60])}</code>.</p>", rich=True)
            return
        rows = [
            f"<li><code>#{it['id']}</code> <i>({esc(it['kind'])})</i> — {esc(it['content'][:300])}</li>"
            for it in items
        ]
        await ctx.reply(
            f"<h3>{pe('SEARCH')} Memory Matches ({len(rows)})</h3><ul>{''.join(rows)}</ul>",
            rich=True,
        )
        return

    if sub in {"del", "delete", "rm", "forget"}:
        try:
            mid = int(rest.lstrip("#"))
        except ValueError:
            await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/mem del &lt;id&gt;</code></p>", rich=True)
            return
        ok = await ctx.db.delete_memory(ctx.user_id, mid)
        if ok:
            await ctx.reply(f"<p>{pe('CHECK')} Deleted memory <code>#{mid}</code>.</p>", rich=True)
        else:
            await ctx.reply(f"<p>{pe('WARNING')} Memory <code>#{mid}</code> not found.</p>", rich=True)
        return

    if sub == "clear":
        kb = {
            "inline_keyboard": [
                [
                    button(small_caps("confirm clear"), callback_data=f"mem:clear:{ctx.user_id}", icon="TRASH", style="danger"),
                    button(small_caps("cancel"), callback_data=f"nav:close:{ctx.user_id}", icon="CLOSE"),
                ]
            ]
        }
        await ctx.reply(
            f"<p>{pe('WARNING')} Clear all your saved persistent memories?</p>",
            reply_markup=kb,
            rich=True,
        )
        return

    await ctx.reply(
        f"<p>{pe('INFO')} Usage: <code>/mem</code> · <code>/mem save &lt;note&gt;</code> · <code>/mem find &lt;q&gt;</code> · <code>/mem del &lt;id&gt;</code></p>",
        rich=True,
    )


async def _cb_mem(ctx: CallbackContext) -> None:
    parts = ctx.data.split(":", 2)
    action = parts[1] if len(parts) > 1 else ""
    try:
        owner_uid = int(parts[2]) if len(parts) > 2 else 0
    except ValueError:
        owner_uid = 0
    if ctx.is_group or owner_uid <= 0 or ctx.user_id != owner_uid:
        await ctx.answer("Not your memory.", show_alert=True)
        return
    if action == "clear":
        removed = await ctx.db.clear_user_memories(ctx.user_id)
        await ctx.answer(f"Cleared {removed} item(s).")
        await ctx.edit(f"<p>{pe('CHECK')} Cleared <b>{removed}</b> saved memory item(s).</p>", None)
        return
    await ctx.answer()


def setup(registry: PluginRegistry) -> None:
    registry.command("mem", description="Manage persistent personal memory (DM only)", dm_only=True)(_cmd_mem)
    registry.callback("mem:")(_cb_mem)
