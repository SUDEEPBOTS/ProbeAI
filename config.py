from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import FrozenSet, Tuple
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

_ASCII_INT_RE = re.compile(r"-?[0-9]+")


def parse_ascii_int(raw: str) -> int | None:
    s = raw.strip()
    if not s or not _ASCII_INT_RE.fullmatch(s):
        return None
    try:
        return int(s)
    except ValueError:
        return None


def _parse_id_set(raw: str) -> FrozenSet[int]:
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        v = parse_ascii_int(part)
        if v is not None:
            ids.add(v)
    return frozenset(ids)


def _parse_str_tuple(raw: str) -> Tuple[str, ...]:
    return tuple(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))


def _parse_int(key: str, default: int, minimum: int = 0, maximum: int = 10_000_000) -> int:
    raw = os.getenv(key, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, min(maximum, int(raw)))
    except ValueError:
        return default


def _parse_mode(raw: str) -> str:
    val = raw.strip().lower()
    if val in {"1", "true", "on", "yes", "force"}:
        return "on"
    if val in {"0", "false", "off", "no"}:
        return "off"
    return "auto"


@dataclass(frozen=True)
class Config:
    bot_token: str
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_models: Tuple[str, ...] = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")
    cf_account_id: str = ""
    cf_ai_token: str = ""
    cf_ai_models: Tuple[str, ...] = (
        "@cf/openai/gpt-oss-120b",
        "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        "@cf/qwen/qwen2.5-coder-32b-instruct",
    )
    ai_provider_order: str = "groq_first"
    github_token: str = ""
    searxng_url: str = ""
    resend_api_key: str = ""
    email_from: str = "ProbeAI <probe@apiwirefetch.com>"
    email_reply_to: str = ""
    owner_ids: FrozenSet[int] = field(default_factory=frozenset)
    staff_ids: FrozenSet[int] = field(default_factory=frozenset)
    allow_public_writes: bool = False
    db_path: str = "data/probeai.db"
    host: str = "0.0.0.0"
    port: int = 8080
    emoji_mode: str = "auto"
    rich_mode: str = "auto"
    sync_emoji_packs: Tuple[str, ...] = ("icons_by_draw", "StatusPackNew", "SoLo_HaMiD", "Musiciconis", "AIActions")
    bot_api_base: str = "https://api.telegram.org"
    poll_timeout: int = 30
    log_level: str = "INFO"

    def validate(self) -> None:
        if not self.bot_token or ":" not in self.bot_token or "REPLACE_WITH" in self.bot_token:
            raise ValueError("BOT_TOKEN is missing or invalid.")
        try:
            parsed_api = urlsplit(self.bot_api_base)
        except ValueError:
            raise ValueError("BOT_API_BASE is malformed.")
        api_host = (parsed_api.hostname or "").lower()
        api_scheme = parsed_api.scheme.lower()
        if api_scheme != "https" and not (
            api_scheme == "http" and api_host in {"127.0.0.1", "localhost", "::1"}
        ):
            raise ValueError("BOT_API_BASE must use https://")
        for hdr_val in (self.email_from, self.email_reply_to):
            if any(c in hdr_val for c in ("\r", "\n", "\x00")):
                raise ValueError("Email header config contains invalid control characters.")

    @classmethod
    def from_env(cls, load_file: bool = True) -> "Config":
        if load_file and load_dotenv is not None:
            load_dotenv(override=False)
        port_val = parse_ascii_int(os.getenv("PORT", ""))
        if port_val is None or not (1 <= port_val <= 65535):
            port_val = parse_ascii_int(os.getenv("HEALTH_PORT", ""))
        port = port_val if (port_val is not None and 1 <= port_val <= 65535) else 8080
        groq_primary = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
        raw_groq_models = _parse_str_tuple(
            os.getenv("GROQ_MODELS", "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b")
        )
        groq_chain = tuple(dict.fromkeys((groq_primary,) + raw_groq_models))
        cf_chain = _parse_str_tuple(
            os.getenv(
                "CF_AI_MODELS",
                "@cf/openai/gpt-oss-120b,@cf/meta/llama-3.3-70b-instruct-fp8-fast,@cf/qwen/qwen2.5-coder-32b-instruct",
            )
        )
        order_raw = os.getenv("AI_PROVIDER_ORDER", "groq_first").strip().lower()
        provider_order = order_raw if order_raw in {"cf_first", "groq_first"} else "groq_first"
        return cls(
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=groq_primary,
            groq_models=groq_chain,
            cf_account_id=os.getenv("CF_ACCOUNT_ID", "").strip(),
            cf_ai_token=os.getenv("CF_AI_TOKEN", "").strip(),
            cf_ai_models=cf_chain,
            ai_provider_order=provider_order,
            github_token=os.getenv("GITHUB_TOKEN", "").strip(),
            searxng_url=os.getenv("SEARXNG_URL", "").strip().rstrip("/"),
            resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
            email_from=os.getenv("EMAIL_FROM", "ProbeAI <probe@apiwirefetch.com>").strip() or "ProbeAI <probe@apiwirefetch.com>",
            email_reply_to=os.getenv("EMAIL_REPLY_TO", "").strip(),
            owner_ids=_parse_id_set(os.getenv("OWNER_IDS", "")),
            staff_ids=_parse_id_set(os.getenv("STAFF_IDS", "")),
            allow_public_writes=os.getenv("ALLOW_PUBLIC_WRITES", "").strip().lower() in {"1", "true", "yes", "on"},
            db_path=os.getenv("DB_PATH", "data/probeai.db").strip() or "data/probeai.db",
            host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=port,
            emoji_mode=_parse_mode(os.getenv("ENABLE_PREMIUM_EMOJI", "auto")),
            rich_mode=_parse_mode(os.getenv("ENABLE_RICH_MESSAGES", "auto")),
            sync_emoji_packs=_parse_str_tuple(
                os.getenv("SYNC_EMOJI_PACKS", "icons_by_draw,StatusPackNew,SoLo_HaMiD,Musiciconis,AIActions")
            ),
            bot_api_base=os.getenv("BOT_API_BASE", "https://api.telegram.org").strip().rstrip("/"),
            poll_timeout=_parse_int("POLL_TIMEOUT", 30, 5, 50),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
        )
