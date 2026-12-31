from __future__ import annotations

import html
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .emoji import VERIFIED_EMOJIS, button, custom_emojis_active, esc, pe, small_caps

_MD_LINK_RE = re.compile(r"\[([^\]\n]{1,120})\]\((https?://[^\s\)\"<>]{1,400})\)")
_MD_BOLD_RE = re.compile(r"\*\*([^\n*]{1,300})\*\*")
_MD_MARK_RE = re.compile(r"==([^\n=]{1,220})==")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*([^\n*]{1,200})\*(?!\*)")
_MD_CODE_RE = re.compile(r"`([^`\n]{1,240})`")
_MD_FENCE_RE = re.compile(r"```(?:[A-Za-z0-9_+-]*)\n?(.*?)```", re.S)
_DETAILS_OPEN_RE = re.compile(r"^:::details\s+(.+)$", re.I)
_DETAILS_CLOSE_RE = re.compile(r"^:::$")
_KEYCAP_RE = re.compile(r"([0-9])\ufe0f?\u20e3|🔟")
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_QUOTE_RE = re.compile(r"^>\s?(.*)$")
_BULLET_RE = re.compile(r"^[-*•]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\d+[.)]\s+(.*)$")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)*\s*\|?$")
_EMOJI_TAG_RE = re.compile(r"\[\[([A-Z0-9_]{2,24})\]\]")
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
    "🚫": "BAN_BLOCK",
    "⚠️": "WARNING",
    "⚠": "WARNING",
    "🔍": "SEARCH",
    "🔎": "SEARCH",
    "⚡": "BOLT",
    "⭐": "STAR",
    "🌟": "STAR",
    "📊": "STATS",
    "📈": "TRENDING_UP",
    "📦": "DATABASE",
    "🔗": "LINK",
    "⏱️": "TIMER",
    "⏱": "TIMER",
    "🕒": "CLOCK",
    "🕐": "CLOCK",
    "🛡️": "SHIELD",
    "🛡": "SHIELD",
    "🔒": "LOCK",
    "🔓": "UNLOCK",
    "🌐": "GLOBE",
    "📝": "INFO",
    "ℹ️": "INFO",
    "ℹ": "INFO",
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
    "🔄": "REFRESH",
    "📌": "PIN",
    "📄": "LIST",
    "📚": "RULES",
    "📜": "RULES",
    "📶": "PING",
    "❓": "HELP_SUPPORT",
    "📰": "INFO",
    "👋": "SPARKLES",
    "😊": "SPARKLES",
    "😄": "SPARKLES",
    "👍": "CHECK",
    "🎉": "FIRE",
    "🧠": "BRAIN",
    "👉": "FORWARD_ARROW",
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
    "🧩": "GRID",
    "⏳": "TIMER",
    "💥": "BOLT",
    "📋": "LIST",
    "📖": "RULES",
    "🗂️": "FOLDER",
    "📁": "FOLDER",
    "✉️": "SEND_PAPERPLANE",
    "📧": "SEND_PAPERPLANE",
    "🔔": "BELL_NOTIFY",
    "📣": "MEGAPHONE",
    "🧑‍💻": "TERMINAL",
    "👨‍💻": "TERMINAL",
}
_UNICODE_PE_RE = re.compile(
    "|".join(re.escape(k) for k in sorted(_UNICODE_TO_PE.keys(), key=len, reverse=True))
)


def _apply_premium_emojis(escaped_html: str) -> str:
    out = _KEYCAP_RE.sub(lambda m: f"{m.group(1)}." if m.group(1) else "10.", escaped_html)
    if custom_emojis_active():
        out = _UNICODE_PE_RE.sub(lambda m: pe(_UNICODE_TO_PE[m.group(0)]), out)

    def _tag_sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key in VERIFIED_EMOJIS:
            return pe(key)
        return ""

    return _EMOJI_TAG_RE.sub(_tag_sub, out)


def safe_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw or len(raw) > 512:
        return ""
    if any(ch.isspace() for ch in raw):
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return ""
    return raw


