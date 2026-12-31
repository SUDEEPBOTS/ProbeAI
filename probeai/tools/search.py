from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import html
import os
import re
from typing import Any, Dict, List

import httpx

from ..core.net_guard import redact_secrets, redact_url, safe_stream_request
from ..core.safety import is_blocked_query, is_blocked_url, is_clean_search_result

_DDG_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="probeai-ddg")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_TAG_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _is_clean_result(title: str, url: str, snippet: str) -> bool:
    return is_clean_search_result(title, url, snippet)


def _filter_and_dedupe(items: List[Dict[str, str]], limit: int) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen: set[str] = set()
    for it in items:
        url = (it.get("url") or "").strip()
        title = (it.get("title") or "").strip()
        snippet = (it.get("snippet") or "").strip()
        if not url or not _is_clean_result(title, url, snippet):
            continue
        norm = url.lower().rstrip("/")
        if norm in seen:
            continue
        seen.add(norm)
        out.append(it)
        if len(out) >= limit:
            break
    return out


def _html_to_text(raw_html: str, limit: int = 3200) -> tuple[str, str]:
    tm = _TITLE_RE.search(raw_html)
    title = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub("", tm.group(1)))).strip()[:120] if tm else ""
    body = _COMMENT_RE.sub(" ", raw_html)
    body = _TAG_SCRIPT_RE.sub(" ", body)
    body = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", body, flags=re.I)
    body = _TAG_RE.sub(" ", body)
    body = html.unescape(body)
    lines = [_WS_RE.sub(" ", ln).strip() for ln in body.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return title, text[:limit]


def _ddg_text_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
        is_v9 = True
    except ImportError:
        from duckduckgo_search import DDGS
        is_v9 = False
    fetch_n = min(15, max_results + 5)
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
                        "title": str(r.get("title") or "")[:120],
                        "url": str(r.get("href") or r.get("url") or "")[:300],
                        "snippet": str(r.get("body") or r.get("snippet") or "")[:260],
                    }
                    for r in (raw or [])
                ]
                clean = _filter_and_dedupe(rows, max_results)
                if clean:
                    return clean
                collected.extend(rows)
            except Exception:
                continue
    return _filter_and_dedupe(collected, max_results)


def _ddg_news_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    fetch_n = min(15, max_results + 4)
    rows: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for r in ddgs.news(query, region="us-en", safesearch="on", max_results=fetch_n) or []:
            rows.append({
                "title": str(r.get("title") or "")[:120],
                "source": str(r.get("source") or "")[:60],
                "date": str(r.get("date") or "")[:32],
                "url": str(r.get("url") or "")[:300],
                "snippet": str(r.get("body") or "")[:220],
            })
    return _filter_and_dedupe(rows, max_results)


async def _search_tavily(query: str, lim: int, api_key: str) -> Dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=9.0) as c:
            r = await c.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": min(10, lim + 2),
                },
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            if not isinstance(payload, dict):
                return None
            rows = [
                {
                    "title": str(it.get("title") or "")[:120],
                    "url": str(it.get("url") or "")[:300],
                    "snippet": str(it.get("content") or "")[:260],
                }
                for it in (payload.get("results") or [])
            ]
            items = _filter_and_dedupe(rows, lim)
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
                params={"q": query, "count": min(10, lim + 2), "safesearch": "strict"},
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
                    "title": str(it.get("title") or "")[:120],
                    "url": str(it.get("url") or "")[:300],
                    "snippet": str(it.get("description") or "")[:260],
                }
                for it in raw
            ]
            items = _filter_and_dedupe(rows, lim)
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
                json={"q": query, "num": min(10, lim + 2), "safe": "active"},
                headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            )
            if r.status_code != 200:
                return None
            payload = r.json()
            if not isinstance(payload, dict):
                return None
            rows = [
                {
                    "title": str(it.get("title") or "")[:120],
                    "url": str(it.get("link") or "")[:300],
                    "snippet": str(it.get("snippet") or "")[:260],
                }
                for it in (payload.get("organic") or [])
            ]
            items = _filter_and_dedupe(rows, lim)
            if items:
                return {"ok": True, "engine": "serper", "query": query, "results": items}
    except Exception:
        pass
    return None


async def web_search(query: str, *, max_results: int = 5, client: httpx.AsyncClient | None = None) -> Dict[str, Any]:
    q = (query or "").strip()[:240]
    if not q:
        return {"ok": False, "error": "Empty search query."}
    if is_blocked_query(q):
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
                            "title": str(it.get("title") or "")[:120],
                            "url": str(it.get("url") or "")[:300],
                            "snippet": str(it.get("content") or "")[:260],
                        }
                        for it in results
                    ]
                    items = _filter_and_dedupe(rows, lim)
                    if items:
                        return {"ok": True, "engine": "searxng", "query": q, "results": items}
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_DDG_POOL, _ddg_text_sync, q, lim), timeout=12.0)
        return {"ok": True, "engine": "metasearch", "query": q, "results": items}
    except Exception as exc:
        return {"ok": False, "error": f"Search failed: {type(exc).__name__}"}


async def news_check(query: str, *, max_results: int = 6) -> Dict[str, Any]:
    q = (query or "").strip()[:240]
    if not q:
        return {"ok": False, "error": "Empty news query."}
    if is_blocked_query(q):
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
    if "html" in ctype or "<html" in raw_text[:300].lower():
        title, text = _html_to_text(raw_text, limit=max_chars * 2)
    else:
        title, text = "", raw_text[: max_chars * 2]
    return {
        "ok": 200 <= resp.status_code < 400,
        "status": resp.status_code,
        "url": redact_url(final_url),
        "content_type": ctype[:80],
        "title": redact_secrets(title)[:120],
        "text": redact_secrets(text)[:max_chars],
    }
