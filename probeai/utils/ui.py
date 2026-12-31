from __future__ import annotations

import html
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .emoji import VERIFIED_EMOJIS, button, custom_emojis_active, esc, pe, replace_pack_emojis, small_caps

_MD_LINK_RE = re.compile(r"\[([^\]\n]{1,120})\]\((https?://[^\s\)\"<>]{1,400})\)")
_MD_BARE_URL_RE = re.compile(r"https?://[^\s<>\"'`]+")
_MD_BOLD_RE = re.compile(r"\*\*(?=\S)([^\n*]{1,300}?)(?<=\S)\*\*")
_MD_MARK_RE = re.compile(r"(?<!=)==(?=\S)((?:(?!==)[^\n]){1,120}?)(?<=\S)==(?!=)")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*(?=\S)([^\n*]{1,200}?)(?<=\S)\*(?!\*)")
_MD_CODE_RE = re.compile(r"`([^`\n]{1,240})`")
_INLINE_FENCE_RE = re.compile(r"```(?:[A-Za-z0-9_+#-]*[ \t]+)?([^\n`]+?)```")
_FENCE_LANG_RE = re.compile(r"^[A-Za-z0-9_+#-]*$")
_DETAILS_OPEN_RE = re.compile(r"^:::details\s+(.+)$", re.I)
_DETAILS_CLOSE_RE = re.compile(r"^:::$")
_KEYCAP_LINE_RE = re.compile(r"^([ \t]*)(?:([0-9])\ufe0f?\u20e3|(🔟))(?=[ \t]|$)", re.M)
_KEYCAP_RE = re.compile(r"([0-9#*])\ufe0f?\u20e3|🔟")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_BOLD_NUM_HEAD_RE = re.compile(
    r"^\*\*(?:\d+[.)]\s+|Step\s+\d+[:.)]\s+)[^\n*]{2,90}\*\*\s*$",
    re.I,
)
_HR_RE = re.compile(r"^(?:[-*_=][ \t]*){3,}$")
_SETEXT_H_RE = re.compile(r"^={3,}\s*$")
_HEADING_ICON_RULES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:fast|speed|perf|performance|latency|quick|short|tldr|summary|answer)\b", re.I), "BOLT"),
    (re.compile(r"\b(?:security|auth|safe|privacy|guard|shield|ssl|token)\b", re.I), "SHIELD"),
    (re.compile(r"\b(?:search|find|lookup|news|check|fact|verify)\b", re.I), "SEARCH"),
    (re.compile(r"\b(?:warn|warning|error|risk|cons|limit|issue|bug|avoid|never|caveat)\b", re.I), "WARNING"),
    (re.compile(r"\b(?:github|repo|star|fork|release|source)\b", re.I), "DATABASE"),
    (re.compile(r"\b(?:highlight|feature|key|core|main|overview|compare|vs)\b", re.I), "SPARKLES"),
    (re.compile(r"\b(?:pro|pros|best|pick|when|tip|benefit|fayda|good|why|winner)\b", re.I), "CHECK"),
    (re.compile(r"\b(?:api|http|curl|endpoint|rest|backend|django|fastapi|code|python|rust|js|dev|sql|db|server)\b", re.I), "TERMINAL"),
    (re.compile(r"\b(?:stat|metric|number|benchmark|price|cost|data)\b", re.I), "STATS"),
    (re.compile(r"\b(?:step|how|setup|install|guide|use|run)\b", re.I), "PLAY"),
    (re.compile(r"\b(?:note|detail|extra|more|info|about|conclusion)\b", re.I), "INFO"),
)


def _decorate_heading(title_html: str) -> str:
    if not title_html or not custom_emojis_active() or "<tg-emoji" in title_html:
        return title_html
    plain = re.sub(r"<[^>]+>", " ", title_html)
    for pat, key in _HEADING_ICON_RULES:
        if pat.search(plain):
            return f"{pe(key)} {title_html}"
    return f"{pe('LIST')} {title_html}"
_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_BULLET_RE = re.compile(r"^[-*•]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)*\s*\|?$")
_EMOJI_TAG_RE = re.compile(r"\[\[([A-Z0-9_]{2,24})\]\]")
_EMPTY_TAG_RE = re.compile(r"<(mark|b|i)>\s*</\1>")
_AUTO_SEC_RE = re.compile(
    r"(<h4>.*?</h4>|<p><b>(?:\d+[.)]\s+|Step\s+\d+[:.)]\s+)(?:(?!</b>|<br>).){2,180}</b></p>)",
    re.S | re.I,
)

