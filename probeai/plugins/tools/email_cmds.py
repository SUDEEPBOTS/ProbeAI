from __future__ import annotations

import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from ...core.plugin_loader import CallbackContext, CommandContext, PluginRegistry
from ...core.safety import is_blocked_query
from ...tools.email_tools import (
    is_valid_email,
    list_received_emails,
    list_sent_emails,
    read_received_email,
    send_email,
)
from ...utils.emoji import button, esc, pe, small_caps

_DRAFT_TTL_SEC = 600.0
_MAX_DRAFTS = 100
_RATE_WINDOW_SEC = 600.0
_RATE_LIMIT_MAX = 5
_DRAFTS: Dict[str, Dict[str, Any]] = {}
_SEND_SLOTS: List[float] = []


def reserve_email_slot() -> Optional[float]:
    now = time.monotonic()
    _SEND_SLOTS[:] = [ts for ts in _SEND_SLOTS if (now - ts) < _RATE_WINDOW_SEC]
    if len(_SEND_SLOTS) >= _RATE_LIMIT_MAX:
        return None
    _SEND_SLOTS.append(now)
    return now


def release_email_slot(slot: float) -> None:
    try:
        _SEND_SLOTS.remove(slot)
    except ValueError:
        pass


def _clean_subject(val: str) -> str:
    return re.sub(r"[\r\n\x00]+", " ", (val or "")).strip()[:180]


def _prune_drafts() -> None:
    now = time.monotonic()
    expired = [k for k, v in _DRAFTS.items() if (now - v["ts"]) > _DRAFT_TTL_SEC]
    for k in expired:
        _DRAFTS.pop(k, None)
    if len(_DRAFTS) > _MAX_DRAFTS:
        oldest = sorted(_DRAFTS.items(), key=lambda kv: kv[1]["ts"])[: len(_DRAFTS) - _MAX_DRAFTS]
        for k, _ in oldest:
            _DRAFTS.pop(k, None)


def create_email_draft(owner_uid: int, to_addr: str, subject: str, body_text: str) -> Tuple[Optional[str], str]:
    _prune_drafts()
    to_clean = (to_addr or "").strip()
    if not is_valid_email(to_clean):
        return None, "Invalid recipient email address."
    subj = _clean_subject(subject)
    body = (body_text or "").strip()[:4000]
    if not subj:
        return None, "Email subject cannot be empty."
    if not body:
        return None, "Email body cannot be empty."
    if is_blocked_query(f"{subj} {body}"):
        return None, "Blocked: explicit or abusive content is not allowed."
    draft_id = secrets.token_hex(8)
    while draft_id in _DRAFTS:
        draft_id = secrets.token_hex(8)
    _DRAFTS[draft_id] = {
        "owner_uid": int(owner_uid),
        "to": to_clean,
        "subject": subj,
        "body": body,
        "ts": time.monotonic(),
    }
    return draft_id, ""


def draft_card(draft_id: str, from_addr: str) -> Tuple[str, dict]:
    d = _DRAFTS[draft_id]
    raw_body = d["body"]
    preview_raw = raw_body[:900] + ("..." if len(raw_body) > 900 else "")
    preview = esc(preview_raw)
    rich = (
        f"<h3>{pe('INFO')} Confirm Email</h3>"
        f"<ul>"
        f"<li><b>From:</b> <code>{esc(from_addr)}</code></li>"
        f"<li><b>To:</b> <code>{esc(d['to'])}</code></li>"
        f"<li><b>Subject:</b> {esc(d['subject'])}</li>"
        f"</ul>"
        f"<details><summary>{pe('LIST')} Message Preview</summary><pre>{preview}</pre></details>"
        f"<p><i>Expires in 10 minutes. Only you can confirm sending.</i></p>"
    )
    kb = {
        "inline_keyboard": [
            [
                button(small_caps("send now"), callback_data=f"mail:send:{draft_id}", icon="CHECK", style="success"),
                button(small_caps("cancel"), callback_data=f"mail:cancel:{draft_id}", icon="CLOSE", style="danger"),
            ]
        ]
    }
    return rich, kb


