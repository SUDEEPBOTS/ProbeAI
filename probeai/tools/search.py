from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import html
import os
import re
from typing import Any, Dict, List

import httpx

from ..core.net_guard import redact_secrets, redact_url, safe_stream_request

_DDG_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="probeai-ddg")

_TAG_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _html_to_text(raw_html: str, limit: int = 3200) -> tuple[str, str]:
    tm = _TITLE_RE.search(raw_html)
    title = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub("", tm.group(1)))).strip()[:120] if tm else ""
    body = _TAG_SCRIPT_RE.sub(" ", raw_html)
    body = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", body, flags=re.I)
    body = _TAG_RE.sub(" ", body)
    body = html.unescape(body)
    lines = [_WS_RE.sub(" ", ln).strip() for ln in body.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return title, text[:limit]


def _ddg_text_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    rows: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for r in ddgs.text(query, max_results=max_results):
            rows.append({
                "title": str(r.get("title") or "")[:120],
                "url": str(r.get("href") or r.get("url") or "")[:300],
                "snippet": str(r.get("body") or r.get("snippet") or "")[:240],
            })
    return rows


def _ddg_news_sync(query: str, max_results: int) -> List[Dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    rows: List[Dict[str, str]] = []
    with DDGS() as ddgs:
        for r in ddgs.news(query, max_results=max_results):
            rows.append({
                "title": str(r.get("title") or "")[:120],
                "source": str(r.get("source") or "")[:60],
                "date": str(r.get("date") or "")[:32],
                "url": str(r.get("url") or "")[:300],
                "snippet": str(r.get("body") or "")[:220],
            })
    return rows


async def web_search(query: str, *, max_results: int = 5, client: httpx.AsyncClient | None = None) -> Dict[str, Any]:
    q = (query or "").strip()[:240]
    if not q:
        return {"ok": False, "error": "Empty search query."}
    lim = max(1, min(8, int(max_results)))
    searx = os.getenv("SEARXNG_URL", "").strip().rstrip("/")
    if searx.startswith(("https://", "http://")):
        try:
            owns = client is None
            c = client or httpx.AsyncClient(timeout=8.0)
            try:
                r = await c.get(f"{searx}/search", params={"q": q, "format": "json"})
                if r.status_code == 200:
                    try:
                        payload = r.json()
                    except ValueError:
                        payload = {}
                    results = (payload.get("results") or [])[:lim] if isinstance(payload, dict) else []
                    items = [
                        {
                            "title": str(it.get("title") or "")[:120],
                            "url": str(it.get("url") or "")[:300],
                            "snippet": str(it.get("content") or "")[:240],
                        }
                        for it in results
                    ]
                    if items:
                        return {"ok": True, "engine": "searxng", "query": q, "results": items}
            finally:
                if owns:
                    await c.aclose()
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_DDG_POOL, _ddg_text_sync, q, lim), timeout=10.0)
        return {"ok": True, "engine": "duckduckgo", "query": q, "results": items}
    except Exception as exc:
        return {"ok": False, "error": f"Search failed: {type(exc).__name__}"}


async def news_check(query: str, *, max_results: int = 6) -> Dict[str, Any]:
    q = (query or "").strip()[:240]
    if not q:
        return {"ok": False, "error": "Empty news query."}
    lim = max(2, min(8, int(max_results)))
    try:
        loop = asyncio.get_running_loop()
        items = await asyncio.wait_for(loop.run_in_executor(_DDG_POOL, _ddg_news_sync, q, lim), timeout=10.0)
        sources = sorted({it["source"] for it in items if it.get("source")})
        return {"ok": True, "query": q, "source_count": len(sources), "sources": sources[:6], "articles": items}
    except Exception as exc:
        return {"ok": False, "error": f"News check failed: {type(exc).__name__}"}


async def fetch_page(client: httpx.AsyncClient, url: str, *, max_chars: int = 3000) -> Dict[str, Any]:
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
    ctype = resp.headers.get("content-type", "").lower()
    raw_text = body.decode("utf-8", errors="replace")
    if "html" in ctype or "<html" in raw_text[:300].lower():
        title, text = _html_to_text(raw_text, limit=max_chars)
    else:
        title, text = "", raw_text[:max_chars]
    return {
        "ok": 200 <= resp.status_code < 400,
        "status": resp.status_code,
        "url": redact_url(final_url),
        "content_type": ctype[:80],
        "title": title,
        "text": redact_secrets(text),
    }
