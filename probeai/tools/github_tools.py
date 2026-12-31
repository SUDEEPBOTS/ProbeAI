from __future__ import annotations

import datetime as dt
import os
import re
from typing import Any, Dict, List

import httpx

_GH_API = "https://api.github.com"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _gh_headers() -> Dict[str, str]:
    hdrs = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ProbeAI/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    tok = os.getenv("GITHUB_TOKEN", "").strip()
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
    return hdrs


def _clean_repo(raw: str) -> str:
    s = (raw or "").strip()
    m = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", s, re.I)
    if m:
        s = m.group(1)
    s = s.removesuffix(".git").strip("/")
    return s if _REPO_RE.fullmatch(s) else ""


def _fmt_item(it: dict) -> Dict[str, Any]:
    return {
        "name": str(it.get("full_name") or ""),
        "url": str(it.get("html_url") or ""),
        "description": str(it.get("description") or "")[:180],
        "stars": int(it.get("stargazers_count") or 0),
        "forks": int(it.get("forks_count") or 0),
        "open_issues": int(it.get("open_issues_count") or 0),
        "language": str(it.get("language") or "unknown"),
        "updated_at": str(it.get("pushed_at") or it.get("updated_at") or "")[:10],
    }


async def github_search(client: httpx.AsyncClient, query: str, *, limit: int = 5) -> Dict[str, Any]:
    q = (query or "").strip()[:160]
    if not q:
        return {"ok": False, "error": "Empty GitHub search query."}
    lim = max(1, min(8, int(limit)))
    try:
        r = await client.get(
            f"{_GH_API}/search/repositories",
            headers=_gh_headers(),
            params={"q": q, "sort": "stars", "order": "desc", "per_page": lim},
            timeout=10.0,
        )
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub API HTTP {r.status_code}"}
        try:
            payload = r.json()
        except ValueError:
            return {"ok": False, "error": "Invalid JSON from GitHub API."}
        items = [_fmt_item(it) for it in (payload.get("items") or [])[:lim]]
        return {"ok": True, "query": q, "total_count": int(payload.get("total_count") or 0), "repos": items}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"GitHub request failed: {type(exc).__name__}"}


async def github_repo(client: httpx.AsyncClient, repo: str) -> Dict[str, Any]:
    full = _clean_repo(repo)
    if not full:
        return {"ok": False, "error": "Invalid repo. Use owner/repo format."}
    try:
        r = await client.get(f"{_GH_API}/repos/{full}", headers=_gh_headers(), timeout=10.0)
        if r.status_code == 404:
            return {"ok": False, "error": f"Repository {full} not found."}
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub API HTTP {r.status_code}"}
        try:
            d = r.json()
        except ValueError:
            return {"ok": False, "error": "Invalid JSON from GitHub API."}
        info = _fmt_item(d)
        info["license"] = str(((d.get("license") or {}).get("spdx_id")) or "none")
        info["default_branch"] = str(d.get("default_branch") or "main")
        info["topics"] = list(d.get("topics") or [])[:8]
        info["watchers"] = int(d.get("subscribers_count") or 0)
        info["archived"] = bool(d.get("archived", False))
        rel = await client.get(f"{_GH_API}/repos/{full}/releases/latest", headers=_gh_headers(), timeout=6.0)
        if rel.status_code == 200:
            try:
                rd = rel.json()
                info["latest_release"] = {
                    "tag": str(rd.get("tag_name") or ""),
                    "published_at": str(rd.get("published_at") or "")[:10],
                }
            except ValueError:
                pass
        return {"ok": True, "repo": info}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"GitHub request failed: {type(exc).__name__}"}


async def github_trending(
    client: httpx.AsyncClient,
    *,
    language: str = "",
    period: str = "weekly",
    limit: int = 6,
) -> Dict[str, Any]:
    days = {"daily": 1, "weekly": 7, "monthly": 30}.get(period.strip().lower(), 7)
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    lang = re.sub(r"[^A-Za-z0-9+#._-]", "", (language or "").strip())[:24]
    q = f"created:>{since}" + (f" language:{lang}" if lang else "")
    lim = max(1, min(10, int(limit)))
    try:
        r = await client.get(
            f"{_GH_API}/search/repositories",
            headers=_gh_headers(),
            params={"q": q, "sort": "stars", "order": "desc", "per_page": lim},
            timeout=10.0,
        )
        if r.status_code != 200:
            return {"ok": False, "error": f"GitHub API HTTP {r.status_code}"}
        try:
            payload = r.json()
        except ValueError:
            return {"ok": False, "error": "Invalid JSON from GitHub API."}
        items = [_fmt_item(it) for it in (payload.get("items") or [])[:lim]]
        return {"ok": True, "period": period, "language": lang or "all", "since": since, "repos": items}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"GitHub request failed: {type(exc).__name__}"}
