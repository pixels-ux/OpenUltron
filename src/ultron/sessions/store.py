"""SQLite conversation history: save exchanges, search past chats and read threads.

Used by the chat endpoints to remember what was said, and by the history tools
so the user can search past conversations, read today's thread back and forget
things they asked to forget.
"""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir


def _default_db() -> Path:
    return get_config_dir() / "conversations.db"


def _like(text: str) -> str:
    escape = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escape}%"


def _snippet(text: str, query: str = "", width: int = 220) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= width:
        return clean
    if query:
        at = clean.lower().find(query.lower())
        if at > width // 3:
            start = max(0, at - width // 3)
            return "..." + clean[start : start + width] + "..."
    return clean[:width] + "..."


class ConversationStore:
    """Persistent chat history with keyword search and daily thread recap."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._path = Path(db_path) if db_path else _default_db()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                ts REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, ts);
            CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def record_exchange(
        self,
        conversation_id: str,
        user_text: str,
        assistant_text: str,
        *,
        ts: float | None = None,
    ) -> str:
        """Save one user/assistant turn. Returns the conversation id."""
        user = str(user_text or "").strip()[:20000]
        assistant = str(assistant_text or "").strip()[:20000]
        if not user or not assistant:
            raise ValueError("Both user and assistant text are needed.")
        conv = str(conversation_id or "").strip()[:100] or uuid.uuid4().hex[:12]
        now = float(ts if ts is not None else time.time())
        last = self._conn.execute(
            "SELECT MAX(ts) FROM messages WHERE conversation_id = ?", (conv,)
        ).fetchone()[0]
        if last is not None and now <= last:
            now = last + 0.001
        row = self._conn.execute(
            "SELECT id FROM conversations WHERE id = ?", (conv,)
        ).fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                (conv, user[:80], now, now),
            )
        else:
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conv)
            )
        self._conn.executemany(
            "INSERT INTO messages (conversation_id, role, content, ts) VALUES (?,?,?,?)",
            [
                (conv, "user", user, now),
                (conv, "assistant", assistant, now + 0.001),
            ],
        )
        self._conn.commit()
        return conv

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT c.id, c.title, c.created_at, c.updated_at, COUNT(m.id) AS message_count"
            " FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id"
            " GROUP BY c.id ORDER BY c.updated_at DESC LIMIT ?",
            (max(1, min(int(limit or 20), 200)),),
        ).fetchall()
        return [dict(row) for row in rows]

    def get(self, conversation_id: str, limit: int = 200) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
            (str(conversation_id),),
        ).fetchone()
        if row is None:
            return None
        conv = dict(row)
        limit_n = max(1, min(int(limit or 200), 1000))
        rows = self._conn.execute(
            "SELECT role, content, ts FROM ("
            " SELECT id, role, content, ts FROM messages"
            " WHERE conversation_id = ? ORDER BY ts DESC, id DESC LIMIT ?"
            ") ORDER BY ts, id",
            (conv["id"], limit_n),
        ).fetchall()
        conv["messages"] = [dict(r) for r in rows]
        return conv

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        text = str(query or "").strip()
        if not text:
            raise ValueError("A search query is needed.")
        rows = self._conn.execute(
            "SELECT conversation_id, role, content, ts FROM messages"
            " WHERE content LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT ?",
            (_like(text), max(1, min(int(limit or 10), 50))),
        ).fetchall()
        return [
            {
                "conversation_id": row["conversation_id"],
                "role": row["role"],
                "snippet": _snippet(row["content"], text),
                "ts": row["ts"],
            }
            for row in rows
        ]

    def today_thread(
        self, day: str | None = None, limit: int = 60
    ) -> list[dict[str, Any]]:
        """Messages for one local day (YYYY-MM-DD), oldest first."""
        target = str(day or date.today().isoformat()).strip()
        try:
            start = datetime.strptime(target, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("day must be YYYY-MM-DD.") from exc
        start_ts = start.timestamp()
        end_ts = (start + timedelta(days=1)).timestamp()
        rows = self._conn.execute(
            "SELECT conversation_id, role, content, ts FROM messages"
            " WHERE ts >= ? AND ts < ? ORDER BY ts DESC, id DESC LIMIT ?",
            (start_ts, end_ts, max(1, min(int(limit or 60), 300))),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def forget(self, *, query: str = "", conversation_id: str = "") -> int:
        """Delete matching messages or a whole conversation. Returns the count."""
        conv = str(conversation_id or "").strip()
        text = str(query or "").strip()
        if conv:
            count = self._conn.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (conv,)
            ).fetchone()[0]
            self._conn.execute(
                "DELETE FROM messages WHERE conversation_id = ?", (conv,)
            )
            self._conn.execute("DELETE FROM conversations WHERE id = ?", (conv,))
            self._conn.commit()
            return int(count)
        if not text:
            raise ValueError("Say what to forget: a search phrase or conversation id.")
        cur = self._conn.execute(
            "DELETE FROM messages WHERE content LIKE ? ESCAPE '\\'", (_like(text),)
        )
        self._conn.execute(
            "DELETE FROM conversations WHERE NOT EXISTS"
            " (SELECT 1 FROM messages WHERE conversation_id = conversations.id)"
        )
        self._conn.commit()
        return int(cur.rowcount)


SessionStore = ConversationStore

__all__ = ["ConversationStore", "SessionStore"]
