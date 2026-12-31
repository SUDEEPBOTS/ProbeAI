from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote

_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]+")
_LEET_MAP = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "$": "s",
    "@": "a",
    "!": "i",
})

_BLOCKED_WORD_RE = re.compile(
    r"\b(?:"
    r"porn|porno|pornhub|pr0n|prn|xxx|xvideos|xnxx|xhamster|redtube|youporn|eporner|"
    r"spankbang|brazzers|chaturbate|stripchat|onlyfans|bokep|sebokep|kongbokep|bokepov|"
    r"hentai|rule34|nhentai|nsfw|nude|nudes|naked|erotic|boobs|pussy|dick|cock|blowjob|"
    r"handjob|milf|camgirl|sexvideo|sextape|sex|chut|chutya|chutiya|chudai|chodu|chod|"
    r"lund|lauda|randi|bhosdike|bsdk|madarchod|behenchod|gaand|gand|jhaat|mutthi|"
    r"miakhalifa|miakhila|sunnyleone|lanarhoades|rileyreid|danidaniels|johnnysins|"
    r"savita\s*bhabhi|ullu\s*web"
    r")\b",
    re.I,
)

_OBFUSCATED_RE = re.compile(
    r"(?:"
    r"(?:^|\s)pr@{1,3}(?:$|\s|[.,!?])|"
    r"(?:^|\s)chu[@*]{1,3}(?:$|\s|[.,!?])|"
    r"(?:^|\s)se[@*#x]x(?:$|\s|[.,!?])|"
    r"(?:^|\s)x[@*._-]{1,2}x(?:$|\s|[.,!?])|"
    r"\bp[._*@-]{1,2}o[._*@-]{1,2}r[._*@-]{1,2}n\b|"
    r"\bx[._*@-]{1,2}x[._*@-]{1,2}x\b|"
    r"\bm[\s._-]*i[\s._-]*a[\s._-]*k[\s._-]*h[\s._-]*(?:a[\s._-]*l[\s._-]*i[\s._-]*f[\s._-]*a|i[\s._-]*l[\s._-]*a)\b|"
    r"\bc[._-]*h[._-]*u[._-]*d[._-]*a[._-]*i\b|"
    r"\bc[._-]*h[._-]*u[._-]*t[._-]*i[._-]*y[._-]*a\b|"
    r"\bh[._-]*e[._-]*n[._-]*t[._-]*a[._-]*i\b|"
    r"\bb[._-]*o[._-]*k[._-]*e[._-]*p\b"
    r")",
    re.I,
)

_NSFW_URL_RE = re.compile(
    r"(?:^|[./_-])(?:pornhub|xvideos|xnxx|xhamster|redtube|youporn|eporner|spankbang|chaturbate|"
    r"onlyfans|stripchat|brazzers|bokep|beeg|tnaflix|hentai|rule34|nhentai|xvids|"
    r"sexvid|porn|xxx|adultfriendfinder|cam4|bongacams|livejasmin|nsfw)(?:$|[./_?-])",
    re.I,
)


def _normalize(text: str) -> str:
    return _ZW_RE.sub("", unicodedata.normalize("NFKC", text or "")).strip()


def is_blocked_query(text: str) -> bool:
    raw = _normalize(text)
    if not raw:
        return False
    if _OBFUSCATED_RE.search(raw) or _BLOCKED_WORD_RE.search(raw):
        return True
    leet = raw.lower().translate(_LEET_MAP)
    if _OBFUSCATED_RE.search(leet):
        return True
    cleaned = re.sub(r"[^a-z0-9\s]", " ", leet)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return bool(_BLOCKED_WORD_RE.search(cleaned))


def is_blocked_url(url: str) -> bool:
    if not url:
        return False
    return bool(_NSFW_URL_RE.search(_normalize(unquote(url))))


def is_clean_search_result(title: str, url: str, snippet: str) -> bool:
    if is_blocked_url(url):
        return False
    blob = f"{title or ''} {snippet or ''}"
    return not is_blocked_query(blob)
