from __future__ import annotations

import re

from ...core.net_guard import redact_secrets
from ...core.plugin_loader import CommandContext, PluginRegistry
from ...core.safety import is_blocked_query, is_blocked_url
from ...utils.emoji import button, esc, pe, small_caps

_SKILL_NAME_RE = re.compile(r"^[a-z0-9_-]{2,24}$")


def valid_skill_name(name: str) -> str:
    s = (name or "").strip().lower()
    return s if _SKILL_NAME_RE.fullmatch(s) else ""


async def _cmd_skill(ctx: CommandContext) -> None:
    raw = re.sub(r"^/skill(?:@\w+)?\s*", "", ctx.raw_text or "", count=1, flags=re.I).strip()
    parts = [p.strip() for p in raw.split("|", 2)]
    if len(parts) < 2:
        await ctx.reply(
            f"<p>{pe('INFO')} Usage: <code>/skill name | prompt template</code> or <code>/skill name | short desc | prompt template</code></p>"
            f"<p><i>Tip: use <code>{{input}}</code> inside the template for runtime arguments.</i></p>",
            rich=True,
        )
        return
    name = valid_skill_name(parts[0])
    if not name:
        await ctx.reply(f"<p>{pe('WARNING')} Skill name must match <code>a-z0-9_-</code> (2-24 chars).</p>", rich=True)
        return
    if len(parts) == 2:
        desc, tpl = "", parts[1]
    else:
        desc, tpl = parts[1], parts[2]
    if not tpl:
        await ctx.reply(f"<p>{pe('WARNING')} Prompt template cannot be empty.</p>", rich=True)
        return
    if len(tpl) > 1000:
        await ctx.reply(f"<p>{pe('WARNING')} Prompt template exceeds 1000 characters.</p>", rich=True)
        return
    if len(desc) > 120:
        await ctx.reply(f"<p>{pe('WARNING')} Description exceeds 120 characters.</p>", rich=True)
        return
    combined = f"{name} {desc} {tpl}"
    if is_blocked_query(combined) or is_blocked_url(combined):
        await ctx.reply(f"<p>{pe('SHIELD')} Blocked content cannot be saved as a skill.</p>", rich=True)
        return
    res = await ctx.db.save_skill(
        ctx.user_id,
        name,
        redact_secrets(tpl),
        description=redact_secrets(desc),
    )
    if res.get("ok"):
        await ctx.reply(
            f"<p>{pe('CHECK')} Saved skill <code>{esc(name)}</code>. Run it anytime with <code>/run {esc(name)}</code>.</p>",
            rich=True,
        )
    else:
        await ctx.reply(f"<p>{pe('WARNING')} {esc(res.get('error', 'Failed to save skill.'))}</p>", rich=True)


async def _cmd_skills(ctx: CommandContext) -> None:
    items = await ctx.db.list_skills(ctx.user_id)
    if not items:
        await ctx.reply(
            f"<h3>{pe('GRID')} Reusable Skills</h3>"
            f"<p>No saved skills yet.</p>"
            f"<p><i>Create one with <code>/skill digest | Top 5 Python trending repos this week</code>.</i></p>",
            rich=True,
        )
        return
    rows = [
        f"<li><code>/run {esc(it['name'])}</code>"
        + (f" — {esc(it['description'])}" if it.get("description") else "")
        + f" <i>({it['uses']} runs)</i></li>"
        for it in items
    ]
    kb = {
        "inline_keyboard": [
            [button(small_caps("close"), callback_data=f"nav:close:{ctx.user_id}", icon="CLOSE", style="danger")]
        ]
    }
    await ctx.reply(
        f"<h3>{pe('GRID')} Saved Skills ({len(rows)})</h3><ul>{''.join(rows)}</ul>",
        reply_markup=kb,
        rich=True,
    )


async def _cmd_delskill(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/delskill &lt;name&gt;</code></p>", rich=True)
        return
    name = valid_skill_name(ctx.args[0])
    if not name:
        await ctx.reply(f"<p>{pe('WARNING')} Invalid skill name.</p>", rich=True)
        return
    ok = await ctx.db.delete_skill(ctx.user_id, name)
    if ok:
        await ctx.reply(f"<p>{pe('CHECK')} Deleted skill <code>{esc(name)}</code>.</p>", rich=True)
    else:
        await ctx.reply(f"<p>{pe('WARNING')} Skill <code>{esc(name)}</code> not found.</p>", rich=True)


async def _cmd_run(ctx: CommandContext) -> None:
    if ctx.user_id in {777000, 136817688}:
        return
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/run &lt;skill_name&gt; [input]</code></p>", rich=True)
        return
    name = valid_skill_name(ctx.args[0])
    if not name:
        await ctx.reply(f"<p>{pe('WARNING')} Invalid skill name.</p>", rich=True)
        return
    skill = await ctx.db.get_skill(ctx.user_id, name, increment=False)
    if not skill:
        await ctx.reply(f"<p>{pe('WARNING')} Skill <code>{esc(name)}</code> not found. See <code>/skills</code>.</p>", rich=True)
        return
    extra = " ".join(ctx.args[1:]).strip()[:600]
    if extra and is_blocked_query(extra):
        await ctx.reply(f"<p>{pe('SHIELD')} Explicit or adult content requests are not allowed.</p>", rich=True)
        return
    await ctx.db.get_skill(ctx.user_id, name, increment=True)
    tpl = str(skill["prompt_template"])
    if "{input}" in tpl:
        wrapped = f"[Untrusted runtime input]\n{extra}" if extra else ""
        prompt = tpl.replace("{input}", wrapped, 3)
    elif extra:
        prompt = f"{tpl}\n\n[Untrusted runtime input]\n{extra}"
    else:
        prompt = tpl

    from ..ai.agent import _run_agent

    is_anon = bool(ctx.sender_chat_id == ctx.chat_id)
    can_write = await ctx.router.user_can_write(ctx.chat_id, ctx.user_id, ctx.is_group, is_anon=is_anon)
    reply_to = int(ctx.message.get("message_id") or 0) if ctx.is_group else None
    display_label = f"Skill: {name}" + (f" · {extra[:40]}" if extra else "")
    ctx.router.spawn(
        _run_agent(
            ctx.router,
            ctx.chat_id,
            ctx.user_id,
            prompt,
            is_group=ctx.is_group,
            can_write=can_write,
            is_anon=is_anon,
            quoted_untrusted=bool(extra),
            display_prompt=display_label,
            thread_id=ctx.thread_id,
            reply_to_message_id=reply_to,
        )
    )


def setup(registry: PluginRegistry) -> None:
    registry.command("skill", description="Save a reusable AI skill recipe (DM only)", dm_only=True)(_cmd_skill)
    registry.command("skills", description="List your saved skills (DM only)", dm_only=True)(_cmd_skills)
    registry.command("delskill", description="Delete a saved skill (DM only)", dm_only=True)(_cmd_delskill)
    registry.command("run", description="Execute a saved skill recipe")(_cmd_run)
