from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import httpx

from ..utils.emoji import (
    disable_button_styles_runtime,
    disable_custom_emojis_runtime,
    disable_rich_messages_runtime,
    rich_messages_active,
    rich_to_plain_html,
    strip_premium_markup_text,
    strip_premium_reply_markup,
)

logger = logging.getLogger(__name__)


class TelegramAPIError(Exception):
    def __init__(self, method: str, code: int, description: str, retry_after: Optional[int] = None):
        super().__init__(f"Telegram API {method} failed ({code}): {description}")
        self.method = method
        self.code = code
        self.description = description
        self.retry_after = retry_after

    @property
    def is_permanent_chat_error(self) -> bool:
        desc = self.description.lower()

        if "have no rights" in desc or "not enough rights" in desc:
            return False
        return self.code in {403, 404} or any(
            marker in desc
            for marker in (
                "bot was blocked",
                "bot was kicked",
                "chat not found",
                "user is deactivated",
                "group chat was deactivated",
                "group is deactivated",
            )
        )

    @property
    def is_missing_rights_error(self) -> bool:
        desc = self.description.lower()
        return "have no rights" in desc or "not enough rights" in desc or "message can't be deleted" in desc

    @property
    def is_message_gone(self) -> bool:
        desc = self.description.lower()
        return any(
            marker in desc
            for marker in (
                "message to delete not found",
                "message can't be deleted",
                "message is not modified",
                "message identifier is not specified",
                "message to edit not found",
            )
        )

    @property
    def is_custom_emoji_error(self) -> bool:
        desc = self.description.lower()
        return self.code == 400 and any(
            marker in desc
            for marker in (
                "custom_emoji",
                "custom emoji",
                "emoji_id",
                "button_custom_emoji",
            )
        )

    @property
    def is_button_style_error(self) -> bool:
        desc = self.description.lower()
        return self.code == 400 and ("button_style" in desc or "invalid button style" in desc)

    @property
    def is_rich_unsupported_error(self) -> bool:
        desc = self.description.lower()
        if self.code in {404, 501} and ("not found" in desc or "sendrichmessage" in desc or "editrichmessage" in desc):
            return True
        if self.code == 400 and (
            "method not found" in desc
            or "unknown method" in desc
            or "sendrichmessage" in desc
            or "editrichmessage" in desc
            or "rich_message" in desc
            or "inputrichmessage" in desc
            or ("blocks" in desc and "required" in desc)
        ):
            return True
        return False


@dataclass
class APIMetrics:
    requests: int = 0
    errors: int = 0
    rate_limits: int = 0
    emoji_fallbacks: int = 0
    last_rtt_ms: float = 0.0