_UNICODE_TO_PE: Dict[str, str] = {
    "🚀": "FIRE",
    "🔥": "FIRE",
    "✨": "SPARKLES",
    "💡": "IDEA",
    "🤖": "BOT",
    "✅": "CHECK",
    "☑️": "CHECK",
    "✔️": "CHECK",
    "✔": "CHECK",
    "❌": "CLOSE",
    "✖️": "CLOSE",
    "✖": "CLOSE",
    "🚫": "BAN_BLOCK",
    "⛔️": "MINUS",
    "⛔": "MINUS",
    "⚠️": "WARNING",
    "⚠": "WARNING",
    "❗": "WARNING",
    "❕": "WARNING",
    "🔍": "SEARCH",
    "🔎": "SEARCH",
    "🧭": "SEARCH",
    "⚡": "BOLT",
    "⭐": "STAR",
    "🌟": "STAR",
    "📊": "STATS",
    "📈": "TRENDING_UP",
    "📦": "DATABASE",
    "💾": "DATABASE",
    "🗄️": "DATABASE",
    "🗄": "DATABASE",
    "🔗": "LINK",
    "⏱️": "TIMER",
    "⏱": "TIMER",
    "🕒": "CLOCK",
    "🕐": "CLOCK",
    "⏰": "CLOCK",
    "⏲️": "CLOCK",
    "⏲": "CLOCK",
    "🛡️": "SHIELD",
    "🛡": "SHIELD",
    "🔒": "LOCK",
    "🔐": "LOCK",
    "🔓": "UNLOCK",
    "🌐": "GLOBE",
    "🌍": "GLOBE",
    "🌎": "GLOBE",
    "🌏": "GLOBE",
    "🛰️": "GLOBE",
    "🛰": "GLOBE",
    "📝": "INFO",
    "ℹ️": "INFO",
    "ℹ": "INFO",
    "🗞️": "INFO",
    "🗞": "INFO",
    "🔧": "TERMINAL",
    "🛠️": "TERMINAL",
    "🛠": "TERMINAL",
    "💻": "TERMINAL",
    "⚙️": "SETTINGS",
    "⚙": "SETTINGS",
    "💬": "CHAT_BUBBLE",
    "👤": "USER",
    "👥": "USERS_GROUP",
    "🏆": "TROPHY",
    "👑": "CROWN",
    "💎": "DIAMOND",
    "🎯": "PLAY",
    "📅": "CALENDAR",
    "🗓️": "CALENDAR",
    "🗓": "CALENDAR",
    "🔄": "REFRESH",
    "🔁": "REPEAT",
    "📌": "PIN",
    "📍": "PIN",
    "📄": "LIST",
    "📓": "LIST",
    "🗒️": "LIST",
    "🗒": "LIST",
    "📚": "RULES",
    "📜": "RULES",
    "📶": "PING",
    "📡": "PING",
    "❓": "HELP_SUPPORT",
    "❔": "HELP_SUPPORT",
    "📰": "INFO",
    "👋": "SPARKLES",
    "😊": "SPARKLES",
    "😄": "SPARKLES",
    "👍": "CHECK",
    "🎉": "FIRE",
    "🧠": "BRAIN",
    "👉": "FORWARD_ARROW",
    "➡️": "FORWARD_ARROW",
    "➡": "FORWARD_ARROW",
    "⬅️": "BACK_ARROW",
    "⬅": "BACK_ARROW",
    "◀️": "BACK_ARROW",
    "◀": "BACK_ARROW",
    "↩️": "REPLY_UNDO",
    "↩": "REPLY_UNDO",
    "👇": "INFO",
    "📎": "LINK",
    "🔹": "SPARKLES",
    "🔸": "SPARKLES",
    "▪️": "FORWARD_ARROW",
    "▪": "FORWARD_ARROW",
    "▶️": "PLAY",
    "▶": "PLAY",
    "🟢": "CHECK",
    "🔴": "CLOSE",
    "🟡": "WARNING",
    "🔵": "INFO",
    "⚔️": "BOLT",
    "⚖️": "STATS",
    "🔑": "KEY",
    "🗝️": "KEY",
    "🗝": "KEY",
    "🧩": "GRID",
    "⏳": "TIMER",
    "💥": "BOLT",
    "📋": "LIST",
    "📖": "RULES",
    "🗂️": "FOLDER",
    "📁": "FOLDER",
    "🗑️": "TRASH",
    "🗑": "TRASH",
    "✏️": "EDIT_PENCIL",
    "✏": "EDIT_PENCIL",
    "🏠": "HOME",
    "🎛️": "MENU",
    "🎛": "MENU",
    "➕": "PLUS",
    "➖": "MINUS",
    "✉️": "SEND_PAPERPLANE",
    "📧": "SEND_PAPERPLANE",
    "✈️": "SEND_PAPERPLANE",
    "✈": "SEND_PAPERPLANE",
    "📤": "LOGOUT_EXIT",
    "🔔": "BELL_NOTIFY",
    "📣": "MEGAPHONE",
    "📢": "BROADCAST_LIVE",
    "🧑‍💻": "TERMINAL",
    "👨‍💻": "TERMINAL",
}
_UNICODE_PE_RE = re.compile(
    "|".join(re.escape(k) for k in sorted(_UNICODE_TO_PE.keys(), key=len, reverse=True))
)


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError, OverflowError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError, OverflowError):
        return default


