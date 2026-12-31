from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import html
import os
import re
from typing import Any, Dict, List
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from ..core.net_guard import redact_secrets, redact_url, safe_stream_request
from ..core.safety import is_blocked_query, is_blocked_url, is_clean_search_result

_DDG_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="probeai-ddg")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_TAG_SCRIPT_RE = re.compile(
    r"<(script|style|noscript|svg|head|iframe|template|canvas|object|embed)\b[^>]*>.*?</\1>",
    re.I | re.S,
)
_TAG_CHROME_RE = re.compile(r"<(nav|footer|aside|dialog)\b[^>]*>.*?</\1>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_BREAK_RE = re.compile(r"<(br|p|div|li|h[1-6]|tr|section|article|header|main|blockquote|pre)\b[^>]*>", re.I)
_WS_RE = re.compile(r"\s+")
_HORIZ_WS_RE = re.compile(r"[ \t\r\f\v]+")
_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]+")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_TITLE_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_PUNCT_ONLY_RE = re.compile(r"^[\W_]+$")
_MULTI_SLASH_RE = re.compile(r"/{2,}")

_TRACKING_PARAMS = frozenset({
    "fbclid",
    "gclid",
    "gbraid",
    "wbraid",
    "dclid",
    "msclkid",
    "yclid",
    "twclid",
    "ttclid",
    "epik",
    "scid",
    "zanpid",
    "srsltid",
    "igshid",
    "igsh",
    "si",
    "spm",
    "spm_id_from",
    "ref",
    "ref_src",
    "ref_url",
    "referrer",
    "mc_cid",
    "mc_eid",
    "ck_subscriber_id",
    "mkt_tok",
    "vero_id",
    "vero_conv",
    "nr_email_referer",
    "s_kwcid",
    "fb_action_ids",
    "fb_action_types",
    "fb_source",
    "fb_ref",
    "trk",
    "trkcampaign",
    "icid",
    "cmpid",
    "ncid",
    "ocid",
    "smid",
    "guccounter",
    "guce_referrer",
    "guce_referrer_sig",
    "ved",
    "usg",
    "ns_mchannel",
    "ns_source",
    "ns_campaign",
    "ns_linkname",
    "ns_fee",
})
_TRACKING_PREFIXES = (
    "utm_",
    "ga_",
    "hsa_",
    "mtm_",
    "pk_",
    "piwik_",
    "matomo_",
    "sc_",
    "itm_",
    "oly_",
    "_ga",
    "_gl",
    "_hs",
    "fb_",
)

_LOW_SIGNAL_EXACT_HOSTS = frozenset({
    "doubleclick.net",
    "googleadservices.com",
    "googlesyndication.com",
    "adservice.google.com",
    "taboola.com",
    "outbrain.com",
    "adnxs.com",
    "criteo.com",
    "popads.net",
    "propellerads.com",
    "exoclick.com",
    "adsterra.com",
    "linkvertise.com",
    "ouo.io",
    "adf.ly",
    "shorte.st",
    "shrinkme.io",
    "softonic.com",
    "download.cnet.com",
    "malavida.com",
})
_PINTEREST_HOST_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)*pinterest\.(?:com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})$",
    re.I,
)
_AD_PATH_RE = re.compile(r"^/(?:ck/a|aclick|pagead/|y\.js)(?:[/?]|$)", re.I)

_JUNK_SNIPPET_RE = re.compile(
    r"^(?:just a moment\.{0,3}|attention required!\s*\|\s*cloudflare|"
    r"checking your browser.*|access denied.*|403 forbidden.*|404 not found.*|"
    r"please enable javascript.*|enable javascript.*|javascript is (?:disabled|required).*|"
    r"please verify you are (?:a )?human.*|are you a robot.*|captcha.*)$",
    re.I,
)

_BOILERPLATE_BANNER_RE = re.compile(
    r"(?:we use cookies|this (?:web)?site uses cookies|by continuing to (?:browse|use this site)|"
    r"manage (?:your )?cookie(?:s| preferences| settings)|your privacy choices|"
    r"accept all cookies|reject all cookies|customize cookies|"
    r"please verify you are (?:a )?human|checking your browser before accessing|"
    r"enable javascript and cookies to continue)",
    re.I,
)