class TelegramAPI:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 40.0,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._own_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=10.0, read=timeout),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )
        self.metrics = APIMetrics()

    def _redact(self, text: str) -> str:
        if self._token:
            return text.replace(self._token, "<REDACTED_TOKEN>")
        return text

    async def close(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def call(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        max_retries: int = 3,
        timeout: Optional[float] = None,
    ) -> Any:
        url = f"{self._base_url}/bot{self._token}/{method}"
        payload = {k: v for k, v in (params or {}).items() if v is not None}

        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            t0 = time.monotonic()
            self.metrics.requests += 1
            try:
                kwargs: Dict[str, Any] = {"json": payload}
                if timeout is not None:
                    kwargs["timeout"] = timeout
                resp = await self._client.post(url, **kwargs)
                self.metrics.last_rtt_ms = (time.monotonic() - t0) * 1000.0
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                self.metrics.errors += 1
                last_exc = exc
                if attempt < max_retries:
                    await asyncio.sleep(min(8.0, 0.6 * (2 ** attempt)))
                    continue
                raise TelegramAPIError(method, 0, self._redact(str(exc))) from None

            try:
                data = resp.json()
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self.metrics.errors += 1
                if resp.status_code >= 500 and attempt < max_retries:
                    await asyncio.sleep(min(8.0, 0.7 * (2 ** attempt)))
                    continue
                raise TelegramAPIError(method, resp.status_code, f"Non-JSON response ({resp.status_code})")

            if data.get("ok"):
                return data.get("result")

            code = int(data.get("error_code") or resp.status_code or 0)
            desc = self._redact(str(data.get("description") or "Unknown error"))
            parameters = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
            retry_after_raw = parameters.get("retry_after")
            retry_after: Optional[int] = None
            if retry_after_raw is not None:
                try:
                    retry_after = int(retry_after_raw)
                except (TypeError, ValueError):
                    retry_after = None

            if code == 429 and retry_after is not None:
                self.metrics.rate_limits += 1
                wait_s = max(1, min(60, retry_after))
                if attempt < max_retries:
                    logger.warning("Rate limited on %s; sleeping %ss", method, wait_s)
                    await asyncio.sleep(wait_s + 0.15)
                    continue

            if code >= 500 and attempt < max_retries:
                self.metrics.errors += 1
                await asyncio.sleep(min(8.0, 0.7 * (2 ** attempt)))
                continue

            self.metrics.errors += 1
            raise TelegramAPIError(method, code, desc, retry_after=retry_after)

        raise TelegramAPIError(method, 0, self._redact(str(last_exc or "exhausted retries")))

    async def _call_with_emoji_fallback(self, method: str, params: Dict[str, Any]) -> Any:
        try:
            return await self.call(method, params)
        except TelegramAPIError as exc:
            is_emoji = exc.is_custom_emoji_error
            is_style = exc.is_button_style_error
            if not (is_emoji or is_style):
                raise
            self.metrics.emoji_fallbacks += 1
            clean = dict(params)
            changed = False
            if isinstance(clean.get("text"), str) and "<tg-emoji" in clean["text"]:
                clean["text"] = strip_premium_markup_text(clean["text"])
                changed = True
            if isinstance(clean.get("caption"), str) and "<tg-emoji" in clean["caption"]:
                clean["caption"] = strip_premium_markup_text(clean["caption"])
                changed = True
            if clean.get("reply_markup") is not None:
                stripped = strip_premium_reply_markup(clean["reply_markup"])
                if stripped != clean["reply_markup"]:
                    clean["reply_markup"] = stripped
                    changed = True
            if isinstance(clean.get("rich_message"), dict) and isinstance(clean["rich_message"].get("html"), str):
                import re
                rm_html = clean["rich_message"]["html"]
                new_html = rm_html
                if is_emoji and "<tg-emoji" in new_html:
                    new_html = strip_premium_markup_text(new_html)
                if is_style and "style=" in new_html:
                    new_html = re.sub(r'(<tg-button\b[^>]*?)\s+style="[^"]*"', r"\1", new_html, flags=re.IGNORECASE)
                if new_html != rm_html:
                    clean["rich_message"] = dict(clean["rich_message"], html=new_html)
                    changed = True
            if not changed:
                raise
            if is_style and not is_emoji:
                disable_button_styles_runtime(exc.description)
            else:
                disable_custom_emojis_runtime(exc.description)
            return await self.call(method, clean)


    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def get_updates(
        self,
        offset: Optional[int] = None,
        timeout: int = 30,
        allowed_updates: Optional[List[str]] = None,
    ) -> List[dict]:
        params: Dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": allowed_updates
            or ["message", "edited_message", "callback_query", "my_chat_member", "chat_member"],
        }
        if offset is not None:
            params["offset"] = offset
        res = await self.call("getUpdates", params, max_retries=1, timeout=timeout + 15.0)
        return res if isinstance(res, list) else []

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: Optional[str] = "HTML",
        reply_markup: Optional[dict] = None,
        reply_parameters: Optional[dict] = None,
        disable_web_page_preview: bool = True,
        disable_notification: bool = False,
        message_thread_id: Optional[int] = None,
    ) -> dict:
        params: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": reply_markup,
            "reply_parameters": reply_parameters,
            "link_preview_options": {"is_disabled": disable_web_page_preview},
            "disable_notification": disable_notification,
            "message_thread_id": message_thread_id,
        }
        return await self._call_with_emoji_fallback("sendMessage", params)

    async def edit_message_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        *,
        parse_mode: Optional[str] = "HTML",
        reply_markup: Optional[dict] = None,
        disable_web_page_preview: bool = True,
    ) -> dict:
        params: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": reply_markup,
            "link_preview_options": {"is_disabled": disable_web_page_preview},
        }
        return await self._call_with_emoji_fallback("editMessageText", params)

    async def send_rich_message(
        self,
        chat_id: int | str,
        rich_html: str,
        *,
        fallback_reply_markup: Optional[dict] = None,
        fallback_text: Optional[str] = None,
        reply_parameters: Optional[dict] = None,
        disable_notification: bool = False,
        message_thread_id: Optional[int] = None,
        skip_entity_detection: bool = True,
    ) -> dict:

        if rich_messages_active():
            params: Dict[str, Any] = {
                "chat_id": chat_id,
                "rich_message": {
                    "html": rich_html,
                    "skip_entity_detection": skip_entity_detection,
                },
                "reply_markup": fallback_reply_markup,
                "reply_parameters": reply_parameters,
                "disable_notification": disable_notification,
                "message_thread_id": message_thread_id,
            }
            try:
                return await self._call_with_emoji_fallback("sendRichMessage", params)
            except TelegramAPIError as exc:
                if "message text is empty" in exc.description.lower():
                    pass
                elif exc.is_rich_unsupported_error:
                    disable_rich_messages_runtime(exc.description)
                else:
                    raise
        plain = fallback_text if fallback_text is not None else rich_to_plain_html(rich_html)
        return await self.send_message(
            chat_id,
            plain,
            reply_markup=fallback_reply_markup,
            reply_parameters=reply_parameters,
            disable_notification=disable_notification,
            message_thread_id=message_thread_id,
        )

    async def edit_rich_message(
        self,
        chat_id: int | str,
        message_id: int,
        rich_html: str,
        *,
        fallback_reply_markup: Optional[dict] = None,
        fallback_text: Optional[str] = None,
        skip_entity_detection: bool = True,
    ) -> dict:

        if rich_messages_active():
            params: Dict[str, Any] = {
                "chat_id": chat_id,
                "message_id": message_id,
                "rich_message": {
                    "html": rich_html,
                    "skip_entity_detection": skip_entity_detection,
                },
                "reply_markup": fallback_reply_markup,
            }
            try:
                return await self._call_with_emoji_fallback("editMessageText", params)
            except TelegramAPIError as exc:
                if "message text is empty" in exc.description.lower():
                    pass
                elif exc.is_rich_unsupported_error:
                    disable_rich_messages_runtime(exc.description)
                else:
                    raise
        plain = fallback_text if fallback_text is not None else rich_to_plain_html(rich_html)
        return await self.edit_message_text(
            chat_id,
            message_id,
            plain,
            reply_markup=fallback_reply_markup,
        )

    async def restrict_chat_member(
        self,
        chat_id: int | str,
        user_id: int,
        *,
        until_date: int = 0,
    ) -> bool:

        return bool(
            await self.call(
                "restrictChatMember",
                {
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "permissions": {
                        "can_send_messages": False,
                        "can_send_audios": False,
                        "can_send_documents": False,
                        "can_send_photos": False,
                        "can_send_videos": False,
                        "can_send_video_notes": False,
                        "can_send_voice_notes": False,
                        "can_send_polls": False,
                        "can_send_other_messages": False,
                        "can_add_web_page_previews": False,
                    },
                    "until_date": until_date,
                },
                max_retries=1,
            )
        )

    async def unban_chat_member(
        self,
        chat_id: int | str,
        user_id: int,
        *,
        only_if_banned: bool = True,
    ) -> bool:
        return bool(
            await self.call(
                "unbanChatMember",
                {
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "only_if_banned": only_if_banned,
                },
                max_retries=1,
            )
        )

    async def unrestrict_chat_member(
        self,
        chat_id: int | str,
        user_id: int,
    ) -> bool:

        default_perms = {
            "can_send_messages": True,
            "can_send_audios": True,
            "can_send_documents": True,
            "can_send_photos": True,
            "can_send_videos": True,
            "can_send_video_notes": True,
            "can_send_voice_notes": True,
            "can_send_polls": True,
            "can_send_other_messages": True,
            "can_add_web_page_previews": True,
        }
        try:
            chat = await self.get_chat(chat_id)
            chat_perms = (chat or {}).get("permissions")
            if isinstance(chat_perms, dict) and chat_perms:
                perms = chat_perms
            else:
                perms = default_perms
        except TelegramAPIError:
            perms = default_perms
        return bool(
            await self.call(
                "restrictChatMember",
                {
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "permissions": perms,
                },
                max_retries=1,
            )
        )

    async def ban_chat_member(
        self,
        chat_id: int | str,
        user_id: int,
        *,
        until_date: int = 0,
        revoke_messages: bool = False,
    ) -> bool:
        return bool(
            await self.call(
                "banChatMember",
                {
                    "chat_id": chat_id,
                    "user_id": user_id,
                    "until_date": until_date,
                    "revoke_messages": revoke_messages,
                },
                max_retries=1,
            )
        )

    async def copy_message(
        self,
        chat_id: int | str,
        from_chat_id: int | str,
        message_id: int,
        *,
        reply_markup: Optional[dict] = None,
        disable_notification: bool = False,
    ) -> dict:
        return await self.call(
            "copyMessage",
            {
                "chat_id": chat_id,
                "from_chat_id": from_chat_id,
                "message_id": message_id,
                "reply_markup": reply_markup,
                "disable_notification": disable_notification,
            },
        )

    async def delete_message(self, chat_id: int | str, message_id: int) -> bool:
        try:
            return bool(await self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id}, max_retries=1))
        except TelegramAPIError as exc:
            if exc.is_message_gone:
                return False
            raise

    async def delete_messages(self, chat_id: int | str, message_ids: Sequence[int]) -> int:

        unique_ids = list(dict.fromkeys(int(m) for m in message_ids if int(m) > 0))
        if not unique_ids:
            return 0
        deleted = 0
        for i in range(0, len(unique_ids), 100):
            chunk = unique_ids[i : i + 100]
            if len(chunk) == 1:
                if await self.delete_message(chat_id, chunk[0]):
                    deleted += 1
                continue
            try:
                ok = await self.call(
                    "deleteMessages",
                    {"chat_id": chat_id, "message_ids": chunk},
                    max_retries=1,
                )
                if ok:
                    deleted += len(chunk)
            except TelegramAPIError as exc:
                if exc.is_permanent_chat_error:
                    raise
                if exc.is_message_gone or (exc.code == 400 and "deletemessages" in exc.description.lower()):
                    for mid in chunk:
                        try:
                            if await self.delete_message(chat_id, mid):
                                deleted += 1
                        except TelegramAPIError as inner:
                            if inner.is_permanent_chat_error:
                                raise
                            continue
                else:
                    raise
        return deleted

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        *,
        show_alert: bool = False,
        cache_time: int = 0,
    ) -> bool:
        return bool(
            await self.call(
                "answerCallbackQuery",
                {
                    "callback_query_id": callback_query_id,
                    "text": (text[:195] if text else None),
                    "show_alert": show_alert,
                    "cache_time": cache_time,
                },
                max_retries=1,
            )
        )

    async def get_chat(self, chat_id: int | str) -> dict:
        return await self.call("getChat", {"chat_id": chat_id}, max_retries=1)

    async def get_chat_member(self, chat_id: int | str, user_id: int) -> dict:
        return await self.call("getChatMember", {"chat_id": chat_id, "user_id": user_id}, max_retries=1)

    async def get_chat_administrators(self, chat_id: int | str) -> List[dict]:
        res = await self.call("getChatAdministrators", {"chat_id": chat_id}, max_retries=1)
        return res if isinstance(res, list) else []

    async def promote_chat_member(self, chat_id: int | str, user_id: int, **rights: bool) -> bool:
        params: Dict[str, Any] = {"chat_id": chat_id, "user_id": user_id}
        for k, v in rights.items():
            params[k] = bool(v)
        return bool(await self.call("promoteChatMember", params, max_retries=1))

    async def leave_chat(self, chat_id: int | str) -> bool:
        return bool(await self.call("leaveChat", {"chat_id": chat_id}, max_retries=1))

    async def set_my_commands(self, commands: List[Dict[str, str]], scope: Optional[dict] = None) -> bool:
        params: Dict[str, Any] = {"commands": commands}
        if scope:
            params["scope"] = scope
        return bool(await self.call("setMyCommands", params, max_retries=1))

    async def get_sticker_set(self, name: str) -> dict:
        return await self.call("getStickerSet", {"name": name}, max_retries=1)

    async def ping(self) -> float:
        t0 = time.monotonic()
        await self.get_me()
        return (time.monotonic() - t0) * 1000.0

    @staticmethod
    def pretty_json(obj: Any) -> str:
        return json.dumps(obj, ensure_ascii=False, indent=2)