def _clip_smart(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = max(1, limit - 3)
    chunk = text[:cut]
    nl = chunk.rfind("\n")
    sp = chunk.rfind(" ")
    best = nl if nl >= int(cut * 0.72) else (sp if sp >= int(cut * 0.80) else cut)
    clipped = text[:best].rstrip()
    if not clipped:
        clipped = chunk.rstrip()
    return clipped + "..."


def _clip_escaped_pre(raw: str, max_escaped_len: int) -> str:
    if max_escaped_len <= 0:
        return ""
    text = str(raw or "")
    if len(text) > max_escaped_len:
        text = text[:max_escaped_len]
    escaped = esc(text)
    if len(escaped) <= max_escaped_len:
        return escaped
    lo, hi = 0, len(text)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = esc(text[:mid])
        if len(cand) <= max_escaped_len:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _clip_summary_raw(raw: str, max_len: int = 100) -> str:
    s = (raw or "").strip()
    if len(s) <= max_len:
        return s
    cut = max_len
    open_tag = s.rfind("[[", 0, cut)
    if open_tag != -1 and s.find("]]", open_tag, cut) == -1:
        cut = open_tag
    sp = s.rfind(" ", 0, cut)
    if sp >= int(max_len * 0.65):
        cut = sp
    clipped = s[:cut].rstrip(" ,;:-")
    if clipped.count("`") % 2 == 1:
        clipped = clipped.rsplit("`", 1)[0].rstrip()
    if clipped.count("==") % 2 == 1:
        clipped = clipped.rsplit("==", 1)[0].rstrip()
    return (clipped or s[:max_len].rstrip())[:max_len]


def _unwrap_outer_bold(fragment: str) -> str:
    s = fragment.strip()
    if s.startswith("<b>") and s.endswith("</b>") and s.count("<b>") == 1 and s.count("</b>") == 1:
        return s[3:-4].strip()
    return s


def _apply_premium_emojis(escaped_html: str) -> str:
    out = _KEYCAP_RE.sub(lambda m: (f"{m.group(1)}." if m.group(1) in "0123456789" else m.group(1)) if m.group(1) else "10.", escaped_html)
    if custom_emojis_active():
        out = _UNICODE_PE_RE.sub(lambda m: pe(_UNICODE_TO_PE[m.group(0)]), out)
        out = replace_pack_emojis(out)
    dropped = False

    def _tag_sub(m: re.Match[str]) -> str:
        nonlocal dropped
        key = m.group(1)
        if key in VERIFIED_EMOJIS:
            return pe(key)
        dropped = True
        return ""

    out = _EMOJI_TAG_RE.sub(_tag_sub, out)
    if dropped:
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = _EMPTY_TAG_RE.sub("", out)
        out = out.strip() if not out.strip() else out
    return out


def safe_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw or len(raw) > 512:
        return ""
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ""
    return raw


def _render_inline(raw: str, stash_fn: Any, *, allow_links: bool = True) -> str:
    s = _MD_CODE_RE.sub(lambda m: stash_fn(f"<code>{html.escape(m.group(1), quote=False)}</code>"), raw)

    def _link_sub(m: re.Match[str]) -> str:
        label = html.escape(m.group(1), quote=False)
        if not allow_links:
            return label
        url = safe_http_url(m.group(2))
        if not url:
            return label
        return stash_fn(f'<a href="{esc(url)}">{label}</a>')

    s = _MD_LINK_RE.sub(_link_sub, s)

    def _bare_url_sub(m: re.Match[str]) -> str:
        u = m.group(0)
        trimmed = u.rstrip("*")
        tail = u[len(trimmed):]
        return stash_fn(html.escape(trimmed, quote=False)) + tail

    s = _MD_BARE_URL_RE.sub(_bare_url_sub, s)
    s = html.escape(s, quote=False)
    s = _MD_MARK_RE.sub(r"<mark>\1</mark>", s)
    s = _MD_BOLD_RE.sub(r"<b>\1</b>", s)
    s = _MD_ITALIC_RE.sub(r"<i>\1</i>", s)
    out = _apply_premium_emojis(s)
    return _EMPTY_TAG_RE.sub("", out)


def _extract_code_fences(text: str, stash_fn: Any) -> str:
    lines = text.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            rest = stripped[3:]
            if "```" in rest:
                body, _, after = rest.partition("```")
                if not after.strip():
                    body_s = body.strip()
                    if body_s:
                        out.append(stash_fn(f"<pre>{html.escape(body_s, quote=False)}</pre>"))
                    i += 1
                    continue
            if _FENCE_LANG_RE.fullmatch(rest.strip()):
                code_lines: List[str] = []
                i += 1
                while i < len(lines):
                    cur_s = lines[i].strip()
                    if cur_s.startswith("```") and cur_s[3:].strip() == "":
                        i += 1
                        break
                    code_lines.append(lines[i])
                    i += 1
                code_body = "\n".join(code_lines).strip("\n")
                if code_body:
                    out.append(stash_fn(f"<pre>{html.escape(code_body, quote=False)}</pre>"))
                continue
        if "```" in raw_line:
            raw_line = _INLINE_FENCE_RE.sub(
                lambda m: stash_fn(f"<code>{html.escape(m.group(1), quote=False)}</code>"),
                raw_line,
            )
        out.append(raw_line)
        i += 1
    return "\n".join(out)


def _split_table_row(line: str) -> List[str]:
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def _is_block_boundary(lines: List[str], idx: int, ph_re: re.Pattern[str]) -> bool:
    cur = lines[idx].strip()
    if (
        not cur
        or ph_re.fullmatch(cur)
        or _DETAILS_OPEN_RE.match(cur)
        or _DETAILS_CLOSE_RE.match(cur)
        or _HEADING_RE.match(cur)
        or _BOLD_NUM_HEAD_RE.match(cur)
        or _HR_RE.match(cur)
        or _QUOTE_RE.match(cur)
        or _BULLET_RE.match(cur)
        or _ORDERED_RE.match(cur)
    ):
        return True
    if "|" in cur and idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1].strip()):
        return True
    return False


