"""What was downloaded before, and how to reach private chats again."""

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from telethon import utils


class History:
    def __init__(self, path: Path):
        self._db = sqlite3.connect(path, timeout=15, isolation_level=None)
        self._db.executescript("""
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            CREATE TABLE IF NOT EXISTS files (key TEXT PRIMARY KEY, path TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS chats (id INTEGER PRIMARY KEY, access_hash INTEGER);
        """)

    def add_file(self, key: str, path: Path) -> None:
        self._db.execute("INSERT OR REPLACE INTO files VALUES (?, ?)", (key, str(path)))

    def path_of(self, key: str) -> Path | None:
        """Where the file was saved. The user may have moved or deleted it since."""
        row = self._db.execute("SELECT path FROM files WHERE key = ?", (key,)).fetchone()
        return Path(row[0]) if row else None

    def add_chats(self, chats: Iterable[Any]) -> None:
        """Telegram wants this number, not just the id, to open a private chat."""
        self._db.executemany(
            "INSERT OR REPLACE INTO chats VALUES (?, ?)",
            [(utils.get_peer_id(chat), getattr(chat, "access_hash", None)) for chat in chats],
        )

    def access_hash(self, chat_id: int) -> int | None:
        row = self._db.execute("SELECT access_hash FROM chats WHERE id = ?", (chat_id,)).fetchone()
        return row[0] if row else None