def _sent_card(data: Dict[str, Any], owner_uid: int) -> Tuple[str, dict]:
    kb = {
        "inline_keyboard": [
            [
                button(small_caps("inbox"), callback_data=f"mail:inbox:{owner_uid}", icon="INFO", style="primary"),
                button(small_caps("refresh"), callback_data=f"mail:sent:{owner_uid}", icon="REFRESH"),
            ],
            [button(small_caps("close"), callback_data=f"nav:close:{owner_uid}", icon="CLOSE", style="danger")],
        ]
    }
    if not data.get("ok"):
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Failed to load sent emails.'))}</p>", kb
    items: List[Dict[str, str]] = data.get("emails") or []
    if not items:
        return f"<p>{pe('INFO')} No sent emails yet.</p>", kb
    rows = [
        f"<li><b>{esc(it['subject'])}</b><br>To: <code>{esc(it['to'])}</code> · <b>{esc(it['status'])}</b> · <i>{esc(it['created_at'])}</i></li>"
        for it in items[:8]
    ]
    return f"<h3>{pe('CHECK')} Sent Emails ({len(rows)})</h3><ul>{''.join(rows)}</ul>", kb


def _inbox_card(data: Dict[str, Any], owner_uid: int, reply_addr: str) -> Tuple[str, dict]:
    kb = {
        "inline_keyboard": [
            [
                button(small_caps("sent"), callback_data=f"mail:sent:{owner_uid}", icon="CHECK", style="primary"),
                button(small_caps("refresh"), callback_data=f"mail:inbox:{owner_uid}", icon="REFRESH"),
            ],
            [button(small_caps("close"), callback_data=f"nav:close:{owner_uid}", icon="CLOSE", style="danger")],
        ]
    }
    if not data.get("ok"):
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Failed to load inbox.'))}</p>", kb
    items: List[Dict[str, str]] = data.get("emails") or []
    if not items:
        hint = f"<code>{esc(reply_addr)}</code>" if reply_addr else "your configured domain"
        return f"<p>{pe('INFO')} No incoming replies yet at {hint}.</p>", kb
    rows = [
        f"<li><b>{esc(it['subject'])}</b><br>From: <code>{esc(it['from'])}</code> · <i>{esc(it['created_at'])}</i><br>ID: <code>{esc(it['id'])}</code></li>"
        for it in items[:8]
    ]
    return f"<h3>{pe('INFO')} Inbox Replies ({len(rows)})</h3><ul>{''.join(rows)}</ul>", kb


async def _cmd_mail(ctx: CommandContext) -> None:
    if not ctx.config.resend_api_key:
        await ctx.reply(f"<p>{pe('WARNING')} Email is not configured yet.</p>", rich=True)
        return
    raw = re.sub(r"^/mail(?:@\w+)?\s*", "", ctx.raw_text or "", count=1, flags=re.I).strip()
    parts = [p.strip() for p in raw.split("|", 2)]
    if len(parts) < 3:
        await ctx.reply(
            f"<p>{pe('INFO')} Usage: <code>/mail to@example.com | Subject | Message body</code></p>",
            rich=True,
        )
        return
    did, err = create_email_draft(ctx.user_id, parts[0], parts[1], parts[2])
    if not did:
        await ctx.reply(f"<p>{pe('WARNING')} {esc(err)}</p>", rich=True)
        return
    rich, kb = draft_card(did, ctx.config.email_from)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_sent(ctx: CommandContext) -> None:
    data = await list_sent_emails(ctx.router.http, ctx.config.resend_api_key, limit=8)
    rich, kb = _sent_card(data, ctx.user_id)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_inbox(ctx: CommandContext) -> None:
    data = await list_received_emails(ctx.router.http, ctx.config.resend_api_key, limit=8)
    reply_addr = ctx.config.email_reply_to or ctx.config.email_from
    rich, kb = _inbox_card(data, ctx.user_id, reply_addr)
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cmd_readmail(ctx: CommandContext) -> None:
    if not ctx.args:
        await ctx.reply(f"<p>{pe('INFO')} Usage: <code>/readmail &lt;email_id&gt;</code></p>", rich=True)
        return
    data = await read_received_email(ctx.router.http, ctx.config.resend_api_key, ctx.args[0])
    if not data.get("ok"):
        await ctx.reply(f"<p>{pe('WARNING')} {esc(data.get('error', 'Failed to read email.'))}</p>", rich=True)
        return
    rich = (
        f"<h3>{pe('INFO')} {esc(data['subject'])}</h3>"
        f"<ul>"
        f"<li><b>From:</b> <code>{esc(data['from'])}</code></li>"
        f"<li><b>Date:</b> <i>{esc(data['created_at'])}</i></li>"
        f"</ul>"
        f"<pre>{esc(data['text'][:1600])}</pre>"
    )
    kb = {"inline_keyboard": [[button(small_caps("close"), callback_data=f"nav:close:{ctx.user_id}", icon="CLOSE", style="danger")]]}
    await ctx.reply(rich, reply_markup=kb, rich=True)