def _render_inline(raw: str, stash_fn: Any) -> str:
    s = _MD_CODE_RE.sub(lambda m: stash_fn(f"<code>{html.escape(m.group(1), quote=False)}</code>"), raw)
    s = _MD_LINK_RE.sub(
        lambda m: stash_fn(f'<a href="{esc(safe_http_url(m.group(2)))}">{html.escape(m.group(1), quote=False)}</a>')
        if safe_http_url(m.group(2))
        else html.escape(m.group(1), quote=False),
        s,
    )
    s = html.escape(s, quote=False)
    s = _MD_MARK_RE.sub(r"<mark>\1</mark>", s)
    s = _MD_BOLD_RE.sub(r"<b>\1</b>", s)
    s = _MD_ITALIC_RE.sub(r"<i>\1</i>", s)
    return _apply_premium_emojis(s)


def _split_table_row(line: str) -> List[str]:
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def md_to_safe_html(text: str) -> str:
    if not text:
        return ""
    placeholders: List[Tuple[str, str]] = []
    nonce = secrets.token_hex(6)

    def _stash(fragment: str) -> str:
        token = f"__PH_{nonce}_{len(placeholders)}__"
        placeholders.append((token, fragment))
        return token

    work = text.replace("\x00", "").replace("\r\n", "\n").strip()
    work = _MD_FENCE_RE.sub(
        lambda m: "\n" + _stash(f"<pre>{html.escape(m.group(1).strip(chr(10)), quote=False)}</pre>") + "\n",
        work,
    )

    lines = work.split("\n")
    blocks: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln:
            i += 1
            continue
        dm = _DETAILS_OPEN_RE.match(ln)
        if dm:
            summary_html = _render_inline(dm.group(1).strip()[:80], _stash)
            inner_lines: List[str] = []
            i += 1
            while i < len(lines) and not _DETAILS_CLOSE_RE.match(lines[i].strip()):
                inner_lines.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            inner_md = "\n".join(inner_lines).strip()
            inner_html = md_to_safe_html(inner_md) if inner_md else ""
            if inner_html:
                for token, frag in reversed(placeholders):
                    inner_html = inner_html.replace(token, frag)
                blocks.append(_stash(f"<details><summary>{summary_html}</summary>{inner_html}</details>"))
            continue
        if re.fullmatch(rf"__PH_{nonce}_\d+__", ln):
            blocks.append(ln)
            i += 1
            continue
        hm = _HEADING_RE.match(ln)
        if hm:
            blocks.append(f"<h4>{_render_inline(hm.group(2).strip(), _stash)}</h4>")
            i += 1
            continue
        if "|" in ln and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip()):
            headers = _split_table_row(ln)
            i += 2
            row_items: List[str] = []
            while i < len(lines) and "|" in lines[i].strip() and lines[i].strip():
                cols = _split_table_row(lines[i])
                if cols:
                    first = _render_inline(cols[0], _stash)
                    rest_parts: List[str] = []
                    for idx, val in enumerate(cols[1:], 1):
                        if not val:
                            continue
                        col_lbl = headers[idx] if idx < len(headers) else ""
                        v_html = _render_inline(val, _stash)
                        if col_lbl and len(headers) > 2:
                            rest_parts.append(f"<i>{esc(col_lbl)}:</i> {v_html}")
                        else:
                            rest_parts.append(v_html)
                    tail = " · ".join(rest_parts)
                    row_items.append(f"<li><b>{first}</b>" + (f" — {tail}" if tail else "") + "</li>")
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
                q_lines.append(_render_inline(qm.group(1), _stash))
                i += 1
            blocks.append(f"<blockquote>{'<br>'.join(q_lines)}</blockquote>")
            continue
        if _BULLET_RE.match(ln):
            items: List[str] = []
            while i < len(lines):
                bm = _BULLET_RE.match(lines[i].strip())
                if not bm:
                    break
                items.append(f"<li>{_render_inline(bm.group(1), _stash)}</li>")
                i += 1
            blocks.append(f"<ul>{''.join(items)}</ul>")
            continue
        if _ORDERED_RE.match(ln):
            items = []
            while i < len(lines):
                om = _ORDERED_RE.match(lines[i].strip())
                if not om:
                    break
                items.append(f"<li>{_render_inline(om.group(1), _stash)}</li>")
                i += 1
            blocks.append(f"<ol>{''.join(items)}</ol>")
            continue
        para_lines: List[str] = []
        while i < len(lines):
            cur = lines[i].strip()
            if (
                not cur
                or re.fullmatch(rf"__PH_{nonce}_\d+__", cur)
                or _HEADING_RE.match(cur)
                or _QUOTE_RE.match(cur)
                or _BULLET_RE.match(cur)
                or _ORDERED_RE.match(cur)
                or ("|" in cur and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1].strip()))
            ):
                break
            para_lines.append(_render_inline(cur, _stash))
            i += 1
        if para_lines:
            blocks.append(f"<p>{'<br>'.join(para_lines)}</p>")

    out = "\n".join(blocks)
    for token, frag in reversed(placeholders):
        out = out.replace(token, frag)
    return out


