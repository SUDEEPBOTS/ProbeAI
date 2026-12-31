from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import typing
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpcore
import httpx

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
}
_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:ghp_|gho_|github_pat_|rnd_|gsk_|hf_|cfut_|cfk_|sk-|re_|vx_live_|vx_test_|AIza|AKIA|ASIA|xox[baprs]-)[A-Za-z0-9._-]{10,}"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"
    r"|\bBasic\s+(?=[A-Za-z0-9+/=]{16,}(?:[^A-Za-z0-9+/=]|$))[A-Za-z0-9+/]{14,}={0,2}"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
)
_TG_TOKEN_RE = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")
_SENSITIVE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "api-key",
    "apikey",
    "x-auth-token",
    "x-access-token",
    "x-csrf-token",
    "x-xsrf-token",
    "x-amz-security-token",
    "x-goog-api-key",
    "www-authenticate",
    "proxy-authenticate",
    "x-telegram-bot-api-secret-token",
}
_REDIRECT_STRIP_HEADERS = _SENSITIVE_HEADERS | {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "content-type",
}
_SECRET_QUERY_KEYS = {
    "api_key",
    "apikey",
    "key",
    "token",
    "access_token",
    "auth",
    "secret",
    "password",
    "passwd",
    "sig",
    "signature",
    "x-amz-signature",
    "x-amz-security-token",
}
_MAX_REDIRECTS = 4
_RUNTIME_SECRETS: List[str] = []


def register_runtime_secrets(values: Iterable[str]) -> None:
    _RUNTIME_SECRETS.clear()
    seen: set[str] = set()
    for val in values:
        s = (val or "").strip()
        if len(s) >= 8 and s not in seen:
            seen.add(s)
            _RUNTIME_SECRETS.append(s)


def redact_secrets(text: str) -> str:
    if not text:
        return ""
    out = text
    for sec in _RUNTIME_SECRETS:
        if sec in out:
            out = out.replace(sec, "[REDACTED]")
    out = _SECRET_RE.sub("[REDACTED]", out)
    return _TG_TOKEN_RE.sub("[REDACTED_TOKEN]", out)


def redact_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return redact_secrets(raw)
    if not parsed.query:
        return redact_secrets(raw)
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    redacted_pairs: List[Tuple[str, str]] = []
    changed = False
    for k, v in pairs:
        if k.lower() in _SECRET_QUERY_KEYS:
            redacted_pairs.append((k, "[REDACTED]"))
            changed = True
        else:
            rv = redact_secrets(v)
            if rv != v:
                changed = True
            redacted_pairs.append((k, rv))
    if not changed:
        return redact_secrets(raw)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(redacted_pairs), parsed.fragment))


