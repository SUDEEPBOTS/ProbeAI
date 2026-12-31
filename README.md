# ProbeAI

Research and developer Telegram AI agent with live tool-calling progress updates, Rich Message cards, collapsible sources, and SSRF-safe API diagnostics.

## Features

- **Live Tool-Calling Progress** — Streams step-by-step tool status (`Searching web`, `Checking news`, `Inspecting repo`, `Testing API`, `Running speed test`) by editing the same message in-place before finalizing into a Rich Message with collapsible sources and elapsed timer.
- **Web Search & News Check** — Free multi-engine web lookup (`SearXNG` optional, `ddgs` fallback), multi-source headline cross-checking, and readable page extraction.
- **GitHub Inspector** — Repository stats (stars, forks, issues, license, latest release), star-sorted search, and daily/weekly/monthly trending filters.
- **API Tester & Speed Diagnostics** — Safe `GET`/`HEAD` requests for everyone (`POST`/`PUT`/`PATCH`/`DELETE` restricted to `OWNER_IDS`/`STAFF_IDS` unless `ALLOW_PUBLIC_WRITES=1`), automatic secret/token/URL-query redaction, DNS timing, multi-probe RTT (min/avg/max ms), and throughput (KB/s).
- **SSRF & Redirect Protection** — DNS-pinned HTTP transport blocks loopback, private, link-local, site-local, metadata, non-HTTP schemes, URL credentials, HTTPS-to-HTTP downgrades, cross-origin credential leaks, and redirect hops to non-public IPs.
- **Modular Plugin Architecture** — Auto-discovers plugins under `probeai/plugins/` with SQLite WAL storage and optional compressed snapshot sync.

## Commands

| Command | Description |
| --- | --- |
| `/start` | Overview card & quick actions |
| `/ask <question>` | Ask with live multi-step tool calling |
| `/repo <owner/repo>` | Stars, forks, license, release & topics |
| `/trending [lang] [daily\|weekly\|monthly]` | Trending new repositories |
| `/api <METHOD> <url> [json]` | Inspect HTTP endpoints safely |
| `/speed <url>` | DNS + 3-probe latency & throughput report |
| `/aimem` / `/aiclear` | View or clear per-user conversation memory |
| `/id` / `/chatid` | Show user and chat IDs |
| `/stats` | Staff-only usage summary |

## Setup

```bash
cp .env.example .env
pip install -r requirements.txt
python -m probeai
```

Required environment variables:

- `BOT_TOKEN` — Telegram bot token
- `GROQ_API_KEY` — Groq API key for tool-calling reasoning
- `OWNER_IDS` — Comma-separated Telegram user IDs allowed to run write HTTP methods and admin commands

Optional:

- `GITHUB_TOKEN` — Raises GitHub API rate limits
- `SEARXNG_URL` — Self-hosted SearXNG base URL
- `STATE_SYNC_URL` / `STATE_SYNC_TOKEN` — Optional remote SQLite snapshot sync