_BOILERPLATE_SHORT_RE = re.compile(
    r"^(?:accept(?: all)? cookies|reject(?: all)?(?: cookies)?|manage cookies|cookie (?:policy|settings)|"
    r"privacy policy|terms (?:of (?:service|use)|and conditions)|all rights reserved|"
    r"skip to (?:main )?(?:content|navigation)|toggle navigation|open menu|close menu|"
    r"back to top|scroll to top|search this site|table of contents|advertisement|sponsored(?: content)?|"
    r"loading\.{0,3}|please wait\.{0,3}|read more|learn more|continue reading|show more|show less|"
    r"sign (?:in|up)|log ?in|log ?out|register|subscribe(?: to (?:our|the) newsletter\b.*)?|"
    r"sign up for (?:our|the) newsletter\b.*|follow us(?: on\b.*)?|share (?:this (?:article|post|page)|on\b.*)|"
    r"copy link|enable javascript|javascript is required|©\s*\d{4}.*|copyright\s*©?\s*\d{4}.*)$",
    re.I,
)

_OPERATOR_RE = re.compile(r"\b(?:site|filetype|inurl|intitle|ext|related|cache):\S+", re.I)
_RELAX_PUNCT_RE = re.compile(r"[\"'`“”‘’?!,:;()\[\]{}|\\<>]+")
_BOOL_NOISE_RE = re.compile(r"\b(?:AND|OR|NOT)\b")
_NEG_TERM_RE = re.compile(r"(?:^|\s)-\S+")
_FILLER_WORDS = frozenset({
    "what", "is", "are", "was", "were", "how", "to", "can", "you", "please", "tell",
    "me", "about", "give", "find", "show", "the", "a", "an", "for", "of", "in", "on",
    "with", "from", "by", "this", "that", "these", "those", "does", "do", "did",
})


def _clean_query(query: str, max_len: int = 240) -> str:
    raw = _ZW_RE.sub("", query or "")
    raw = _WS_RE.sub(" ", raw).strip()
    return raw[:max_len]


def _relax_query(query: str) -> str:
    base = _clean_query(query, 240)
    if not base:
        return ""
    text = _OPERATOR_RE.sub(" ", base)
    text = _NEG_TERM_RE.sub(" ", text)
    text = _BOOL_NOISE_RE.sub(" ", text)
    text = _RELAX_PUNCT_RE.sub(" ", text)
    tokens = [tok.strip("._-") for tok in text.split()]
    tokens = [tok for tok in tokens if tok]
    if not tokens:
        return ""
    non_filler = [tok for tok in tokens if tok.lower() not in _FILLER_WORDS]
    chosen = non_filler if len(non_filler) >= 2 else tokens
    if len(chosen) > 7:
        chosen = chosen[:7]
    relaxed = _WS_RE.sub(" ", " ".join(chosen)).strip()[:180]
    if len(relaxed) < 3 or relaxed.lower() == base.lower():
        return ""
    return relaxed


def _is_tracking_param(key: str) -> bool:
    lk = key.strip().lower()
    if not lk:
        return True
    return lk in _TRACKING_PARAMS or lk.startswith(_TRACKING_PREFIXES)