def _fmt_num(val: int) -> str:
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}k"
    return str(val)


def _kb(rows: List[List[dict]]) -> dict:
    return {"inline_keyboard": rows}


def start_card(bot_name: str, bot_username: str) -> Tuple[str, dict]:
    title = esc(bot_name or "ProbeAI")
    rich = (
        f"<h3>{pe('SPARKLES')} {title}</h3>"
        f"<blockquote>Research &amp; developer assistant for live web lookup, news verification, "
        f"repository inspection, endpoint testing, and latency diagnostics.</blockquote>"
        f"<details><summary>{pe('PLAY')} Quick Actions</summary>"
        f"<ul>"
        f"<li><code>/ask &lt;question&gt;</code> — Ask directly with live tool calling</li>"
        f"<li><code>/repo owner/repo</code> — Inspect stars, forks, license &amp; latest release</li>"
        f"<li><code>/trending [lang]</code> — Top new repositories by stars</li>"
        f"<li><code>/api GET &lt;url&gt;</code> — Test HTTP endpoints safely</li>"
        f"<li><code>/speed &lt;url&gt;</code> — DNS, multi-probe RTT &amp; throughput</li>"
        f"</ul></details>"
        f"<p>{pe('INFO')} <i>In private chat, send any message directly. In groups, mention @{esc(bot_username)} or reply to the bot.</i></p>"
    )
    kb = _kb([
        [
            button(small_caps("help"), callback_data="nav:help", icon="HELP_SUPPORT", style="primary"),
            button(small_caps("trending"), callback_data="nav:trending:weekly", icon="TRENDING_UP", style="success"),
        ],
        [
            button(
                small_caps("add to group"),
                url=f"https://t.me/{bot_username}?startgroup=true",
                icon="PLUS",
                style="primary",
            ),
        ],
    ])
    return rich, kb


def help_card(bot_username: str) -> Tuple[str, dict]:
    rich = (
        f"<h3>{pe('HELP_SUPPORT')} Command Reference</h3>"
        f"<details><summary>{pe('SEARCH')} Research &amp; AI</summary>"
        f"<ul>"
        f"<li><code>/ask &lt;prompt&gt;</code> — Multi-step web, news, GitHub &amp; API reasoning</li>"
        f"<li><code>/aimem</code> — View active conversation context stats</li>"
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
        f"<li><code>/api POST|PUT|PATCH|DELETE &lt;url&gt; [json]</code> — Owner/admin write test</li>"
        f"<li><code>/speed &lt;url&gt;</code> — DNS + 3-probe latency &amp; throughput</li>"
        f"<li><code>/watch</code> · <code>/watches</code> · <code>/unwatch</code> — Background alerts (owner DM)</li>"
        f"<li><code>/id</code> · <code>/chatid</code> — Show user and chat identifiers</li>"
        f"</ul></details>"
        f"<p>{pe('SHIELD')} <i>Mention @{esc(bot_username)} in groups or chat directly in DM.</i></p>"
    )
    kb = _kb([
        [
            button(small_caps("back"), callback_data="nav:home", icon="BACK_ARROW", style="primary"),
            button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger"),
        ]
    ])
    return rich, kb