def _render_blocks(
    lines: List[str],
    stash_fn: Any,
    ph_re: re.Pattern[str],
    *,
    allow_details: bool = True,
) -> List[str]:
    blocks: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln or _HR_RE.match(ln) or _DETAILS_CLOSE_RE.match(ln):
            i += 1
            continue
        dm = _DETAILS_OPEN_RE.match(ln)
        if dm:
            summary_raw = _clip_summary_raw(dm.group(1), 100)
            summary_html = _unwrap_outer_bold(_render_inline(summary_raw, stash_fn, allow_links=False)).strip()
            inner_lines: List[str] = []
            depth = 1
            i += 1
            while i < len(lines):
                cur_s = lines[i].strip()
                if _DETAILS_OPEN_RE.match(cur_s):
                    depth += 1
                    inner_lines.append(lines[i])
                elif _DETAILS_CLOSE_RE.match(cur_s):
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                    inner_lines.append(lines[i])
                else:
                    inner_lines.append(lines[i])
                i += 1
            inner_blocks = _render_blocks(inner_lines, stash_fn, ph_re, allow_details=False)
            if inner_blocks:
                if allow_details and summary_html:
                    inner_joined = "".join(inner_blocks)
                    blocks.append(stash_fn(f"<details><summary>{_decorate_heading(summary_html)}</summary>{inner_joined}</details>"))
                else:
                    if summary_html:
                        blocks.append(f"<h4>{_decorate_heading(summary_html)}</h4>")
                    blocks.extend(inner_blocks)
            continue
        if ph_re.fullmatch(ln):
            blocks.append(ln)
            i += 1
            continue
        if i + 1 < len(lines) and _SETEXT_H_RE.match(lines[i + 1].strip()) and not _HR_RE.match(ln):
            title_html = _render_inline(ln, stash_fn)
            if title_html:
                blocks.append(f"<h4>{_decorate_heading(title_html)}</h4>")
            i += 2
            continue
        hm = _HEADING_RE.match(ln)
        if hm:
            title_html = _render_inline(hm.group(2).strip(), stash_fn)
            if title_html:
                blocks.append(f"<h4>{_decorate_heading(title_html)}</h4>")
            i += 1
            continue
        if _BOLD_NUM_HEAD_RE.match(ln):
            title_html = _render_inline(ln, stash_fn)
            if title_html:
                blocks.append(f"<p>{title_html}</p>")
            i += 1
            continue
        if "|" in ln and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip()):
            headers = _split_table_row(ln)
            i += 2
            row_items: List[str] = []
            while i < len(lines):
                rline = lines[i].strip()
                if (
                    not rline
                    or "|" not in rline
                    or ph_re.fullmatch(rline)
                    or _DETAILS_OPEN_RE.match(rline)
                    or _DETAILS_CLOSE_RE.match(rline)
                    or _HEADING_RE.match(rline)
                    or _BOLD_NUM_HEAD_RE.match(rline)
                    or _HR_RE.match(rline)
                    or _QUOTE_RE.match(rline)
                    or _BULLET_RE.match(rline)
                    or _ORDERED_RE.match(rline)
                    or (i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip()))
                ):
                    break
                cols = _split_table_row(rline)
                if cols:
                    first_raw = cols[0].strip()
                    first = _unwrap_outer_bold(_render_inline(first_raw, stash_fn)) if first_raw else ""
                    rest_parts: List[str] = []
                    for idx, val in enumerate(cols[1:], 1):
                        if not val:
                            continue
                        col_lbl = headers[idx] if idx < len(headers) else ""
                        v_html = _render_inline(val, stash_fn)
                        if col_lbl and len(headers) > 2:
                            clean_lbl = _apply_premium_emojis(esc(re.sub(r"[*_`]", "", col_lbl).strip()))
                            rest_parts.append(f"<i>{clean_lbl}:</i> {v_html}")
                        else:
                            rest_parts.append(v_html)
                    tail = " · ".join(rest_parts)
                    if first and tail:
                        row_items.append(f"<li><b>{first}</b> — {tail}</li>")
                    elif first:
                        row_items.append(f"<li><b>{first}</b></li>")
                    elif tail:
                        row_items.append(f"<li>{tail}</li>")
                i += 1
            if row_items:
                blocks.append(f"<ul>{''.join(row_items)}</ul>")
            continue
        if _QUOTE_RE.match(ln):
            q_lines: List[str] = []
            while i < len(lines):
                qm = _QUOTE_RE.match(lines[i].strip())
                if not qm:
                    break
                q_lines.append(_render_inline(qm.group(1), stash_fn))
                i += 1
            while q_lines and not q_lines[0].strip():
                q_lines.pop(0)
            while q_lines and not q_lines[-1].strip():
                q_lines.pop()
            if q_lines:
                blocks.append(f"<blockquote>{'<br>'.join(q_lines)}</blockquote>")
            continue
        if _BULLET_RE.match(ln):
            items: List[str] = []
            while i < len(lines):
                bm = _BULLET_RE.match(lines[i].strip())
                if not bm:
                    break
                rendered = _render_inline(bm.group(1), stash_fn)
                if rendered:
                    items.append(f"<li>{rendered}</li>")
                i += 1
            if items:
                blocks.append(f"<ul>{''.join(items)}</ul>")
            continue
        if _ORDERED_RE.match(ln):
            items = []
            while i < len(lines):
                om = _ORDERED_RE.match(lines[i].strip())
                if not om:
                    break
                rendered = _render_inline(om.group(1), stash_fn)
                if rendered:
                    items.append(f"<li>{rendered}</li>")
                i += 1
            if items:
                blocks.append(f"<ol>{''.join(items)}</ol>")
            continue
        para_lines: List[str] = []
        while i < len(lines):
            if _is_block_boundary(lines, i, ph_re):
                break
            rendered = _render_inline(lines[i].strip(), stash_fn)
            if rendered:
                para_lines.append(rendered)
            i += 1
        if para_lines:
            blocks.append(f"<p>{'<br>'.join(para_lines)}</p>")
    return blocks


def md_to_safe_html(text: str) -> str:
    if not text:
        return ""
    placeholders: List[Tuple[str, str]] = []
    nonce = secrets.token_hex(6)
    ph_re = re.compile(rf"__PH_{nonce}_\d+__")

    def _stash(fragment: str) -> str:
        token = f"__PH_{nonce}_{len(placeholders)}__"
        placeholders.append((token, fragment))
        return token

    work = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    work = _extract_code_fences(work, _stash)
    work = _KEYCAP_LINE_RE.sub(lambda m: f"{m.group(1)}{m.group(2) if m.group(2) else '10'}.", work)
    blocks = _render_blocks(work.split("\n"), _stash, ph_re, allow_details=True)
    out = "\n".join(blocks)
    for token, frag in reversed(placeholders):
        out = out.replace(token, frag)
    return out