def _canonical_url(raw_url: str, max_len: int = 300) -> tuple[str, str, str]:
    raw = _ZW_RE.sub("", (raw_url or "").strip())
    if not raw or any(ch.isspace() for ch in raw):
        return "", "", ""
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return "", "", ""
    if scheme not in {"http", "https"} or not host:
        return "", "", ""
    kept_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not _is_tracking_param(k)
    ]
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    path = parsed.path or ""
    query = urlencode(kept_pairs, doseq=True)
    cleaned = urlunsplit((scheme, netloc, path, query, ""))
    if len(cleaned) > max_len:
        short_url = urlunsplit((scheme, netloc, path, "", ""))
        cleaned = short_url if len(short_url) <= max_len else cleaned[:max_len]
    cleaned = redact_url(cleaned)

    dedupe_host = host
    for prefix in ("www.", "m.", "mobile.", "amp."):
        if dedupe_host.startswith(prefix) and len(dedupe_host) > len(prefix) + 3:
            dedupe_host = dedupe_host[len(prefix):]
            break
    dedupe_path = _MULTI_SLASH_RE.sub("/", path.lower()).rstrip("/")
    for suffix in ("/amp", ".amp"):
        if dedupe_path.endswith(suffix):
            dedupe_path = dedupe_path[: -len(suffix)].rstrip("/")
            break
    sorted_pairs = sorted((k.lower(), v) for k, v in kept_pairs)
    dedupe_query = urlencode(sorted_pairs, doseq=True)
    dedupe_key = f"{dedupe_host}{dedupe_path}"
    if dedupe_query:
        dedupe_key = f"{dedupe_key}?{dedupe_query}"
    return cleaned, dedupe_key, host


def _is_low_signal_url(url: str, host: str) -> bool:
    if not host:
        return True
    if _PINTEREST_HOST_RE.match(host):
        return True
    for bad in _LOW_SIGNAL_EXACT_HOSTS:
        if host == bad or host.endswith(f".{bad}"):
            return True
    try:
        path = urlsplit(url).path or ""
    except ValueError:
        return True
    if _AD_PATH_RE.match(path):
        return True
    return False


def _is_low_signal_snippet(title: str, snippet: str) -> bool:
    if not snippet or len(snippet) < 12:
        return True
    if _JUNK_SNIPPET_RE.match(snippet):
        return True
    if _BOILERPLATE_BANNER_RE.search(snippet) and len(snippet) <= 180:
        return True
    if title and snippet.lower().strip(" .-|") == title.lower().strip(" .-|"):
        return True
    return False


def _trim_text(text: str, max_chars: int) -> str:
    clean = _WS_RE.sub(" ", _ZW_RE.sub("", text or "")).strip()
    if max_chars <= 0 or len(clean) <= max_chars:
        return clean
    if max_chars <= 2:
        return clean[:max_chars]
    budget = max_chars - 1
    window = clean[:budget]
    cut = window.rfind(" ")
    if cut >= int(budget * 0.55):
        head = window[:cut].rstrip(" ,;:-/|")
        if head:
            return f"{head}…"
    return f"{window.rstrip()}…"