def progress_card(query_preview: str, steps: List[Dict[str, Any]], elapsed_s: float) -> str:
    lines: List[str] = []
    for st in steps[-6:]:
        state = st.get("state", "running")
        label = esc(st.get("label", "Working"))
        detail = esc(str(st.get("detail", ""))[:60])
        ms = st.get("ms")
        tool_icon_key = str(st.get("icon") or "")
        tool_icon = f"{pe(tool_icon_key)} " if tool_icon_key else ""
        if state == "done":
            icon = pe("CHECK")
            suffix = f" <i>({ms} ms)</i>" if ms is not None else ""
        elif state == "error":
            icon = pe("WARNING")
            suffix = f" <i>({ms} ms)</i>" if ms is not None else ""
        else:
            icon = pe("REFRESH")
            suffix = ""
        det = f" · <code>{detail}</code>" if detail else ""
        lines.append(f"{icon} {tool_icon}{label}{det}{suffix}")
    body = "\n".join(lines) if lines else f"{pe('REFRESH')} Analyzing request..."
    q = esc(query_preview[:90])
    return (
        f"{pe('SPARKLES')} <b>Thinking...</b>\n"
        f"<i>{q}</i>\n\n"
        f"{body}\n\n"
        f"{pe('TIMER')} {elapsed_s:.1f}s"
    )


def _auto_collapse_long_html(body_html: str, raw_len: int) -> str:
    if raw_len < 650 or "<details>" in body_html:
        return body_html
    sec_re = re.compile(r"(<h4>.*?</h4>|<p>(?:<b>)?\d+\.\s+[^<\n]{3,64}(?:</b>)?</p>)", re.S)
    chunks = sec_re.split(body_html)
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
        title_inner = re.sub(r"^<h4>|</h4>$|^<p>|</p>$", "", hdr).strip()
        plain_len = len(re.sub(r"<[^>]+>", "", content))
        if sec_count == 0 and plain_len < 220 and not intro:
            out.append(hdr)
            if content:
                out.append(content)
        elif content and (plain_len >= 120 or sec_count >= 1):
            out.append(f"<details><summary>{title_inner}</summary>{content}</details>")
        else:
            out.append(hdr)
            if content:
                out.append(content)
        sec_count += 1
    return "\n".join(out)


