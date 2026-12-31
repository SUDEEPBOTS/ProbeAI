from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable, List, Optional, Set

import httpx

from config import Config
from ..utils.emoji import pe, rich_messages_active, rich_to_plain_html
from .api import TelegramAPI, TelegramAPIError
from .db import Database
from .net_guard import build_safe_http_client
from .plugin_loader import CallbackContext, CommandContext, MessageContext, PluginRegistry

logger = logging.getLogger(__name__)

_CMD_RE = re.compile(r"^/([A-Za-z0-9_]+)(?:@([A-Za-z0-9_]+))?(?:\s+(.*))?$", re.S)


class Router:
    def __init__(self, config: Config, api: TelegramAPI, db: Database, registry: PluginRegistry) -> None:
        self.config = config
        self.api = api
        self.db = db
        self.registry = registry
        self.http: httpx.AsyncClient = build_safe_http_client(
            timeout_sec=12.0,
            max_connections=20,
            max_keepalive_connections=10,
        )
        self._tasks: Set[asyncio.Task] = set()
        self.bot_id: int = 0
        self.bot_username: str = ""
        self.bot_name: str = "ProbeAI"

    def spawn(self, coro: Awaitable[object]) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._on_task_done)
        return task

    def _on_task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.error("Background task failed: %s", exc, exc_info=exc)

    async def drain_tasks(self, timeout_sec: float = 5.0) -> None:
        pending = list(self._tasks)
        if not pending:
            return
        for task in pending:
            task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=timeout_sec)
        except asyncio.TimeoutError:
            pass
        self._tasks.clear()

    async def close(self) -> None:
        await self.drain_tasks()
        try:
            await self.http.aclose()
        except Exception:
            pass

    def _is_owner(self, user_id: int) -> bool:
        return bool(user_id and user_id in self.config.owner_ids)

    def _is_staff(self, user_id: int) -> bool:
        return bool(user_id and (user_id in self.config.staff_ids or user_id in self.config.owner_ids))

    async def _is_group_admin(self, chat_id: int, user_id: int, is_anon: bool = False) -> bool:
        if is_anon:
            return True
        if not user_id:
            return False
        try:
            member = await self.api.get_chat_member(chat_id, user_id)
            return str(member.get("status") or "") in {"creator", "administrator"}
        except Exception:
            return False

    async def user_can_write(self, chat_id: int, user_id: int, is_group: bool, *, is_anon: bool = False) -> bool:
        if self.config.allow_public_writes:
            return True
        if is_anon:
            return False
        return self._is_owner(user_id) or self._is_staff(user_id)

    async def _send_temp(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: Optional[dict] = None,
        ttl: int = 0,
        thread_id: Optional[int] = None,
        rich: bool = False,
        reply_to_message_id: Optional[int] = None,
    ) -> Optional[dict]:
        reply_params = (
            {"message_id": int(reply_to_message_id), "allow_sending_without_reply": True}
            if reply_to_message_id
            else None
        )
        try:
            if rich:
                fallback = None if rich_messages_active() else rich_to_plain_html(text)
                return await self.api.send_rich_message(
                    chat_id,
                    text,
                    fallback_reply_markup=reply_markup,
                    fallback_text=fallback,
                    reply_parameters=reply_params,
                    message_thread_id=thread_id,
                )
            return await self.api.send_message(
                chat_id,
                text,
                reply_markup=reply_markup,
                reply_parameters=reply_params,
                message_thread_id=thread_id,
            )
        except TelegramAPIError as exc:
            logger.debug("Send failed in %s: %s", chat_id, exc.description)
            return None

    async def _edit_card(
        self,
        chat_id: int,
        message_id: int,
        rich_html: str,
        fallback_kb: Optional[dict] = None,
    ) -> bool:
        try:
            fallback = None if rich_messages_active() else rich_to_plain_html(rich_html)
            await self.api.edit_rich_message(
                chat_id,
                message_id,
                rich_html,
                fallback_reply_markup=fallback_kb,
                fallback_text=fallback,
            )
            return True
        except TelegramAPIError as exc:
            if exc.is_message_gone:
                return True
            logger.debug("Edit failed in %s/%s: %s", chat_id, message_id, exc.description)
            return False

    async def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            await self._handle_callback(update["callback_query"])
            return
        if "message" in update:
            await self._handle_message(update["message"], is_edit=False)
            return
        if "edited_message" in update:
            await self._handle_message(update["edited_message"], is_edit=True)

    async def _handle_callback(self, cb: dict) -> None:
        cb_id = str(cb.get("id") or "")
        data = str(cb.get("data") or "")
        msg = cb.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id = int(chat.get("id") or 0)
        chat_type = str(chat.get("type") or "")
        msg_id = int(msg.get("message_id") or 0)
        from_user = cb.get("from") or {}
        user_id = int(from_user.get("id") or 0)
        is_group = chat_type in {"group", "supergroup"}
        handler = self.registry.find_callback(data)
        if not handler:
            if cb_id:
                try:
                    await self.api.answer_callback_query(cb_id)
                except Exception:
                    pass
            return
        ctx = CallbackContext(
            router=self,
            callback=cb,
            cb_id=cb_id,
            data=data,
            chat_id=chat_id,
            chat_type=chat_type,
            msg_id=msg_id,
            user_id=user_id,
            is_group=is_group,
            is_staff=self._is_staff(user_id),
        )
        try:
            await handler(ctx)
        except Exception:
            logger.exception("Callback handler failed for %s", data)
            if cb_id:
                try:
                    await self.api.answer_callback_query(cb_id, "Action failed.", show_alert=False)
                except Exception:
                    pass

    async def _handle_message(self, msg: dict, *, is_edit: bool) -> None:
        chat = msg.get("chat") or {}
        chat_id = int(chat.get("id") or 0)
        if not chat_id:
            return
        chat_type = str(chat.get("type") or "private")
        title = str(chat.get("title") or chat.get("first_name") or "")
        is_group = chat_type in {"group", "supergroup"}
        if not is_edit:
            try:
                await self.db.upsert_chat(chat_id, chat_type, title)
            except Exception:
                pass

        text = str(msg.get("text") or "").strip()
        if not is_edit and text.startswith("/"):
            m = _CMD_RE.match(text)
            if m:
                cmd = m.group(1).lower()
                mention = (m.group(2) or "").lower()
                if mention and self.bot_username and mention != self.bot_username.lower():
                    return
                meta = self.registry.commands.get(cmd)
                if meta:
                    raw_args = (m.group(3) or "").strip()
                    args: List[str] = raw_args.split() if raw_args else []
                    from_user = msg.get("from") or {}
                    user_id = int(from_user.get("id") or 0)
                    sender_chat = msg.get("sender_chat") or {}
                    sender_chat_id = int(sender_chat["id"]) if sender_chat.get("id") else None
                    is_anon = bool(sender_chat_id == chat_id)
                    effective_uid = sender_chat_id if (is_anon and sender_chat_id) else user_id
                    is_owner = (not is_anon) and self._is_owner(user_id)
                    is_staff = (not is_anon) and self._is_staff(user_id)
                    is_admin = (await self._is_group_admin(chat_id, user_id, is_anon=is_anon)) if is_group else False
                    ctx = CommandContext(
                        router=self,
                        message=msg,
                        chat_id=chat_id,
                        chat_type=chat_type,
                        user_id=effective_uid,
                        sender_chat_id=sender_chat_id,
                        cmd=cmd,
                        args=args,
                        raw_text=text,
                        is_group=is_group,
                        is_staff=is_staff,
                        is_owner=is_owner,
                        thread_id=msg.get("message_thread_id"),
                        is_admin=is_admin,
                    )
                    if meta.group_only and not is_group:
                        await ctx.reply(f"<p>{pe('INFO')} This command is only available in groups.</p>", rich=True)
                        return
                    if meta.dm_only and is_group:
                        await ctx.reply(f"<p>{pe('INFO')} Please use this command in private chat.</p>", rich=True)
                        return
                    if meta.owner_only and not is_owner:
                        await ctx.reply(f"<p>{pe('LOCK')} Owner permission required.</p>", rich=True)
                        return
                    if meta.staff_only and not is_staff:
                        await ctx.reply(f"<p>{pe('LOCK')} Staff permission required.</p>", rich=True)
                        return
                    if meta.admin_only and (not is_group or not (is_admin or is_staff or is_owner)):
                        await ctx.reply(f"<p>{pe('LOCK')} Group admin permission required.</p>", rich=True)
                        return
                    try:
                        await meta.handler(ctx)
                    except Exception:
                        logger.exception("Command /%s failed", cmd)
                        await ctx.reply(f"<p>{pe('WARNING')} Something went wrong. Please try again.</p>", rich=True)
                    return

        mctx = MessageContext(
            router=self,
            message=msg,
            chat_id=chat_id,
            chat_type=chat_type,
            is_edit=is_edit,
        )
        for hook, _ in self.registry.message_hooks:
            try:
                consumed = await hook(mctx)
                if consumed:
                    break
            except Exception:
                logger.exception("Message hook failed")