def _trim_multiline(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if max_chars <= 2:
        return text[:max_chars]
    budget = max_chars - 1
    window = text[:budget]
    nl_cut = window.rfind("\n")
    if nl_cut >= int(budget * 0.65):
        return f"{window[:nl_cut].rstrip()}…"
    sp_cut = window.rfind(" ")
    if sp_cut >= int(budget * 0.55):
        head = window[:sp_cut].rstrip(" ,;:-/|")
        if head:
            return f"{head}…"
    return f"{window.rstrip()}…"


def _is_clean_result(title: str, url: str, snippet: str) -> bool:
    return is_clean_search_result(title, url, snippet)


def _filter_and_dedupe(
    items: List[Dict[str, str]],
    limit: int,
    *,
    title_limit: int = 100,
    snippet_limit: int = 220,
    url_limit: int = 300,
) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for it in items:
        raw_url = str(it.get("url") or "").strip()
        raw_title = str(it.get("title") or "").strip()
        raw_snippet = str(it.get("snippet") or "").strip()
        if not raw_url or not _is_clean_result(raw_title, raw_url, raw_snippet):
            continue
        clean_url, dedupe_key, host = _canonical_url(raw_url, max_len=url_limit)
        if not clean_url or not dedupe_key or _is_low_signal_url(clean_url, host):
            continue
        title = _trim_text(raw_title, title_limit)
        snippet = _trim_text(raw_snippet, snippet_limit)
        if not title or _is_low_signal_snippet(title, snippet):
            continue
        if not _is_clean_result(title, clean_url, snippet):
            continue
        if dedupe_key in seen_urls:
            continue
        title_fp = _TITLE_ALNUM_RE.sub("", title.lower())
        if len(title_fp) >= 28 and title_fp in seen_titles:
            continue
        seen_urls.add(dedupe_key)
        if len(title_fp) >= 28:
            seen_titles.add(title_fp)
        cleaned_it: Dict[str, str] = {}
        for k, v in it.items():
            if k == "title":
                cleaned_it[k] = title
            elif k == "url":
                cleaned_it[k] = clean_url
            elif k == "snippet":
                cleaned_it[k] = snippet
            elif k == "source":
                cleaned_it[k] = _trim_text(str(v or ""), 50)
            elif k == "date":
                cleaned_it[k] = _trim_text(str(v or ""), 32)
            else:
                cleaned_it[k] = v
        out.append(cleaned_it)
        if len(out) >= limit:
            break
    return out


def _is_boilerplate_line(line: str) -> bool:
    ln = line.strip()
    if not ln or _PUNCT_ONLY_RE.match(ln):
        return True
    if len(ln) <= 95 and _BOILERPLATE_SHORT_RE.match(ln):
        return True
    if len(ln) <= 260 and _BOILERPLATE_BANNER_RE.search(ln):
        return True
    return False


def _clean_text_lines(raw_lines: List[str], max_chars: int) -> str:
    kept: List[str] = []
    seen: set[str] = set()
    total = 0
    for raw_ln in raw_lines:
        ln = _HORIZ_WS_RE.sub(" ", _ZW_RE.sub("", raw_ln).replace("\xa0", " ")).strip()
        if _is_boilerplate_line(ln):
            continue
        fp = _TITLE_ALNUM_RE.sub("", ln.lower())
        if fp and fp in seen:
            continue
        if fp:
            seen.add(fp)
        kept.append(ln)
        total += len(ln) + 1
        if total >= max_chars + 512:
            break
    return _trim_multiline("\n".join(kept), max_chars)


def _strip_tags_to_lines(html_fragment: str) -> List[str]:
    body = _BLOCK_BREAK_RE.sub("\n", html_fragment)
    body = _TAG_RE.sub(" ", body)
    body = html.unescape(body)
    return body.splitlines()


def _html_to_text(raw_html: str, limit: int = 3200) -> tuple[str, str]:
    tm = _TITLE_RE.search(raw_html)
    title = _trim_text(html.unescape(_TAG_RE.sub("", tm.group(1))), 120) if tm else ""
    body = _COMMENT_RE.sub(" ", raw_html)
    body = _TAG_SCRIPT_RE.sub(" ", body)
    slim_body = _TAG_CHROME_RE.sub(" ", body)
    slim_text = _clean_text_lines(_strip_tags_to_lines(slim_body), limit)
    if len(slim_text) >= 120:
        return title, slim_text
    fallback_text = _clean_text_lines(_strip_tags_to_lines(body), limit)
    return title, fallback_text if len(fallback_text) > len(slim_text) else slim_text


def _clean_plain_text(raw_text: str, limit: int = 3200) -> str:
    cleaned = _ZW_RE.sub("", (raw_text or "").replace("\xa0", " "))
    lines = [_HORIZ_WS_RE.sub(" ", ln).strip() for ln in cleaned.splitlines()]
    compact = "\n".join(ln for ln in lines if ln)
    return _trim_multiline(compact, limit)


def _ddg_text_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
        is_v9 = True
    except ImportError:
        from duckduckgo_search import DDGS
        is_v9 = False
    fetch_n = min(15, max_results + 6)
    backends = ("duckduckgo,startpage,wikipedia", "auto") if is_v9 else ("auto",)
    collected: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for backend in backends:
            try:
                kwargs: Dict[str, Any] = {
                    "region": "us-en",
                    "safesearch": "on",
                    "max_results": fetch_n,
                }
                if backend != "auto":
                    kwargs["backend"] = backend
                raw = ddgs.text(query, **kwargs)
                rows = [
                    {
                        "title": str(r.get("title") or "")[:300],
                        "url": str(r.get("href") or r.get("url") or "")[:1200],
                        "snippet": str(r.get("body") or r.get("snippet") or "")[:800],
                    }
                    for r in (raw or [])
                ]
                clean = _filter_and_dedupe(rows, max_results, title_limit=100, snippet_limit=220)
                if clean:
                    return clean
                collected.extend(rows)
            except Exception:
                continue
    return _filter_and_dedupe(collected, max_results, title_limit=100, snippet_limit=220)


def _ddg_news_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    fetch_n = min(15, max_results + 6)
    rows: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for r in ddgs.news(query, region="us-en", safesearch="on", max_results=fetch_n) or []:
            rows.append({
                "title": str(r.get("title") or "")[:300],
                "source": str(r.get("source") or "")[:100],
                "date": str(r.get("date") or "")[:40],
                "url": str(r.get("url") or "")[:1200],
                "snippet": str(r.get("body") or "")[:800],
            })
    return _filter_and_dedupe(rows, max_results, title_limit=100, snippet_limit=190)


async def _search_tavily(query: str, lim: int, api_key: str) -> Dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=9.0) as c:
            r = await c.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": min(10, lim + 4),
                },
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            if not isinstance(payload, dict):
                return None
            rows = [
                {
                    "title": str(it.get("title") or "")[:300],
                    "url": str(it.get("url") or "")[:1200],
                    "snippet": str(it.get("content") or "")[:800],
                }
                for it in (payload.get("results") or [])
            ]
            items = _filter_and_dedupe(rows, lim, title_limit=100, snippet_limit=220)
            if items:
                return {"ok": True, "engine": "tavily", "query": query, "results": items}
    except Exception:
        pass
    return None