def answer_card(
    answer_text: str,
    sources: List[Dict[str, str]],
    elapsed_s: float,
    tool_count: int,
    details_blocks: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[str, Optional[dict]]:
    raw_limit = 2200
    raw_ans = (answer_text or "").strip()
    if len(raw_ans) > raw_limit:
        raw_ans = raw_ans[: raw_limit - 3].rstrip() + "..."
        if raw_ans.count("```") % 2 == 1:
            raw_ans += "\n```"
    body_html = _auto_collapse_long_html(md_to_safe_html(raw_ans), len(raw_ans))
    tool_lbl = f" · {tool_count} tool" + ("s" if tool_count != 1 else "") if tool_count else ""
    footer = f"<p>{pe('TIMER')} {elapsed_s:.1f}s{tool_lbl}</p>"
    if len(body_html) + len(footer) > 3950:
        shorter = raw_ans[:1000].rstrip() + "..."
        if shorter.count("```") % 2 == 1:
            shorter += "\n```"
        body_html = md_to_safe_html(shorter)
    if len(body_html) + len(footer) > 3950:
        body_html = f"<p>{esc(raw_ans[:1000])}...</p>"

    src_items: List[str] = []
    seen: set[str] = set()
    for src in sources:
        url = safe_http_url(src.get("url", ""))
        if not url or url in seen:
            continue
        seen.add(url)
        title = esc((src.get("title") or url)[:70])
        tag = esc(src.get("source", "")[:32])
        tail = f" · <i>{tag}</i>" if tag else ""
        src_items.append(f'<li><a href="{esc(url)}">{title}</a>{tail}</li>')
        if len(src_items) >= 6:
            break
    src_block = (
        f"<details><summary>{pe('LINK')} Sources ({len(src_items)})</summary>"
        f"<ul>{''.join(src_items)}</ul></details>"
        if src_items
        else ""
    )

    detail_htmls: List[str] = []
    budget = 3850 - len(body_html) - len(src_block) - len(footer)
    for heading, raw_content in (details_blocks or [])[:2]:
        if budget < 180:
            break
        cap = min(600, max(80, (budget - 120) // 2))
        clipped = esc(str(raw_content or "")[:cap])
        blk = f"<details><summary>{pe('LIST')} {esc(str(heading)[:60])}</summary><pre>{clipped}</pre></details>"
        if len(blk) <= budget:
            detail_htmls.append(blk)
            budget -= len(blk)

    parts = [body_html]
    if src_block and (len(body_html) + len(src_block) + len(footer) <= 3950):
        parts.append(src_block)
    parts.extend(detail_htmls)
    parts.append(footer)
    return "\n".join(parts), None


def repo_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not data.get("ok"):
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Lookup failed.'))}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    r = data["repo"]
    desc = esc(r.get("description") or "No description provided.")
    rel = r.get("latest_release") or {}
    rel_line = (
        f"<li>{pe('PIN')} Release: <code>{esc(rel.get('tag', ''))}</code> ({esc(rel.get('published_at', ''))})</li>"
        if rel.get("tag")
        else ""
    )
    topics = ", ".join(esc(t) for t in (r.get("topics") or [])[:6])
    topics_block = f"<details><summary>{pe('GRID')} Topics</summary><p>{topics}</p></details>" if topics else ""
    status = "Archived" if r.get("archived") else "Active"
    status_icon = "WARNING" if r.get("archived") else "CHECK"
    rich = (
        f"<h3>{pe('DATABASE')} {esc(r['name'])}</h3>"
        f"<p><mark>{pe(status_icon)} {status}</mark> <mark>{pe('STAR')} {_fmt_num(r['stars'])}</mark></p>"
        f"<blockquote>{desc}</blockquote>"
        f"<ul>"
        f"<li>{pe('STAR')} Stars: <b>{_fmt_num(r['stars'])}</b> · Forks: <b>{_fmt_num(r['forks'])}</b> · Issues: <b>{_fmt_num(r['open_issues'])}</b></li>"
        f"<li>{pe('TERMINAL')} Language: <code>{esc(r['language'])}</code> · License: <code>{esc(r['license'])}</code></li>"
        f"<li>{pe('CLOCK')} Updated: <code>{esc(r['updated_at'])}</code></li>"
        f"{rel_line}"
        f"</ul>"
        f"{topics_block}"
    )
    rows: List[List[dict]] = []
    url = safe_http_url(r.get("url", ""))
    if url:
        rows.append([button(small_caps("open on github"), url=url, icon="LINK", style="primary")])
    rows.append([button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")])
    return rich, _kb(rows)


def trending_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not data.get("ok"):
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Failed to fetch trending repositories.'))}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    period = esc(data.get("period", "weekly"))
    lang = esc(data.get("language", "all"))
    repos = data.get("repos") or []
    items: List[str] = []
    for i, r in enumerate(repos, 1):
        url = safe_http_url(r.get("url", ""))
        name_html = f'<a href="{esc(url)}"><b>{esc(r["name"])}</b></a>' if url else f"<b>{esc(r['name'])}</b>"
        desc = esc((r.get("description") or "")[:90])
        desc_tail = f"\n<i>{desc}</i>" if desc else ""
        items.append(f"<li>{i}. {name_html} — {pe('STAR')} {_fmt_num(r['stars'])} · <code>{esc(r['language'])}</code>{desc_tail}</li>")
    body = f"<ul>{''.join(items)}</ul>" if items else "<p>No trending repositories found for this filter.</p>"
    rich = f"<h3>{pe('TRENDING_UP')} Trending ({period} · {lang})</h3>{body}"
    kb = _kb([
        [
            button(small_caps("daily"), callback_data="nav:trending:daily", icon="FIRE", style="primary" if period == "daily" else None),
            button(small_caps("weekly"), callback_data="nav:trending:weekly", icon="CALENDAR", style="primary" if period == "weekly" else None),
            button(small_caps("monthly"), callback_data="nav:trending:monthly", icon="STATS", style="primary" if period == "monthly" else None),
        ],
        [
            button(small_caps("home"), callback_data="nav:home", icon="HOME"),
            button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger"),
        ],
    ])
    return rich, kb


def speed_card(data: Dict[str, Any]) -> Tuple[str, dict]:
    if not data.get("ok"):
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Speed test failed.'))}</p>", _kb([
            [button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]
        ])
    statuses = ", ".join(str(s) for s in data.get("statuses", []))
    rich = (
        f"<h3>{pe('BOLT')} Endpoint Speed Report</h3>"
        f"<p><mark>{pe('TIMER')} {data['avg_ms']} ms avg</mark> <mark>{pe('PING')} {data['throughput_kbps']} KB/s</mark></p>"
        f"<p><code>{esc(data.get('url', ''))}</code></p>"
        f"<ul>"
        f"<li>{pe('GLOBE')} DNS Lookup: <b>{data['dns_ms']} ms</b> ({data.get('ip_count', 1)} IP)</li>"
        f"<li>{pe('TIMER')} RTT Min / Avg / Max: <b>{data['min_ms']}</b> / <b>{data['avg_ms']}</b> / <b>{data['max_ms']} ms</b></li>"
        f"<li>{pe('PING')} Throughput: <b>{data['throughput_kbps']} KB/s</b> ({data['avg_bytes']} B avg)</li>"
        f"<li>{pe('CHECK')} Probes: <b>{data['probes']}</b> · HTTP <code>{esc(data.get('http_version', ''))}</code> · Status: <code>{esc(statuses)}</code></li>"
        f"</ul>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data="nav:close", icon="CLOSE", style="danger")]])


def api_result_card(data: Dict[str, Any], owner_uid: int = 0) -> Tuple[str, dict]:
    close_cb = f"nav:close:{owner_uid}" if owner_uid else "nav:close"
    if "status" not in data:
        return f"<p>{pe('WARNING')} {esc(data.get('error', 'Request failed.'))}</p>", _kb([
            [button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]
        ])
    status = int(data["status"])
    badge = pe("CHECK") if 200 <= status < 400 else pe("WARNING")
    hdr_lines = "\n".join(f"{k}: {v}" for k, v in (data.get("headers") or {}).items())
    hdr_esc = esc(hdr_lines[:650])
    body_text = str(data.get("body") or "(empty body)")
    body_esc = esc(body_text[:950])
    label = "Healthy" if 200 <= status < 400 else "Error"
    rich = (
        f"<h3>{badge} {esc(data.get('method', 'GET'))} · {esc(str(data.get('url', ''))[:80])}</h3>"
        f"<p><mark>{badge} HTTP {status} · {label}</mark></p>"
        f"<p>{pe('TIMER')} <b>{data.get('ms', 0)} ms</b> · {data.get('bytes', 0)} B · <code>{esc(data.get('http_version', ''))}</code></p>"
        f"<details><summary>{pe('LIST')} Response Headers</summary><pre>{hdr_esc}</pre></details>"
        f"<details><summary>{pe('TERMINAL')} Body Preview</summary><pre>{body_esc}</pre></details>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]])


def stats_card(st: Dict[str, Any], plugins: List[str], failed: int, owner_uid: int = 0) -> Tuple[str, dict]:
    close_cb = f"nav:close:{owner_uid}" if owner_uid else "nav:close"
    rich = (
        f"<h3>{pe('STATS')} Runtime Summary</h3>"
        f"<p><mark>{pe('CHECK')} Online</mark></p>"
        f"<ul>"
        f"<li>{pe('USERS_GROUP')} Tracked Chats: <b>{st.get('chats', 0)}</b></li>"
        f"<li>{pe('BOLT')} Tool Calls: <b>{st.get('tool_calls', 0)}</b></li>"
        f"<li>{pe('DATABASE')} Memories: <b>{st.get('memories', 0)}</b> (FTS5: <b>{'on' if st.get('fts5') else 'off'}</b>)</li>"
        f"<li>{pe('GRID')} Skills: <b>{st.get('skills', 0)}</b> · Monitors: <b>{st.get('monitors', 0)}</b></li>"
        f"<li>{pe('GRID')} Plugins: <b>{len(plugins)}</b> active · <b>{failed}</b> failed</li>"
        f"</ul>"
    )
    return rich, _kb([[button(small_caps("close"), callback_data=close_cb, icon="CLOSE", style="danger")]])
