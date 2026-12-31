from __future__ import annotations

import html
import re
from typing import Any, Dict, List

import httpx

from ..core.net_guard import redact_secrets

_RESEND_API = "https://api.resend.com"
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


def is_valid_email(addr: str) -> bool:
    s = (addr or "").strip()
    if not s or len(s) > 160 or any(c in s for c in ("\r", "\n", "\x00", " ")):
        return False
    return bool(_EMAIL_RE.fullmatch(s))


def _headers(api_key: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "ProbeAI/1.0",
    }


def _clean_line(val: str, limit: int) -> str:
    return re.sub(r"[\r\n\x00]+", " ", (val or "")).strip()[:limit]


async def send_email(
    client: httpx.AsyncClient,
    api_key: str,
    *,
    from_addr: str,
    to_addr: str,
    subject: str,
    body_text: str,
    reply_to: str = "",
) -> Dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "Email service is not configured."}
    to_clean = (to_addr or "").strip()
    if not is_valid_email(to_clean):
        return {"ok": False, "error": "Invalid recipient email address."}
    subj = _clean_line(subject, 180)
    if not subj:
        return {"ok": False, "error": "Email subject cannot be empty."}
    text = (body_text or "").strip()[:8000]
    if not text:
        return {"ok": False, "error": "Email body cannot be empty."}
    body_html = "<div style=\"font-family:system-ui,-apple-system,sans-serif;line-height:1.5;color:#111\">" + html.escape(text).replace("\n", "<br>") + "</div>"
    payload: Dict[str, Any] = {
        "from": from_addr,
        "to": [to_clean],
        "subject": subj,
        "text": text,
        "html": body_html,
    }
    if reply_to and is_valid_email(reply_to):
        payload["reply_to"] = reply_to
    try:
        r = await client.post(f"{_RESEND_API}/emails", headers=_headers(api_key), json=payload, timeout=12.0)
        if r.status_code not in {200, 201}:
            return {"ok": False, "error": f"Email send failed (HTTP {r.status_code})."}
        data = r.json()
        return {"ok": True, "id": str(data.get("id") or ""), "to": to_clean, "subject": subj}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Email request failed: {type(exc).__name__}"}
    except ValueError:
        return {"ok": False, "error": "Invalid response from email provider."}


async def list_sent_emails(client: httpx.AsyncClient, api_key: str, *, limit: int = 8) -> Dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "Email service is not configured."}
    lim = max(1, min(15, int(limit)))
    try:
        r = await client.get(f"{_RESEND_API}/emails", headers=_headers(api_key), params={"limit": lim}, timeout=10.0)
        if r.status_code != 200:
            return {"ok": False, "error": f"Could not fetch sent emails (HTTP {r.status_code})."}
        rows = (r.json().get("data") or [])[:lim]
        items: List[Dict[str, str]] = []
        for it in rows:
            to_list = it.get("to") or []
            to_val = ", ".join(str(x) for x in to_list) if isinstance(to_list, list) else str(to_list)
            items.append({
                "id": str(it.get("id") or ""),
                "to": to_val[:120],
                "subject": str(it.get("subject") or "(no subject)")[:120],
                "status": str(it.get("last_event") or "sent"),
                "created_at": str(it.get("created_at") or "")[:19].replace("T", " "),
            })
        return {"ok": True, "emails": items}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Request failed: {type(exc).__name__}"}
    except ValueError:
        return {"ok": False, "error": "Invalid response from email provider."}


async def list_received_emails(client: httpx.AsyncClient, api_key: str, *, limit: int = 8) -> Dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "Email service is not configured."}
    lim = max(1, min(15, int(limit)))
    try:
        r = await client.get(f"{_RESEND_API}/emails/receiving", headers=_headers(api_key), params={"limit": lim}, timeout=10.0)
        if r.status_code != 200:
            return {"ok": False, "error": f"Could not fetch inbox (HTTP {r.status_code})."}
        rows = (r.json().get("data") or [])[:lim]
        items: List[Dict[str, str]] = []
        for it in rows:
            to_list = it.get("to") or []
            to_val = ", ".join(str(x) for x in to_list) if isinstance(to_list, list) else str(to_list)
            items.append({
                "id": str(it.get("id") or ""),
                "from": str(it.get("from") or "")[:120],
                "to": to_val[:120],
                "subject": str(it.get("subject") or "(no subject)")[:120],
                "created_at": str(it.get("created_at") or "")[:19].replace("T", " "),
            })
        return {"ok": True, "emails": items}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Request failed: {type(exc).__name__}"}
    except ValueError:
        return {"ok": False, "error": "Invalid response from email provider."}


async def read_received_email(client: httpx.AsyncClient, api_key: str, email_id: str) -> Dict[str, Any]:
    if not api_key:
        return {"ok": False, "error": "Email service is not configured."}
    eid = (email_id or "").strip()
    if not _ID_RE.fullmatch(eid):
        return {"ok": False, "error": "Invalid email ID."}
    try:
        r = await client.get(f"{_RESEND_API}/emails/receiving/{eid}", headers=_headers(api_key), timeout=10.0)
        if r.status_code == 404:
            return {"ok": False, "error": "Email not found."}
        if r.status_code != 200:
            return {"ok": False, "error": f"Could not read email (HTTP {r.status_code})."}
        d = r.json()
        raw_text = str(d.get("text") or "")
        if not raw_text and d.get("html"):
            raw_text = re.sub(r"<[^>]+>", " ", str(d.get("html")))
            raw_text = re.sub(r"\s+", " ", html.unescape(raw_text)).strip()
        return {
            "ok": True,
            "id": str(d.get("id") or eid),
            "from": str(d.get("from") or "")[:160],
            "to": d.get("to") or [],
            "subject": str(d.get("subject") or "(no subject)")[:180],
            "created_at": str(d.get("created_at") or "")[:19].replace("T", " "),
            "text": redact_secrets(raw_text[:2500]),
        }
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Request failed: {type(exc).__name__}"}
    except ValueError:
        return {"ok": False, "error": "Invalid response from email provider."}