async def _search_brave(query: str, lim: int, api_key: str) -> Dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=9.0) as c:
            r = await c.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": min(10, lim + 4), "safesearch": "strict"},
                headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            if not isinstance(payload, dict):
                return None
            web_obj = payload.get("web") if isinstance(payload.get("web"), dict) else {}
            raw = web_obj.get("results") or []
            rows = [
                {
                    "title": str(it.get("title") or "")[:300],
                    "url": str(it.get("url") or "")[:1200],
                    "snippet": str(it.get("description") or "")[:800],
                }
                for it in raw
            ]
            items = _filter_and_dedupe(rows, lim, title_limit=100, snippet_limit=220)
            if items:
                return {"ok": True, "engine": "brave", "query": query, "results": items}
    except Exception:
        pass
    return None


async def _search_serper(query: str, lim: int, api_key: str) -> Dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=9.0) as c:
            r = await c.post(
                "https://google.serper.dev/search",
                json={"q": query, "num": min(10, lim + 4), "safe": "active"},
                headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            if not isinstance(payload, dict):
                return None
            rows = [
                {
                    "title": str(it.get("title") or "")[:300],
                    "url": str(it.get("link") or "")[:1200],
                    "snippet": str(it.get("snippet") or "")[:800],
                }
                for it in (payload.get("organic") or [])
            ]
            items = _filter_and_dedupe(rows, lim, title_limit=100, snippet_limit=220)
            if items:
                return {"ok": True, "engine": "serper", "query": query, "results": items}
    except Exception:
        pass
    return None


async def web_search(query: str, *, max_results: int = 5, client: httpx.AsyncClient | None = None) -> Dict[str, Any]:
    raw_q = (query or "").strip()[:240]
    q = _clean_query(raw_q, 240)
    if not q:
        return {"ok": False, "error": "Empty search query."}
    if is_blocked_query(raw_q) or is_blocked_query(q):
        return {"ok": False, "error": "Blocked: explicit or adult content queries are not allowed."}
    lim = max(1, min(8, int(max_results)))

    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    if tavily_key:
        res = await _search_tavily(q, lim, tavily_key)
        if res:
            return res

    brave_key = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()
    if brave_key:
        res = await _search_brave(q, lim, brave_key)
        if res:
            return res

    serper_key = os.getenv("SERPER_API_KEY", "").strip()
    if serper_key:
        res = await _search_serper(q, lim, serper_key)
        if res:
            return res

    searx = os.getenv("SEARXNG_URL", "").strip().rstrip("/")
    if searx.startswith(("https://", "http://")):
        try:
            async with httpx.AsyncClient(timeout=8.0) as c:
                r = await c.get(f"{searx}/search", params={"q": q, "format": "json", "safesearch": 2})
                if r.status_code == 200:
                    try:
                        payload = r.json()
                    except ValueError:
                        payload = {}
                    results = (payload.get("results") or []) if isinstance(payload, dict) else []
                    rows = [
                        {
                            "title": str(it.get("title") or "")[:300],
                            "url": str(it.get("url") or "")[:1200],
                            "snippet": str(it.get("content") or "")[:800],
                        }
                        for it in results
                    ]
                    items = _filter_and_dedupe(rows, lim, title_limit=100, snippet_limit=220)
                    if items:
                        return {"ok": True, "engine": "searxng", "query": q, "results": items}
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_DDG_POOL, _ddg_text_sync, q, lim), timeout=12.0)
        if not items:
            relaxed = _relax_query(q)
            if relaxed and not is_blocked_query(relaxed):
                try:
                    retry_items = await asyncio.wait_for(
                        loop.run_in_executor(_DDG_POOL, _ddg_text_sync, relaxed, lim),
                        timeout=8.0,
                    )
                except Exception:
                    retry_items = []
                if retry_items:
                    return {
                        "ok": True,
                        "engine": "metasearch",
                        "query": q,
                        "relaxed_query": relaxed,
                        "results": retry_items,
                    }
        return {"ok": True, "engine": "metasearch", "query": q, "results": items}
    except Exception as exc:
        return {"ok": False, "error": f"Search failed: {type(exc).__name__}"}


