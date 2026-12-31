from __future__ import annotations

import re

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
    r"(?:^|\s)pr[@*#]{1,3}(?:$|\s|[.,!?])|"
    r"(?:^|\s)chu[@*#]{1,3}(?:$|\s|[.,!?])|"
    r"(?:^|\s)se[@*#x]x(?:$|\s|[.,!?])|"
    r"(?:^|\s)x[@*#._-]{1,2}x(?:$|\s|[.,!?])|"
    r"p[\s._*@-]{0,2}o[\s._*@-]{0,2}r[\s._*@-]{0,2}n|"
    r"x[\s._*@-]{1,2}x[\s._*@-]{1,2}x|"
    r"m[\s._-]*i[\s._-]*a[\s._-]*k[\s._-]*h[\s._-]*(?:a[\s._-]*l[\s._-]*i[\s._-]*f[\s._-]*a|i[\s._-]*l[\s._-]*a)|"
    r"c[\s._-]*h[\s._-]*u[\s._-]*d[\s._-]*a[\s._-]*i|"
    r"c[\s._-]*h[\s._-]*u[\s._-]*t[\s._-]*i[\s._-]*y[\s._-]*a|"
    r"h[\s._-]*e[\s._-]*n[\s._-]*t[\s._-]*a[\s._-]*i|"
    r"b[\s._-]*o[\s._-]*k[\s._-]*e[\s._-]*p"
    r")",
    re.I,
)

_NSFW_URL_RE = re.compile(
    r"(?:pornhub|xvideos|xnxx|xhamster|redtube|youporn|eporner|spankbang|chaturbate|"
    r"onlyfans|stripchat|brazzers|bokep|beeg|tnaflix|hentai|rule34|nhentai|xvids|"
    r"sexvid|porn|xxx|adultfriendfinder|cam4|bongacams|livejasmin|fap|nsfw)",
    re.I,
)


def is_blocked_query(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if _OBFUSCATED_RE.search(raw):
        return True
    if _BLOCKED_WORD_RE.search(raw):
        return True
    normalized = raw.lower().translate(_LEET_MAP)
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if _BLOCKED_WORD_RE.search(normalized):
        return True
    return False


def is_blocked_url(url: str) -> bool:
    return bool(url and _NSFW_URL_RE.search(url))


def is_clean_search_result(title: str, url: str, snippet: str) -> bool:
    if is_blocked_url(url):
        return False
    blob = f"{title or ''} {snippet or ''}"
    return not is_blocked_query(blob)
