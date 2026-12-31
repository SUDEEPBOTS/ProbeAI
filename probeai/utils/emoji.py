from __future__ import annotations

import html
import logging
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

BLANK_BTN_TEXT = "\u2060"


VERIFIED_EMOJIS: Dict[str, Tuple[str, str]] = {
    "BOT": ("5825462540989115036", "🤖"),
    "USER": ("5827666275823787825", "👤"),
    "USERS_GROUP": ("5827713941370841285", "👥"),
    "CHAT_BUBBLE": ("5827942081443668919", "💬"),
    "SEND_PAPERPLANE": ("5409218053240008318", "✈️"),
    "BELL_NOTIFY": ("5409014205502207626", "🔔"),
    "MEGAPHONE": ("5825678839837106300", "📣"),
    "BROADCAST_LIVE": ("5825602698656884363", "📢"),
    "HELP_SUPPORT": ("5825820573757874356", "❓"),
    "INFO": ("5825941562986603674", "📝"),
    "WARNING": ("5827693651945333386", "⚠️"),
    "BAN_BLOCK": ("5825859554881053335", "🚫"),
    "CLOSE": ("5825926187003683752", "❌"),
    "CHECK": ("5825428125416170285", "✅"),
    "CHECK_CIRCLE": ("5825428125416170285", "✅"),
    "VERIFIED": ("5825428125416170285", "✅"),
    "PLUS": ("5827984167828201208", "➕"),
    "MINUS": ("4915890090917495591", "⛔️"),
    "REFRESH": ("5825546361570861949", "🔄"),
    "SEARCH": ("5825793390909857403", "🔍"),
    "SETTINGS": ("5825812769802298282", "⚙️"),
    "HOME": ("5845792927598538546", "🏠"),
    "MENU": ("5846156655493914756", "🎛"),
    "GRID": ("5827848472631451785", "🧩"),
    "BACK_ARROW": ("5825587309789061825", "◀️"),
    "FORWARD_ARROW": ("5408834199127864608", "➡️"),
    "LEFT_CHEVRON": ("5825587309789061825", "◀️"),
    "RIGHT_CHEVRON": ("5408834199127864608", "➡️"),
    "REPLY_UNDO": ("5409284148491726576", "⬅️"),
    "LINK": ("5825501766925429949", "🔗"),
    "COPY": ("5825443368255103751", "📄"),
    "EDIT_PENCIL": ("5825504597308875557", "✏️"),
    "TRASH": ("5825498592944595796", "🗑"),
    "POWER": ("5084813564145828384", "🪫"),
    "LOGOUT_EXIT": ("5408830295002593386", "📤"),
    "CROWN": ("5825946613868142812", "👑"),
    "TROPHY": ("5825818653907493302", "🏆"),
    "STAR": ("5825822845795574967", "⭐"),
    "SPARKLES": ("5827708710100672405", "✨"),
    "BRAIN": ("5827708710100672405", "✨"),
    "IDEA": ("5827708710100672405", "✨"),
    "DIAMOND": ("5825692888675131106", "💎"),
    "FIRE": ("5825905807383863340", "⚡"),
    "BOLT": ("5825905807383863340", "⚡"),
    "LOCK": ("4904500559203009298", "🔒"),
    "UNLOCK": ("5409320020058584473", "🔓"),
    "SHIELD": ("5825657455194939344", "🛡"),
    "SHIELD_CHECK": ("5825657455194939344", "🛡"),
    "KEY": ("4904500559203009298", "🔒"),
    "CLOCK": ("5825652103665689842", "🕒"),
    "TIMER": ("5825743968721182920", "⏱"),
    "CALENDAR": ("5825558872810594678", "📅"),
    "STATS": ("5825455411343403241", "📊"),
    "TRENDING_UP": ("5825469365692145936", "📈"),
    "SERVER": ("5825960752900481420", "🔧"),
    "DATABASE": ("5825960752900481420", "🔧"),
    "PING": ("5825905807383863340", "⚡"),
    "TERMINAL": ("5825960752900481420", "🔧"),
    "GLOBE": ("5825421721619933784", "🌐"),
    "FOLDER": ("5409111052719767901", "📁"),
    "RULES": ("5845901839379210963", "📜"),
    "IMAGE": ("5825765069895509345", "🖼"),
    "MUTE": ("5406742103378115459", "🔇"),
    "PIN": ("5409228133528252069", "📌"),
    "SLIDERS": ("5846156655493914756", "🎛"),
    "LIST": ("5825443368255103751", "📄"),
    "REPEAT": ("5825546361570861949", "🔄"),
    "QUEUE": ("5845901839379210963", "📜"),
    "SPEED": ("5825905807383863340", "⚡"),
    "STOP": ("5134537521518085000", "⏹"),
    "PLAY": ("5825965606213526937", "🎯"),
    "PAUSE": ("5825418212631650012", "👁"),
}

_SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
)


PACK_BY_FALLBACK: Dict[str, str] = {}
PACK_STATS: Dict[str, int] = {}
_PACK_RE_CACHE: Tuple[int, Optional[object]] = (0, None)

_MODE: str = "auto"
_AUTO_DISABLED: bool = False
_STYLE_DISABLED: bool = False
_RICH_MODE: str = "auto"
_RICH_DISABLED: bool = False


def configure_emoji_mode(mode: str) -> None:
    global _MODE, _AUTO_DISABLED, _STYLE_DISABLED
    _MODE = mode if mode in {"auto", "on", "off"} else "auto"
    _AUTO_DISABLED = False
    _STYLE_DISABLED = False


def configure_rich_mode(mode: str) -> None:
    global _RICH_MODE, _RICH_DISABLED
    _RICH_MODE = mode if mode in {"auto", "on", "off"} else "auto"
    _RICH_DISABLED = False


def disable_rich_messages_runtime(reason: str = "") -> None:
    global _RICH_DISABLED
    if _RICH_MODE == "auto" and not _RICH_DISABLED:
        _RICH_DISABLED = True
        logger.warning("Rich messages auto-disabled (fallback to HTML): %s", reason or "rejected")


def rich_messages_active() -> bool:
    if _RICH_MODE == "off":
        return False
    if _RICH_MODE == "auto" and _RICH_DISABLED:
        return False
    return True


def disable_custom_emojis_runtime(reason: str = "") -> None:
    global _AUTO_DISABLED
    if _MODE == "auto" and not _AUTO_DISABLED:
        _AUTO_DISABLED = True
        logger.warning("Custom emojis auto-disabled (fallback to Unicode): %s", reason or "rejected")


def disable_button_styles_runtime(reason: str = "") -> None:
    global _STYLE_DISABLED
    if not _STYLE_DISABLED:
        _STYLE_DISABLED = True
        logger.warning("Button styles auto-disabled (fallback to default): %s", reason or "rejected")


def button_styles_active() -> bool:
    return not _STYLE_DISABLED


def custom_emojis_active() -> bool:
    if _MODE == "off":
        return False
    if _MODE == "auto" and _AUTO_DISABLED:
        return False
    return True


def pe(key: str, fallback_override: Optional[str] = None) -> str:
    entry = VERIFIED_EMOJIS.get(key.upper())
    if entry:
        cid, fallback = entry
        fb = fallback_override or fallback
        if custom_emojis_active() and cid:
            return f'<tg-emoji emoji-id="{cid}">{html.escape(fb)}</tg-emoji>'
        return fb
    return fallback_override or "✨"


def replace_pack_emojis(text: str) -> str:
    if not text or not custom_emojis_active() or not PACK_BY_FALLBACK:
        return text
    global _PACK_RE_CACHE
    count = len(PACK_BY_FALLBACK)
    if _PACK_RE_CACHE[0] != count or _PACK_RE_CACHE[1] is None:
        import re

        keys = [k for k in PACK_BY_FALLBACK.keys() if k and not k.isascii()]
        if not keys:
            _PACK_RE_CACHE = (count, None)
            return text
        keys.sort(key=len, reverse=True)
        pat = re.compile(
            r"<tg-emoji\b[^>]*>.*?</tg-emoji>|(" + "|".join(re.escape(k) for k in keys) + r")",
            flags=re.DOTALL,
        )
        _PACK_RE_CACHE = (count, pat)
    pat = _PACK_RE_CACHE[1]
    if pat is None:
        return text

    def _sub(m: object) -> str:
        em = m.group(1)
        if not em:
            return m.group(0)
        cid = PACK_BY_FALLBACK.get(em)
        if not cid:
            return em
        return f'<tg-emoji emoji-id="{cid}">{html.escape(em)}</tg-emoji>'

    return pat.sub(_sub, text)


def emoji_id(key: str) -> Optional[str]:
    if not custom_emojis_active():
        return None
    entry = VERIFIED_EMOJIS.get(key.upper())
    return entry[0] if (entry and entry[0]) else None


def esc(text: object) -> str:

    return html.escape(str(text), quote=True)


def small_caps(text: str) -> str:
    return text.lower().translate(_SMALL_CAPS_MAP)