def _fmt_num(val: Any) -> str:
    n = _safe_int(val, 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _fmt_ms(ms: Any) -> str:
    val = _safe_int(ms, 0)
    if val >= 1000:
        return f"{val / 1000:.1f}s"
    return f"{val}ms"


def _kb(rows: List[List[dict]]) -> dict:
    return {"inline_keyboard": rows}


def _clean_username(bot_username: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "", (bot_username or "").strip().lstrip("@"))


def start_card(bot_name: str, bot_username: str) -> Tuple[str, dict]:
    title = esc((bot_name or "ProbeAI").strip())
    uname = _clean_username(bot_username)
    group_hint = (
        f"DM directly, or mention @{esc(uname)} in groups."
        if uname
        else "Send any message directly to start."
    )
    rich = (
        f"<h3>{pe('SPARKLES')} {title}</h3>"
        f"<p>Live web research, news verification, GitHub inspection, API testing, and latency diagnostics.</p>"
        f"<p><mark>{pe('SEARCH')} Research</mark> <mark>{pe('DATABASE')} GitHub</mark> <mark>{pe('BOLT')} API &amp; Speed</mark></p>"
        f"<details><summary>{pe('PLAY')} Quick Actions</summary>"
        f"<ul>"
        f"<li><code>/ask &lt;question&gt;</code> — Answer with live tool calling</li>"
        f"<li><code>/repo owner/repo</code> — Stars, forks, license &amp; latest release</li>"
        f"<li><code>/trending [lang]</code> — Top new repositories by stars</li>"
        f"<li><code>/api GET &lt;url&gt;</code> — Safe HTTP request inspector</li>"
        f"<li><code>/speed &lt;url&gt;</code> — DNS, 3-probe RTT &amp; throughput</li>"
        f"</ul></details>"
        f"<p>{pe('INFO')} <i>{group_hint}</i></p>"
    )
    rows: List[List[dict]] = [
        [
            button(small_caps("help"), callback_data="nav:help", icon="HELP_SUPPORT", style="primary"),
            button(small_caps("trending"), callback_data="nav:trending:weekly", icon="TRENDING_UP", style="success"),
        ]
    ]
    if uname:
        rows.append([
            button(
                small_caps("add to group"),
                url=f"https://t.me/{uname}?startgroup=true",
                icon="PLUS",
                style="primary",
            ),
        ])
    return rich, _kb(rows)


def help_card(bot_username: str) -> Tuple[str, dict]:
    uname = _clean_username(bot_username)
    group_hint = (
        f"Mention @{esc(uname)} in groups or chat directly in DM."
        if uname
        else "Chat directly in DM or reply to the bot."
    )
    rich = (
        f"<h3>{pe('HELP_SUPPORT')} Command Reference</h3>"
        f"<details><summary>{pe('SEARCH')} Research &amp; AI</summary>"
        f"<ul>"
        f"<li><code>/ask &lt;prompt&gt;</code> — Web, news, GitHub &amp; API reasoning</li>"
        f"<li><code>/aimem</code> — Active conversation context &amp; routing status</li>"
        f"<li><code>/aiclear</code> — Clear your conversation memory</li>"
        f"<li><code>/mem</code> — Persistent saved memory with search (DM)</li>"
        f"<li><code>/skill</code> · <code>/skills</code> · <code>/run</code> — Reusable AI recipes</li>"
        f"</ul></details>"
        f"<details><summary>{pe('DATABASE')} GitHub Tools</summary>"
        f"<ul>"
        f"<li><code>/repo &lt;owner/repo&gt;</code> — Stars, forks, issues, license &amp; release</li>"
        f"<li><code>/trending [lang] [daily|weekly|monthly]</code> — Trending new repos</li>"
        f"</ul></details>"
        f"<details><summary>{pe('BOLT')} API &amp; Diagnostics</summary>"
        f"<ul>"
        f"<li><code>/api GET|HEAD &lt;url&gt;</code> — Safe HTTP request inspector</li>"
        f"<li><code>/api POST|PUT|PATCH|DELETE &lt;url&gt; [json]</code> — Staff write test</li>"
        f"<li><code>/speed &lt;url&gt;</code> — DNS + 3-probe latency &amp; throughput</li>"
        f"<li><code>/watch</code> · <code>/watches</code> · <code>/unwatch</code> — Background alerts (owner DM)</li>"
        f"<li><code>/id</code> · <code>/chatid</code> — Show user and chat identifiers</li>"
        f"</ul></details>"
        f"<p>{pe('SHIELD')} <i>{group_hint}</i></p>"
    )
    kb = _kb([
        [
            button(small_caps("back"), callback_data="nav:home", icon="BACK_ARROW", style="primary"),
            button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger"),
        ]
    ])
    return rich, kb


def progress_card(query_preview: str, steps: List[Dict[str, Any]], elapsed_s: float) -> str:
    safe_steps = [st for st in (steps or []) if isinstance(st, dict)]
    hidden = max(0, len(safe_steps) - 6)
    lines: List[str] = []
    if hidden:
        lines.append(f"<i>+{hidden} earlier step{'s' if hidden != 1 else ''}</i>")
    for st in safe_steps[-6:]:
        state = str(st.get("state") or "running")
        label = esc(str(st.get("label") or "Working")[:48])
        raw_det = str(st.get("detail") or "").strip()
        detail = esc(raw_det[:52])
        ms = st.get("ms")
        tool_icon_key = str(st.get("icon") or "").upper()
        tool_icon = f"{pe(tool_icon_key)} " if tool_icon_key in VERIFIED_EMOJIS else ""
        if state == "done":
            icon = pe("CHECK")
            suffix = f" <i>({_fmt_ms(ms)})</i>" if ms is not None else ""
        elif state == "error":
            icon = pe("WARNING")
            suffix = f" <i>({_fmt_ms(ms)})</i>" if ms is not None else ""
        else:
            icon = pe("REFRESH")
            suffix = ""
        det = f" · <code>{detail}</code>" if detail else ""
        lines.append(f"{icon} {tool_icon}{label}{det}{suffix}")
    body = "\n".join(lines) if lines else f"{pe('REFRESH')} Analyzing request..."
    q = esc((query_preview or "").strip()[:90])
    elapsed = max(0.0, _safe_float(elapsed_s, 0.0))
    header = f"{pe('SPARKLES')} <b>Thinking...</b>"
    if q:
        header += f"\n<i>{q}</i>"
    done_count = sum(1 for st in safe_steps if st.get("state") == "done")
    step_tail = f" · {done_count} done" if done_count else ""
    return f"{header}\n\n{body}\n\n{pe('TIMER')} <i>{elapsed:.1f}s{step_tail}</i>"


def _auto_collapse_long_html(body_html: str, raw_len: int) -> str:
    if raw_len < 600 or "<details>" in body_html:
        return body_html
    chunks = _AUTO_SEC_RE.split(body_html)
    if len(chunks) < 5:
        return body_html
    out: List[str] = []
    intro = chunks[0].strip()
    if intro:
        out.append(intro)
    sec_count = 0
    for idx in range(1, len(chunks), 2):
        hdr = chunks[idx]
        content = chunks[idx + 1].strip() if idx + 1 < len(chunks) else ""
        title_inner = re.sub(r"^<h4>|</h4>$|^<p>|</p>$", "", hdr, flags=re.I).strip()
        summary_inner = _unwrap_outer_bold(title_inner)
        plain_len = len(re.sub(r"<[^>]+>", "", content))
        if sec_count == 0 and plain_len < 200 and not intro:
            out.append(hdr)
            if content:
                out.append(content)
        elif content and summary_inner and (plain_len >= 100 or sec_count >= 1):
            out.append(f"<details><summary>{_decorate_heading(summary_inner)}</summary>{content}</details>")
        else:
            out.append(hdr)
            if content:
                out.append(content)
        sec_count += 1
    return "\n".join(out)


def _fit_body_html(raw_ans: str, footer_len: int, max_total: int = 3950) -> str:
    budget = max(200, max_total - footer_len)
    body_html = _auto_collapse_long_html(md_to_safe_html(raw_ans), len(raw_ans))
    if len(body_html) <= budget:
        return body_html
    for cap in (1400, 950, 600, 350):
        shorter = _clip_smart(raw_ans, cap)
        cand = md_to_safe_html(shorter)
        if len(cand) <= budget:
            return cand
    safe_cap = max(80, budget - 16)
    clipped = _clip_escaped_pre(raw_ans[:1000], safe_cap)
    if clipped and len(clipped) < len(esc(raw_ans)):
        clipped = _clip_escaped_pre(raw_ans[:1000], max(40, safe_cap - 3)) + "..."
    return f"<p>{clipped}</p>"


def _ensure_answer_emoji(body_html: str, budget: int) -> str:
    if not body_html or not custom_emojis_active() or "<tg-emoji" in body_html:
        return body_html
    plain = re.sub(r"<[^>]+>", " ", body_html)
    icon_key = "SPARKLES"
    for pat, key in _HEADING_ICON_RULES:
        if pat.search(plain):
            icon_key = key
            break
    badge = pe(icon_key)
    if len(body_html) + len(badge) + 1 > budget:
        return body_html
    if body_html.endswith("</p>"):
        return body_html[:-4] + f" {badge}</p>"
    if body_html.startswith("<h4>"):
        return body_html[:4] + f"{badge} " + body_html[4:]
    return f"{badge} {body_html}"


def answer_card(
    answer_text: str,
    sources: List[Dict[str, str]],
    elapsed_s: float,
    tool_count: int,
    details_blocks: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[str, Optional[dict]]:
    max_total = 3950
    raw_limit = 2200
    raw_ans = _clip_smart((answer_text or "").strip(), raw_limit)
    elapsed = max(0.0, _safe_float(elapsed_s, 0.0))
    tools_n = max(0, _safe_int(tool_count, 0))
    tool_lbl = f" · {tools_n} tool" + ("s" if tools_n != 1 else "") if tools_n else ""
    footer = f"<p>{pe('TIMER')} <i>{elapsed:.1f}s{tool_lbl}</i></p>"

    if not raw_ans:
        body_html = f"<p>{pe('INFO')} No response generated.</p>"
    else:
        body_html = _fit_body_html(raw_ans, len(footer), max_total=max_total)
        body_html = _ensure_answer_emoji(body_html, max_total - len(footer))

    src_items: List[str] = []
    seen: set[str] = set()
    for src in (sources or []):
        if not isinstance(src, dict):
            continue
        url = safe_http_url(str(src.get("url") or ""))
        if not url or url in seen:
            continue
        seen.add(url)
        title = esc(str(src.get("title") or url).strip()[:70])
        tag = esc(str(src.get("source") or "").strip()[:32])
        tail = f" · <i>{tag}</i>" if tag else ""
        src_items.append(f'<li><a href="{esc(url)}">{title}</a>{tail}</li>')
        if len(src_items) >= 6:
            break

    src_block = ""
    while src_items:
        cand = (
            f"<details><summary>{pe('LINK')} Sources ({len(src_items)})</summary>"
            f"<ul>{''.join(src_items)}</ul></details>"
        )
        if len(body_html) + len(cand) + len(footer) + 2 <= max_total:
            src_block = cand
            break
        src_items.pop()

    detail_htmls: List[str] = []
    used = len(body_html) + len(src_block) + len(footer) + (2 if src_block else 1)
    budget = max_total - used - 20
    for item in (details_blocks or [])[:2]:
        if budget < 140 or not isinstance(item, (tuple, list)) or len(item) < 2:
            break
        heading, raw_content = item[0], item[1]
        content_str = str(raw_content or "").strip()
        if not content_str:
            continue
        head_html = esc(str(heading or "Details").strip()[:60])
        shell = f"<details><summary>{pe('LIST')} {head_html}</summary><pre></pre></details>"
        avail = min(650, budget - len(shell) - 4)
        if avail < 40:
            break
        clipped = _clip_escaped_pre(content_str, avail)
        if not clipped:
            continue
        blk = f"<details><summary>{pe('LIST')} {head_html}</summary><pre>{clipped}</pre></details>"
        if len(blk) + 1 <= budget:
            detail_htmls.append(blk)
            budget -= len(blk) + 1

    parts = [body_html]
    if src_block:
        parts.append(src_block)
    parts.extend(detail_htmls)
    parts.append(footer)
    final = "\n".join(parts)
    if len(final) > max_total:
        final = f"{body_html}\n{footer}"
    return final, None


def repo_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not isinstance(data, dict) or not data.get("ok"):
        err = (data or {}).get("error", "Lookup failed.") if isinstance(data, dict) else "Lookup failed."
        return f"<p>{pe('WARNING')} {esc(err)}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    r = data.get("repo") or {}
    name = esc(str(r.get("name") or "Repository"))
    desc = esc(str(r.get("description") or "No description provided.").strip()[:280])
    stars = _fmt_num(r.get("stars", 0))
    forks = _fmt_num(r.get("forks", 0))
    issues = _fmt_num(r.get("open_issues", 0))
    lang = str(r.get("language") or "Unknown").strip()
    lic = str(r.get("license") or "None").strip()
    updated = str(r.get("updated_at") or "Unknown").strip()
    rel = r.get("latest_release") or {}
    rel_line = (
        f"<li>{pe('PIN')} Release: <code>{esc(rel.get('tag', ''))}</code> ({esc(rel.get('published_at', ''))})</li>"
        if isinstance(rel, dict) and rel.get("tag")
        else ""
    )
    topics = ", ".join(esc(str(t)) for t in (r.get("topics") or [])[:6] if t)
    topics_block = f"<details><summary>{pe('GRID')} Topics</summary><p>{topics}</p></details>" if topics else ""
    status = "Archived" if r.get("archived") else "Active"
    status_icon = "WARNING" if r.get("archived") else "CHECK"
    lang_pill = f" <mark>{pe('TERMINAL')} {esc(lang[:20])}</mark>" if lang and lang.lower() != "unknown" else ""
    rich = (
        f"<h3>{pe('DATABASE')} {name}</h3>"
        f"<p><mark>{pe(status_icon)} {status}</mark> <mark>{pe('STAR')} {stars}</mark>{lang_pill}</p>"
        f"<p>{desc}</p>"
        f"<ul>"
        f"<li>{pe('STAR')} Stars: <b>{stars}</b> · Forks: <b>{forks}</b> · Issues: <b>{issues}</b></li>"
        f"<li>{pe('TERMINAL')} Language: <code>{esc(lang)}</code> · License: <code>{esc(lic)}</code></li>"
        f"<li>{pe('CLOCK')} Updated: <code>{esc(updated)}</code></li>"
        f"{rel_line}"
        f"</ul>"
        f"{topics_block}"
    )
    rows: List[List[dict]] = []
    url = safe_http_url(str(r.get("url") or ""))
    if url:
        rows.append([button(small_caps("open on github"), url=url, icon="LINK", style="primary")])
    rows.append([button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")])
    return rich, _kb(rows)


def trending_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not isinstance(data, dict) or not data.get("ok"):
        err = (data or {}).get("error", "Failed to fetch trending repositories.") if isinstance(data, dict) else "Failed to fetch trending repositories."
        return f"<p>{pe('WARNING')} {esc(err)}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    raw_period = str(data.get("period") or "weekly").strip().lower()
    if raw_period not in {"daily", "weekly", "monthly"}:
        raw_period = "weekly"
    period_lbl = esc(raw_period.title())
    lang_lbl = esc(str(data.get("language") or "all").strip() or "all")
    repos = data.get("repos") or []
    items: List[str] = []
    for i, r in enumerate(repos, 1):
        if not isinstance(r, dict):
            continue
        url = safe_http_url(str(r.get("url") or ""))
        repo_name = esc(str(r.get("name") or "Repository"))
        name_html = f'<a href="{esc(url)}"><b>{repo_name}</b></a>' if url else f"<b>{repo_name}</b>"
        desc = esc(str(r.get("description") or "").strip()[:90])
        desc_tail = f"<br><i>{desc}</i>" if desc else ""
        lang = esc(str(r.get("language") or "N/A"))
        items.append(f"<li>{i}. {name_html} — {pe('STAR')} {_fmt_num(r.get('stars', 0))} · <code>{lang}</code>{desc_tail}</li>")
    body = f"<ul>{''.join(items)}</ul>" if items else "<p>No trending repositories found for this filter.</p>"
    rich = (
        f"<h3>{pe('TRENDING_UP')} Trending Repositories</h3>"
        f"<p><mark>{pe('CALENDAR')} {period_lbl}</mark> <mark>{pe('TERMINAL')} {lang_lbl}</mark></p>"
        f"{body}"
    )
    kb = _kb([
        [
            button(small_caps("daily"), callback_data="nav:trending:daily", icon="FIRE", style="primary" if raw_period == "daily" else None),
            button(small_caps("weekly"), callback_data="nav:trending:weekly", icon="CALENDAR", style="primary" if raw_period == "weekly" else None),
            button(small_caps("monthly"), callback_data="nav:trending:monthly", icon="STATS", style="primary" if raw_period == "monthly" else None),
        ],
        [
            button(small_caps("home"), callback_data="nav:home", icon="HOME"),
            button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger"),
        ],
    ])
    return rich, kb


def speed_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not isinstance(data, dict) or not data.get("ok"):
        err = (data or {}).get("error", "Speed test failed.") if isinstance(data, dict) else "Speed test failed."
        return f"<p>{pe('WARNING')} {esc(err)}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    statuses = ", ".join(str(s) for s in (data.get("statuses") or [])) or "N/A"
    avg_ms = esc(data.get("avg_ms", 0))
    dns_ms = esc(data.get("dns_ms", 0))
    min_ms = esc(data.get("min_ms", 0))
    max_ms = esc(data.get("max_ms", 0))
    tp = esc(data.get("throughput_kbps", 0))
    avg_b = esc(data.get("avg_bytes", 0))
    probes = esc(data.get("probes", 0))
    ip_count = _safe_int(data.get("ip_count", 1), 1)
    http_ver = esc(data.get("http_version") or "N/A")
    rich = (
        f"<h3>{pe('BOLT')} Endpoint Speed Report</h3>"
        f"<p><mark>{pe('TIMER')} {avg_ms} ms avg</mark> <mark>{pe('PING')} {tp} KB/s</mark></p>"
        f"<p><code>{esc(str(data.get('url') or '')[:140])}</code></p>"
        f"<ul>"
        f"<li>{pe('GLOBE')} DNS Lookup: <b>{dns_ms} ms</b> ({ip_count} IP{'s' if ip_count != 1 else ''})</li>"
        f"<li>{pe('TIMER')} RTT Min / Avg / Max: <b>{min_ms}</b> / <b>{avg_ms}</b> / <b>{max_ms} ms</b></li>"
        f"<li>{pe('PING')} Throughput: <b>{tp} KB/s</b> ({avg_b} B avg)</li>"
        f"<li>{pe('CHECK')} Probes: <b>{probes}</b> · HTTP <code>{http_ver}</code> · Status: <code>{esc(statuses)}</code></li>"
        f"</ul>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]])


def api_result_card(data: Dict[str, Any], owner_uid: int = 0) -> Tuple[str, dict]:
    close_cb = f"nav:close:{owner_uid}" if owner_uid else "nav:close"
    if not isinstance(data, dict) or "status" not in data:
        err = (data or {}).get("error", "Request failed.") if isinstance(data, dict) else "Request failed."
        return f"<p>{pe('WARNING')} {esc(err)}</p>", _kb([
            [button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]
        ])
    try:
        status = int(data["status"])
    except (ValueError, TypeError):
        return f"<p>{pe('WARNING')} Invalid response status.</p>", _kb([
            [button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]
        ])
    badge = pe("CHECK") if 200 <= status < 400 else pe("WARNING")
    label = "Healthy" if 200 <= status < 400 else "Error"
    method = esc(str(data.get("method") or "GET").upper()[:12])
    url_str = esc(str(data.get("url") or "")[:140])
    ms = _safe_int(data.get("ms", 0), 0)
    nbytes = _safe_int(data.get("bytes", 0), 0)
    http_ver = esc(str(data.get("http_version") or "N/A"))
    hdr_items = (data.get("headers") or {}).items() if isinstance(data.get("headers"), dict) else []
    hdr_lines = "\n".join(f"{k}: {v}" for k, v in hdr_items)
    hdr_esc = _clip_escaped_pre(hdr_lines, 650)
    body_text = str(data.get("body") or "(empty body)")
    body_esc = _clip_escaped_pre(body_text, 950)
    hdr_block = f"<details><summary>{pe('LIST')} Response Headers</summary><pre>{hdr_esc}</pre></details>" if hdr_esc else ""
    rich = (
        f"<h3>{badge} {method} Request</h3>"
        f"<p><mark>{badge} HTTP {status} · {label}</mark></p>"
        f"<p><code>{url_str}</code></p>"
        f"<p>{pe('TIMER')} <b>{ms} ms</b> · {nbytes} B · <code>{http_ver}</code></p>"
        f"{hdr_block}"
        f"<details><summary>{pe('TERMINAL')} Body Preview</summary><pre>{body_esc}</pre></details>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]])


def stats_card(st: Dict[str, Any], plugins: List[str], failed: int, owner_uid: int = 0) -> Tuple[str, dict]:
    close_cb = f"nav:close:{owner_uid}" if owner_uid else "nav:close"
    stats = st if isinstance(st, dict) else {}
    plugin_list = plugins if isinstance(plugins, list) else []
    failed_n = max(0, _safe_int(failed, 0))
    fail_pill = f" <mark>{pe('WARNING')} {failed_n} failed</mark>" if failed_n else ""
    rich = (
        f"<h3>{pe('STATS')} Runtime Summary</h3>"
        f"<p><mark>{pe('CHECK')} Online</mark>{fail_pill}</p>"
        f"<ul>"
        f"<li>{pe('USERS_GROUP')} Tracked Chats: <b>{_safe_int(stats.get('chats', 0))}</b></li>"
        f"<li>{pe('BOLT')} Tool Calls: <b>{_safe_int(stats.get('tool_calls', 0))}</b></li>"
        f"<li>{pe('DATABASE')} Memories: <b>{_safe_int(stats.get('memories', 0))}</b> (FTS5: <b>{'on' if stats.get('fts5') else 'off'}</b>)</li>"
        f"<li>{pe('GRID')} Skills: <b>{_safe_int(stats.get('skills', 0))}</b> · Monitors: <b>{_safe_int(stats.get('monitors', 0))}</b></li>"
        f"<li>{pe('GRID')} Plugins: <b>{len(plugin_list)}</b> active · <b>{failed_n}</b> failed</li>"
        f"</ul>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]])
