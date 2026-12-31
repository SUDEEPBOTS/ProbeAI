from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

_FTS_TERM_RE = re.compile(r"[A-Za-z0-9_]{2,32}")


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = asyncio.Lock()
        self._has_fts5 = False
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS global_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                chat_type TEXT NOT NULL DEFAULT 'private',
                title TEXT NOT NULL DEFAULT '',
                last_seen_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS usage_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL DEFAULT 0,
                user_id INTEGER NOT NULL DEFAULT 0,
                tool TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                scope TEXT NOT NULL DEFAULT 'private',
                kind TEXT NOT NULL DEFAULT 'fact',
                content TEXT NOT NULL,
                provenance TEXT NOT NULL DEFAULT 'user_dm',
                created_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_memories_user ON memories (user_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS skills (
                owner_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                prompt_template TEXT NOT NULL,
                uses INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (owner_id, name)
            );

            CREATE TABLE IF NOT EXISTS monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                target TEXT NOT NULL,
                interval_sec INTEGER NOT NULL,
                last_state TEXT NOT NULL DEFAULT '',
                last_run_at INTEGER NOT NULL DEFAULT 0,
                next_run_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_monitors_due ON monitors (next_run_at);
            """
        )
        try:
            cur.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(mem_id UNINDEXED, user_id UNINDEXED, content)"
            )
            self._has_fts5 = True
            m_cnt = cur.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            f_cnt = cur.execute("SELECT COUNT(*) FROM memories_fts").fetchone()[0]
            if int(m_cnt) != int(f_cnt):
                cur.execute("DELETE FROM memories_fts")
                cur.execute("INSERT INTO memories_fts (mem_id, user_id, content) SELECT id, user_id, content FROM memories")
        except sqlite3.OperationalError:
            self._has_fts5 = False
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    async def get_state(self, key: str, default: str = "") -> str:
        async with self._lock:
            row = self._conn.execute("SELECT value FROM global_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    async def set_state(self, key: str, value: str) -> None:
        async with self._lock:
            self._conn.execute(
                "INSERT INTO global_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._conn.commit()

    async def upsert_chat(self, chat_id: int, chat_type: str, title: str) -> None:
        now = int(time.time())
        async with self._lock:
            self._conn.execute(
                "INSERT INTO chats (chat_id, chat_type, title, last_seen_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET chat_type=excluded.chat_type, title=excluded.title, last_seen_at=excluded.last_seen_at",
                (int(chat_id), chat_type[:24], title[:128], now),
            )
            self._conn.commit()

    async def log_tool(self, chat_id: int, user_id: int, tool: str) -> None:
        now = int(time.time())
        async with self._lock:
            self._conn.execute(
                "INSERT INTO usage_log (chat_id, user_id, tool, created_at) VALUES (?, ?, ?, ?)",
                (int(chat_id), int(user_id), tool[:48], now),
            )
            self._conn.commit()

    async def stats(self) -> dict:
        async with self._lock:
            chats = self._conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
            calls = self._conn.execute("SELECT COUNT(*) FROM usage_log").fetchone()[0]
            mems = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            sks = self._conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
            mons = self._conn.execute("SELECT COUNT(*) FROM monitors").fetchone()[0]
            return {
                "chats": int(chats),
                "tool_calls": int(calls),
                "memories": int(mems),
                "skills": int(sks),
                "monitors": int(mons),
                "fts5": self._has_fts5,
            }

    async def add_memory(
        self,
        user_id: int,
        content: str,
        *,
        kind: str = "fact",
        provenance: str = "user_dm",
        max_entries: int = 50,
        max_total_chars: int = 6000,
    ) -> Dict[str, Any]:
        clean = (content or "").strip()[:300]
        if not clean:
            return {"ok": False, "error": "Memory content cannot be empty."}
        safe_kind = kind if kind in {"profile", "fact", "note"} else "fact"
        safe_prov = provenance if provenance in {"user_dm", "tool"} else "user_dm"
        uid = int(user_id)
        now = int(time.time())
        async with self._lock:
            cnt, total = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(content)), 0) FROM memories WHERE user_id = ?",
                (uid,),
            ).fetchone()
            if int(cnt) >= max_entries:
                return {"ok": False, "error": f"Memory limit reached ({max_entries} items). Forget old notes first."}
            if int(total) + len(clean) > max_total_chars:
                return {"ok": False, "error": f"Memory storage full ({max_total_chars} chars). Forget old notes first."}
            cur = self._conn.execute(
                "INSERT INTO memories (user_id, scope, kind, content, provenance, created_at) VALUES (?, 'private', ?, ?, ?, ?)",
                (uid, safe_kind, clean, safe_prov, now),
            )
            mem_id = int(cur.lastrowid)
            if self._has_fts5:
                self._conn.execute(
                    "INSERT INTO memories_fts (mem_id, user_id, content) VALUES (?, ?, ?)",
                    (mem_id, uid, clean),
                )
            self._conn.commit()
            return {"ok": True, "id": mem_id, "kind": safe_kind, "content": clean}

    async def list_memories(self, user_id: int, *, limit: int = 20) -> List[Dict[str, Any]]:
        uid = int(user_id)
        lim = max(1, min(50, int(limit)))
        async with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, content, provenance, created_at FROM memories WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (uid, lim),
            ).fetchall()
            return [dict(r) for r in rows]

    async def core_profile_text(self, user_id: int, *, max_chars: int = 1200) -> str:
        uid = int(user_id)
        async with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, provenance, content FROM memories WHERE user_id = ? AND kind = 'profile' ORDER BY id ASC LIMIT 20",
                (uid,),
            ).fetchall()
            if not rows:
                rows = self._conn.execute(
                    "SELECT id, kind, provenance, content FROM memories WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 6",
                    (uid,),
                ).fetchall()
        parts: List[str] = []
        used = 0
        for r in rows:
            tag = f"{r['kind']}/{r['provenance']}"
            line = f"[#{r['id']} {tag}] {r['content']}"
            if used + len(line) + 1 > max_chars:
                break
            parts.append(line)
            used += len(line) + 1
        return "\n".join(parts)

    async def search_memories(self, user_id: int, query: str, *, limit: int = 8) -> List[Dict[str, Any]]:
        uid = int(user_id)
        lim = max(1, min(15, int(limit)))
        raw_q = (query or "").strip()
        if not raw_q:
            return await self.list_memories(uid, limit=lim)
        terms = _FTS_TERM_RE.findall(raw_q)
        async with self._lock:
            if self._has_fts5 and terms:
                fts_q = " OR ".join(f'"{t}"*' for t in terms[:6])
                try:
                    rows = self._conn.execute(
                        "SELECT m.id, m.kind, m.content, m.provenance, m.created_at "
                        "FROM memories_fts f JOIN memories m ON m.id = f.mem_id "
                        "WHERE f.user_id = ? AND m.user_id = ? AND memories_fts MATCH ? "
                        "ORDER BY rank LIMIT ?",
                        (uid, uid, fts_q, lim),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    pass
            needle = terms[0] if terms else raw_q[:40]
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = self._conn.execute(
                "SELECT id, kind, content, provenance, created_at FROM memories "
                "WHERE user_id = ? AND content LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT ?",
                (uid, f"%{escaped}%", lim),
            ).fetchall()
            return [dict(r) for r in rows]

    async def delete_memory(self, user_id: int, mem_id: int) -> bool:
        uid = int(user_id)
        mid = int(mem_id)
        async with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ? AND user_id = ?", (mid, uid))
            if self._has_fts5 and cur.rowcount:
                self._conn.execute("DELETE FROM memories_fts WHERE mem_id = ? AND user_id = ?", (mid, uid))
            self._conn.commit()
            return cur.rowcount > 0

    async def clear_user_memories(self, user_id: int) -> int:
        uid = int(user_id)
        async with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE user_id = ?", (uid,))
            if self._has_fts5 and cur.rowcount:
                self._conn.execute("DELETE FROM memories_fts WHERE user_id = ?", (uid,))
            self._conn.commit()
            return int(cur.rowcount)

    async def save_skill(
        self,
        owner_id: int,
        name: str,
        prompt_template: str,
        *,
        description: str = "",
        max_skills: int = 30,
    ) -> Dict[str, Any]:
        uid = int(owner_id)
        key = (name or "").strip().lower()
        tpl = (prompt_template or "").strip()[:1000]
        desc = (description or "").strip()[:120]
        now = int(time.time())
        async with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM skills WHERE owner_id = ? AND name = ?",
                (uid, key),
            ).fetchone()
            if not exists:
                cnt = self._conn.execute("SELECT COUNT(*) FROM skills WHERE owner_id = ?", (uid,)).fetchone()[0]
                if int(cnt) >= max_skills:
                    return {"ok": False, "error": f"Skill limit reached ({max_skills}). Delete an unused skill first."}
            self._conn.execute(
                "INSERT INTO skills (owner_id, name, description, prompt_template, uses, updated_at) "
                "VALUES (?, ?, ?, ?, 0, ?) "
                "ON CONFLICT(owner_id, name) DO UPDATE SET description=excluded.description, prompt_template=excluded.prompt_template, updated_at=excluded.updated_at",
                (uid, key, desc, tpl, now),
            )
            self._conn.commit()
            return {"ok": True, "name": key, "description": desc}

    async def get_skill(self, owner_id: int, name: str, *, increment: bool = False) -> Optional[Dict[str, Any]]:
        uid = int(owner_id)
        key = (name or "").strip().lower()
        async with self._lock:
            row = self._conn.execute(
                "SELECT name, description, prompt_template, uses, updated_at FROM skills WHERE owner_id = ? AND name = ?",
                (uid, key),
            ).fetchone()
            if not row:
                return None
            if increment:
                self._conn.execute(
                    "UPDATE skills SET uses = uses + 1 WHERE owner_id = ? AND name = ?",
                    (uid, key),
                )
                self._conn.commit()
            return dict(row)

    async def list_skills(self, owner_id: int) -> List[Dict[str, Any]]:
        uid = int(owner_id)
        async with self._lock:
            rows = self._conn.execute(
                "SELECT name, description, uses, updated_at FROM skills WHERE owner_id = ? ORDER BY uses DESC, name ASC LIMIT 30",
                (uid,),
            ).fetchall()
            return [dict(r) for r in rows]

    async def delete_skill(self, owner_id: int, name: str) -> bool:
        uid = int(owner_id)
        key = (name or "").strip().lower()
        async with self._lock:
            cur = self._conn.execute("DELETE FROM skills WHERE owner_id = ? AND name = ?", (uid, key))
            self._conn.commit()
            return cur.rowcount > 0

    async def add_monitor(
        self,
        owner_id: int,
        chat_id: int,
        kind: str,
        target: str,
        interval_sec: int,
        *,
        max_monitors: int = 10,
    ) -> Dict[str, Any]:
        uid = int(owner_id)
        cid = int(chat_id)
        now = int(time.time())
        clean_target = (target or "").strip()
        if not clean_target or len(clean_target) > 300:
            return {"ok": False, "error": "Monitor target URL/value must be between 1 and 300 characters."}
        if kind == "trending":
            parts = clean_target.split("|", 1)
            clean_target = f"{parts[0].strip().lower()}|{parts[1].strip().lower()}" if len(parts) > 1 else clean_target.lower()
        safe_iv = max(60, min(2_592_000, int(interval_sec)))
        async with self._lock:
            cnt = self._conn.execute("SELECT COUNT(*) FROM monitors WHERE owner_id = ?", (uid,)).fetchone()[0]
            if int(cnt) >= max_monitors:
                return {"ok": False, "error": f"Monitor limit reached ({max_monitors}). Remove one first."}
            dup = self._conn.execute(
                "SELECT id FROM monitors WHERE owner_id = ? AND kind = ? AND target = ?",
                (uid, kind, clean_target),
            ).fetchone()
            if dup:
                return {"ok": False, "error": f"Monitor already exists (ID #{dup['id']})."}
            next_run = now + (30 if kind in {"url", "inbox"} else safe_iv)
            cur = self._conn.execute(
                "INSERT INTO monitors (owner_id, chat_id, kind, target, interval_sec, last_state, last_run_at, next_run_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, '', 0, ?, ?)",
                (uid, cid, kind, clean_target, safe_iv, next_run, now),
            )
            self._conn.commit()
            return {"ok": True, "id": int(cur.lastrowid), "kind": kind, "target": clean_target, "interval_sec": safe_iv}

    async def list_monitors(self, owner_id: int) -> List[Dict[str, Any]]:
        uid = int(owner_id)
        async with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, kind, target, interval_sec, last_state, last_run_at, next_run_at FROM monitors WHERE owner_id = ? ORDER BY id ASC",
                (uid,),
            ).fetchall()
            return [dict(r) for r in rows]

    async def delete_monitor(self, owner_id: int, monitor_id: int) -> bool:
        uid = int(owner_id)
        mid = int(monitor_id)
        async with self._lock:
            cur = self._conn.execute("DELETE FROM monitors WHERE id = ? AND owner_id = ?", (mid, uid))
            self._conn.commit()
            return cur.rowcount > 0

    async def due_monitors(self, now_ts: Optional[int] = None, *, limit: int = 10) -> List[Dict[str, Any]]:
        now = int(now_ts if now_ts is not None else time.time())
        async with self._lock:
            rows = self._conn.execute(
                "SELECT id, owner_id, chat_id, kind, target, interval_sec, last_state, last_run_at FROM monitors WHERE next_run_at <= ? ORDER BY next_run_at ASC LIMIT ?",
                (now, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    async def update_monitor_state(self, monitor_id: int, last_state: str, interval_sec: int) -> None:
        now = int(time.time())
        safe_iv = max(60, min(2_592_000, int(interval_sec)))
        async with self._lock:
            self._conn.execute(
                "UPDATE monitors SET last_state = ?, last_run_at = ?, next_run_at = ? WHERE id = ?",
                (str(last_state)[:200], now, now + safe_iv, int(monitor_id)),
            )
            self._conn.commit()