def button(
    text: str,
    *,
    callback_data: Optional[str] = None,
    url: Optional[str] = None,
    icon: Optional[str] = None,
    style: Optional[str] = None,
) -> dict:

    payload: dict = {"text": text}
    if callback_data is not None:
        payload["callback_data"] = callback_data
    elif url is not None:
        payload["url"] = url
    if icon:
        cid = emoji_id(icon)
        if cid:
            payload["icon_custom_emoji_id"] = cid
    if style in {"primary", "success", "danger"} and button_styles_active():
        payload["style"] = style
    return payload


def rich_btn(
    text: str,
    *,
    callback_data: Optional[str] = None,
    url: Optional[str] = None,
    icon: Optional[str] = None,
    style: Optional[str] = None,
) -> str:

    attrs: List[str] = []
    if callback_data is not None:
        attrs.append('type="callback_data"')
        attrs.append(f'data="{esc(callback_data)}"')
    elif url is not None:
        attrs.append('type="url"')
        attrs.append(f'url="{esc(url)}"')
    else:
        return esc(text)
    if style in {"primary", "success", "danger", "link"} and button_styles_active():
        attrs.append(f'style="{style}"')
    prefix = f"{pe(icon)} " if icon else ""
    return f'<tg-button {" ".join(attrs)}>{prefix}{esc(text)}</tg-button>'


def rich_to_plain_html(rich_html: str) -> str:

    import re

    out = re.sub(r"<tg-button\b[^>]*>.*?</tg-button>", "", rich_html, flags=re.DOTALL | re.IGNORECASE)
    out = re.sub(r"<details(?:\s+[^>]*)?>\s*<summary[^>]*>(.*?)</summary>(.*?)</details>", r"<blockquote expandable><b>\1</b>\n\2</blockquote>", out, flags=re.DOTALL | re.IGNORECASE)
    out = re.sub(r"<h[1-6][^>]*>(.*?)</h[1-6]>", r"<b>\1</b>\n", out, flags=re.DOTALL | re.IGNORECASE)
    out = re.sub(r"<hr\s*/?>", "\n", out, flags=re.IGNORECASE)
    out = re.sub(r"<p[^>]*>\s*</p>", "", out, flags=re.IGNORECASE)
    out = re.sub(r"</p>\s*", "\n", out, flags=re.IGNORECASE)
    out = re.sub(r"<p\b[^>]*>", "", out, flags=re.IGNORECASE)
    out = re.sub(r"<li>\s*", "▸ ", out, flags=re.IGNORECASE)
    out = re.sub(r"</li>", "\n", out, flags=re.IGNORECASE)
    out = re.sub(r"</?(?:ul|ol|aside|table|thead|tbody|tr|th|td|summary|details|cite|mark|tg-time|tg-button|tg-button-row)[^>]*>", "", out, flags=re.IGNORECASE)
    out = re.sub(r"<br\s*/?>", "\n", out, flags=re.IGNORECASE)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def strip_premium_markup_text(text: str) -> str:

    import re

    return re.sub(r'<tg-emoji\s+emoji-id="[^"]+">(.*?)</tg-emoji>', r"\1", text, flags=re.DOTALL)


def strip_premium_reply_markup(reply_markup: Optional[dict]) -> Optional[dict]:

    if not isinstance(reply_markup, dict):
        return reply_markup
    out = dict(reply_markup)
    if "inline_keyboard" in out and isinstance(out["inline_keyboard"], list):
        new_rows: List[List[dict]] = []
        for row in out["inline_keyboard"]:
            new_row = []
            for btn in row:
                if isinstance(btn, dict):
                    clean = {k: v for k, v in btn.items() if k not in {"icon_custom_emoji_id", "style"}}
                    new_row.append(clean)
            new_rows.append(new_row)
        out["inline_keyboard"] = new_rows
    return out


async def sync_sticker_packs(api: object, pack_names: Iterable[str]) -> Dict[str, int]:

    global _PACK_RE_CACHE
    PACK_STATS.clear()
    PACK_BY_FALLBACK.clear()
    _PACK_RE_CACHE = (0, None)
    for name in pack_names:
        name = name.strip()
        if not name:
            continue
        try:
            ss = await api.get_sticker_set(name)
        except Exception as exc:
            logger.debug("Emoji pack sync skipped for %s: %s", name, exc)
            continue
        stickers = (ss or {}).get("stickers") or []
        count = 0
        for st in stickers:
            cid = st.get("custom_emoji_id")
            em = st.get("emoji")
            if cid and em and em not in PACK_BY_FALLBACK:
                PACK_BY_FALLBACK[em] = str(cid)
                count += 1
        PACK_STATS[name] = len(stickers)
        logger.info("Synced emoji pack %s: %d items (%d new fallback aliases)", name, len(stickers), count)
    return dict(PACK_STATS)