async def _cb_mail(ctx: CallbackContext) -> None:
    cfg = ctx.router.config
    if ctx.user_id not in cfg.owner_ids:
        await ctx.answer("Owner only.", show_alert=True)
        return
    parts = ctx.data.split(":", 2)
    action = parts[1] if len(parts) > 1 else ""
    arg = parts[2] if len(parts) > 2 else ""

    if action in {"inbox", "sent"} and ctx.is_group:
        await ctx.answer("Use private chat to view emails.", show_alert=True)
        return

    if action == "inbox":
        await ctx.answer("Refreshing inbox...")
        data = await list_received_emails(ctx.router.http, cfg.resend_api_key, limit=8)
        rich, kb = _inbox_card(data, ctx.user_id, cfg.email_reply_to or cfg.email_from)
        await ctx.edit(rich, kb)
        return
    if action == "sent":
        await ctx.answer("Refreshing sent...")
        data = await list_sent_emails(ctx.router.http, cfg.resend_api_key, limit=8)
        rich, kb = _sent_card(data, ctx.user_id)
        await ctx.edit(rich, kb)
        return

    _prune_drafts()
    draft = _DRAFTS.get(arg)
    if not draft or draft["owner_uid"] != ctx.user_id:
        await ctx.answer("Draft expired or not yours.", show_alert=True)
        return

    if action == "cancel":
        _DRAFTS.pop(arg, None)
        await ctx.answer("Cancelled.")
        await ctx.edit(f"<p>{pe('CLOSE')} Email draft cancelled.</p>", None)
        return

    if action == "send":
        slot = reserve_email_slot()
        if slot is None:
            await ctx.answer("Rate limit: max 5 emails per 10 minutes.", show_alert=True)
            return
        _DRAFTS.pop(arg, None)
        await ctx.answer("Sending...")
        res = await send_email(
            ctx.router.http,
            cfg.resend_api_key,
            from_addr=cfg.email_from,
            to_addr=draft["to"],
            subject=draft["subject"],
            body_text=draft["body"],
            reply_to=cfg.email_reply_to,
        )
        if not res.get("ok"):
            release_email_slot(slot)
            await ctx.edit(f"<p>{pe('WARNING')} {esc(res.get('error', 'Failed to send email.'))}</p>", None)
            return
        rich = (
            f"<h3>{pe('CHECK')} Email Sent</h3>"
            f"<ul>"
            f"<li><b>To:</b> <code>{esc(res['to'])}</code></li>"
            f"<li><b>Subject:</b> {esc(res['subject'])}</li>"
            f"<li><b>ID:</b> <code>{esc(res['id'])}</code></li>"
            f"</ul>"
        )
        kb = {
            "inline_keyboard": [
                [button(small_caps("view sent"), callback_data=f"mail:sent:{ctx.user_id}", icon="INFO", style="primary")]
            ]
        }
        await ctx.edit(rich, kb)
        return

    await ctx.answer()


def setup(registry: PluginRegistry) -> None:
    registry.command("mail", description="Draft and send an email (owner only)", owner_only=True)(_cmd_mail)
    registry.command("sent", description="View sent emails & delivery status (owner DM only)", owner_only=True, dm_only=True)(_cmd_sent)
    registry.command("inbox", description="Check received email replies (owner DM only)", owner_only=True, dm_only=True)(_cmd_inbox)
    registry.command("readmail", description="Read a received email by ID (owner DM only)", owner_only=True, dm_only=True)(_cmd_readmail)
    registry.callback("mail:")(_cb_mail)
