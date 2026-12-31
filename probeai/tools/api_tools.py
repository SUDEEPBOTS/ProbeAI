from __future__ import annotations

import asyncio
import json
import socket
import statistics
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from ..core.net_guard import redact_secrets, redact_url, safe_stream_request, sanitize_headers, validate_public_url

_ALLOWED_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


async def api_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body_json: Optional[object] = None,
    allow_writes: bool = False,
) -> Dict[str, Any]:
    meth = (method or "GET").strip().upper()
    if meth not in _ALLOWED_METHODS:
        return {"ok": False, "error": f"Unsupported method: {meth}"}
    if meth in _WRITE_METHODS and not allow_writes:
        return {"ok": False, "error": f"{meth} requests are restricted to bot owners/admins."}
    t0 = time.monotonic()
    resp, body, final_url, err = await safe_stream_request(
        client,
        meth,
        url,
        headers=headers,
        json_body=body_json,
        max_bytes=120_000,
        timeout_sec=10.0,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    if err or resp is None:
        return {"ok": False, "error": err or "Request failed.", "ms": elapsed_ms}
    raw_preview = body.decode("utf-8", errors="replace")
    pretty_body = raw_preview
    ctype = resp.headers.get("content-type", "")
    if "json" in ctype.lower() and raw_preview.strip():
        try:
            pretty_body = json.dumps(json.loads(raw_preview), ensure_ascii=False, indent=2)
        except Exception:
            pass
    return {
        "ok": 200 <= resp.status_code < 400,
        "method": meth,
        "url": redact_url(final_url),
        "status": resp.status_code,
        "http_version": resp.http_version,
        "ms": elapsed_ms,
        "bytes": len(body),
        "headers": sanitize_headers(dict(resp.headers)),
        "body": redact_secrets(pretty_body)[:1600],
    }


async def speed_test(
    client: httpx.AsyncClient,
    url: str,
    *,
    probes: int = 3,
) -> Dict[str, Any]:
    t_dns = time.monotonic()
    ok, err, ips = await validate_public_url(url)
    dns_ms = round((time.monotonic() - t_dns) * 1000.0, 1)
    if not ok:
        return {"ok": False, "error": err}

    count = max(1, min(5, int(probes)))
    totals: List[float] = []
    sizes: List[int] = []
    statuses: List[int] = []
    http_ver = ""
    final_url = url
    last_err = ""
    for _ in range(count):
        t0 = time.monotonic()
        resp, body, f_url, r_err = await safe_stream_request(
            client,
            "GET",
            url,
            headers={"Cache-Control": "no-cache", "User-Agent": "ProbeAI-SpeedTest/1.0"},
            max_bytes=512_000,
            timeout_sec=10.0,
        )
        dt_ms = (time.monotonic() - t0) * 1000.0
        if r_err or resp is None:
            last_err = r_err or "probe failed"
            continue
        totals.append(round(dt_ms, 1))
        sizes.append(len(body))
        statuses.append(resp.status_code)
        http_ver = resp.http_version
        final_url = f_url or final_url

    if not totals:
        return {"ok": False, "error": last_err or "All probes failed.", "dns_ms": dns_ms}

    avg_ms = round(statistics.mean(totals), 1)
    avg_bytes = int(statistics.mean(sizes))
    kbps = round((avg_bytes / 1024.0) / max(avg_ms / 1000.0, 0.001), 1)
    return {
        "ok": True,
        "url": redact_url(final_url),
        "ip_count": len(ips),
        "dns_ms": dns_ms,
        "probes": len(totals),
        "statuses": statuses,
        "http_version": http_ver,
        "min_ms": min(totals),
        "avg_ms": avg_ms,
        "max_ms": max(totals),
        "avg_bytes": avg_bytes,
        "throughput_kbps": kbps,
    }