async def news_check(query: str, *, max_results: int = 6) -> Dict[str, Any]:
    raw_q = (query or "").strip()[:240]
    q = _clean_query(raw_q, 240)
    if not q:
        return {"ok": False, "error": "Empty news query."}
    if is_blocked_query(raw_q) or is_blocked_query(q):
        return {"ok": False, "error": "Blocked: explicit or adult content queries are not allowed."}
    lim = max(2, min(8, int(max_results)))
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_DDG_POOL, _ddg_news_sync, q, lim), timeout=12.0)
        sources = sorted({it["source"] for it in items if it.get("source")})
        return {"ok": True, "query": q, "source_count": len(sources), "sources": sources[:6], "articles": items}
    except Exception as exc:
        return {"ok": False, "error": f"News check failed: {type(exc).__name__}"}


async def fetch_page(client: httpx.AsyncClient, url: str, *, max_chars: int = 3000) -> Dict[str, Any]:
    if is_blocked_url(url):
        return {"ok": False, "error": "Blocked: explicit or adult domains are not allowed."}
    resp, body, final_url, err = await safe_stream_request(
        client,
        "GET",
        url,
        headers={"User-Agent": "ProbeAI/1.0 (+https://github.com/SUDEEPBOTS)"},
        max_bytes=160_000,
        timeout_sec=8.0,
    )
    if err or resp is None:
        return {"ok": False, "error": err or "Fetch failed."}
    if is_blocked_url(final_url):
        return {"ok": False, "error": "Blocked: redirect resolved to a restricted domain."}
    ctype = resp.headers.get("content-type", "").lower()
    raw_text = body.decode("utf-8", errors="replace")
    head_probe = raw_text[:400].lower()
    limit = max(1, int(max_chars))
    if "html" in ctype or "<html" in head_probe or "<!doctype html" in head_probe:
        title, text = _html_to_text(raw_text, limit=limit + 512)
    else:
        title, text = "", _clean_plain_text(raw_text, limit=limit + 512)
    safe_title = _trim_text(redact_secrets(title), 120)
    safe_text = _trim_multiline(redact_secrets(text), limit)
    return {
        "ok": 200 <= resp.status_code < 400,
        "status": resp.status_code,
        "url": redact_url(final_url),
        "content_type": ctype[:80],
        "title": safe_title,
        "text": safe_text,
    }