def sanitize_headers(headers: Dict[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in list(headers.items())[:48]:
        lk = k.lower()
        if lk in _SENSITIVE_HEADERS:
            out[k] = "[REDACTED]"
        else:
            out[k] = redact_secrets(str(v))[:200]
    return out


def _ip_is_public(ip_str: str) -> bool:
    if not ip_str or "%" in ip_str:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.is_site_local:
            return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
        and not getattr(addr, "is_site_local", False)
    )


def _resolve_host_sync(host: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: List[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    return list(dict.fromkeys(ips))


def _origin_key(url: str) -> Optional[Tuple[str, str, int]]:
    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return None
    if scheme not in {"http", "https"} or not host:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


class _PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Optional[typing.Iterable[httpcore.SOCKET_OPTION]] = None,
    ) -> httpcore.AsyncNetworkStream:
        clean_host = (host or "").strip().lower().rstrip(".")
        if not clean_host or "%" in clean_host:
            raise httpcore.ConnectError("Blocked invalid hostname.")
        if clean_host in _BLOCKED_HOSTNAMES or clean_host.endswith((".local", ".internal", ".localhost")):
            raise httpcore.ConnectError("Blocked internal hostname.")
        if port <= 0 or port > 65535:
            raise httpcore.ConnectError("Blocked invalid port.")
        try:
            addr = ipaddress.ip_address(clean_host)
            if not _ip_is_public(str(addr)):
                raise httpcore.ConnectError("Blocked non-public IP address.")
            target_ip = str(addr)
        except ValueError:
            try:
                ips = await asyncio.to_thread(_resolve_host_sync, clean_host, port)
            except (socket.gaierror, UnicodeError, OSError) as exc:
                raise httpcore.ConnectError(f"DNS resolution failed: {exc}") from exc
            if not ips:
                raise httpcore.ConnectError("No IP addresses resolved.")
            for ip in ips:
                if not _ip_is_public(ip):
                    raise httpcore.ConnectError("Blocked: hostname resolves to a non-public IP.")
            target_ip = ips[0]
        return await self._inner.connect_tcp(
            target_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: Optional[float] = None,
        socket_options: Optional[typing.Iterable[httpcore.SOCKET_OPTION]] = None,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("Unix sockets are disabled.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PinnedResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream: typing.AsyncIterable[bytes]) -> None:
        self._stream = stream

    async def __aiter__(self) -> typing.AsyncIterator[bytes]:
        async for part in self._stream:
            yield part

    async def aclose(self) -> None:
        if hasattr(self._stream, "aclose"):
            await self._stream.aclose()


class _PinnedAsyncTransport(httpx.AsyncBaseTransport):
    def __init__(self, max_connections: int = 20, max_keepalive_connections: int = 10) -> None:
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=_PinnedNetworkBackend(),
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            http1=True,
            http2=False,
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        core_req = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        try:
            core_resp = await self._pool.handle_async_request(core_req)
        except httpcore.ConnectTimeout as exc:
            raise httpx.ConnectTimeout(str(exc), request=request) from exc
        except httpcore.ReadTimeout as exc:
            raise httpx.ReadTimeout(str(exc), request=request) from exc
        except httpcore.PoolTimeout as exc:
            raise httpx.PoolTimeout(str(exc), request=request) from exc
        except httpcore.ConnectError as exc:
            raise httpx.ConnectError(str(exc), request=request) from exc
        except httpcore.NetworkError as exc:
            raise httpx.NetworkError(str(exc), request=request) from exc
        except httpcore.ProtocolError as exc:
            raise httpx.ProtocolError(str(exc), request=request) from exc
        except httpcore.HTTPError as exc:
            raise httpx.RequestError(str(exc), request=request) from exc
        return httpx.Response(
            status_code=core_resp.status,
            headers=core_resp.headers,
            stream=_PinnedResponseStream(core_resp.stream),
            extensions=core_resp.extensions,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


def build_safe_http_client(
    *,
    timeout_sec: float = 12.0,
    max_connections: int = 20,
    max_keepalive_connections: int = 10,
) -> httpx.AsyncClient:
    transport = _PinnedAsyncTransport(
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
    )
    return httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(timeout_sec, connect=5.0),
        follow_redirects=False,
    )


async def validate_public_url(url: str) -> Tuple[bool, str, List[str]]:
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        return False, "Invalid URL.", []
    if any(ch.isspace() for ch in raw):
        return False, "URL cannot contain whitespace.", []
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        parsed_port = parsed.port
    except ValueError:
        return False, "Malformed URL.", []
    if scheme not in {"http", "https"}:
        return False, "Only http:// and https:// URLs are allowed.", []
    if not host or "%" in host:
        return False, "URL is missing a valid hostname.", []
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost")):
        return False, "Blocked internal hostname.", []
    if parsed.username or parsed.password:
        return False, "Credentials in URL are not allowed.", []
    if parsed_port is not None and not (1 <= parsed_port <= 65535):
        return False, "Invalid port.", []
    port = parsed_port if parsed_port is not None else (443 if scheme == "https" else 80)
    try:
        addr = ipaddress.ip_address(host)
        if not _ip_is_public(str(addr)):
            return False, "Blocked non-public IP address.", []
        return True, "", [str(addr)]
    except ValueError:
        pass
    try:
        ips = await asyncio.to_thread(_resolve_host_sync, host, port)
    except (socket.gaierror, UnicodeError, OSError):
        return False, f"DNS resolution failed for {host}.", []
    if not ips:
        return False, f"No IP addresses found for {host}.", []
    for ip in ips:
        if not _ip_is_public(ip):
            return False, "Blocked: hostname resolves to a non-public IP.", []
    return True, "", ips


async def safe_stream_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    json_body: Optional[object] = None,
    max_bytes: int = 131072,
    timeout_sec: float = 8.0,
) -> Tuple[Optional[httpx.Response], bytes, str, str]:
    cur_url = (url or "").strip()
    cur_method = (method or "GET").upper()
    cur_headers: Dict[str, str] = dict(headers or {})
    cur_headers.setdefault("Accept-Encoding", "identity")
    cur_body = json_body
    start_origin = _origin_key(cur_url)

    for _ in range(_MAX_REDIRECTS + 1):
        ok, err, _ = await validate_public_url(cur_url)
        if not ok:
            return None, b"", redact_url(cur_url), err
        cur_origin = _origin_key(cur_url)
        if start_origin and cur_origin and start_origin[0] == "https" and cur_origin[0] == "http":
            return None, b"", redact_url(cur_url), "Blocked HTTPS to HTTP redirect downgrade."
        if start_origin and cur_origin and cur_origin != start_origin:
            cur_headers = {
                k: v for k, v in cur_headers.items() if k.lower() not in _REDIRECT_STRIP_HEADERS
            }
            cur_body = None
        try:
            async with client.stream(
                cur_method,
                cur_url,
                headers=cur_headers,
                json=cur_body if cur_method in {"POST", "PUT", "PATCH"} else None,
                follow_redirects=False,
                timeout=httpx.Timeout(timeout_sec, connect=5.0),
            ) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    loc = resp.headers.get("location")
                    if not loc:
                        return resp, b"", redact_url(cur_url), ""
                    next_url = urljoin(cur_url, loc.strip())
                    next_origin = _origin_key(next_url)
                    if cur_origin and next_origin and cur_origin[0] == "https" and next_origin[0] == "http":
                        return None, b"", redact_url(next_url), "Blocked HTTPS to HTTP redirect downgrade."
                    if cur_origin and next_origin and next_origin != cur_origin:
                        cur_headers = {
                            k: v for k, v in cur_headers.items() if k.lower() not in _REDIRECT_STRIP_HEADERS
                        }
                        cur_body = None
                    if resp.status_code in {301, 302, 303} and cur_method not in {"GET", "HEAD"}:
                        cur_method = "GET"
                        cur_body = None
                        cur_headers = {
                            k: v
                            for k, v in cur_headers.items()
                            if k.lower() not in {"content-type", "content-length", "transfer-encoding"}
                        }
                    cur_url = next_url
                    continue
                chunks: List[bytes] = []
                total = 0
                if cur_method != "HEAD":
                    async for chunk in resp.aiter_bytes(chunk_size=16384):
                        remaining = max_bytes - total
                        if remaining <= 0:
                            break
                        chunks.append(chunk[:remaining])
                        total += min(len(chunk), remaining)
                return resp, b"".join(chunks), redact_url(cur_url), ""
        except httpx.TimeoutException:
            return None, b"", redact_url(cur_url), f"Request timed out after {timeout_sec:.0f}s."
        except httpx.HTTPError as exc:
            detail = str(exc) if "Blocked" in str(exc) else type(exc).__name__
            return None, b"", redact_url(cur_url), f"HTTP error: {detail[:120]}"
    return None, b"", redact_url(cur_url), "Too many redirects."
