"""Reading list and goals: papers Jeremiah has read and things he intends to achieve.

Entries are written only through the admin-protected API (see server.py) and
read by the public site and by the Twin's retrieval. In production they live
in Redis as one JSON document, so every write is a single SET; locally they
live in a JSON file. The backend follows KNOWLEDGE_STORE_BACKEND unless
JOURNAL_STORE_BACKEND says otherwise.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent
MAX_ENTRIES = 500

PAPER_STATUSES = ("read", "reading", "to_read")
GOAL_STATUSES = ("planned", "in_progress", "achieved")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_entry_id() -> str:
    return secrets.token_hex(6)


class JournalStore(ABC):
    @abstractmethod
    def load(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def save(self, entries: list[dict[str, Any]]) -> None: ...


def _parse(data: str | None) -> list[dict[str, Any]]:
    if not data:
        return []
    value = json.loads(data)
    entries = value.get("entries") if isinstance(value, dict) else value
    if not isinstance(entries, list):
        raise ValueError("Journal data is not a list of entries")
    return [e for e in entries if isinstance(e, dict) and e.get("id")]


def _dump(entries: list[dict[str, Any]]) -> str:
    return json.dumps({"version": 1, "entries": entries}, ensure_ascii=False)


class LocalJournalStore(JournalStore):
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def load(self) -> list[dict[str, Any]]:
        try:
            return _parse(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []

    def save(self, entries: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Write a temporary file and swap it in, so a crash never leaves
        # half a file behind.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".journal-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(_dump(entries))
        os.replace(tmp, self.path)


class RedisJournalStore(JournalStore):
    KEY = "digital-twin:journal:entries"

    def __init__(self, redis_url: str | None = None, redis_client=None) -> None:
        if redis_client is None:
            if not redis_url:
                raise ValueError("Redis URL is required")
            import redis

            redis_client = redis.Redis.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=5,
            )
        self.client = redis_client

    def load(self) -> list[dict[str, Any]]:
        return _parse(self.client.get(self.KEY))

    def save(self, entries: list[dict[str, Any]]) -> None:
        self.client.set(self.KEY, _dump(entries))


def create_journal_store() -> JournalStore:
    backend = (
        os.getenv("JOURNAL_STORE_BACKEND")
        or os.getenv("KNOWLEDGE_STORE_BACKEND", "local")
    ).strip().lower()

    if backend == "redis":
        return RedisJournalStore(redis_url=os.getenv("REDIS_URL", ""))

    return LocalJournalStore(
        os.getenv("JOURNAL_FILE", str(BACKEND_DIR.parent / "memory" / "journal.json"))
    )


def ordered(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Papers newest first; goals in progress first, then planned, then achieved."""
    papers = [e for e in entries if e.get("kind") == "paper"]
    goals = [e for e in entries if e.get("kind") == "goal"]
    papers.sort(key=lambda e: (e.get("date") or "", e.get("created_at") or ""), reverse=True)
    rank = {"in_progress": 0, "planned": 1, "achieved": 2}
    goals.sort(key=lambda e: (rank.get(e.get("status"), 3), e.get("date") or "9999", e.get("created_at") or ""))
    return {"papers": papers, "goals": goals}


STATUS_TEXT = {
    "read": "read", "reading": "currently reading", "to_read": "on the reading list, not read yet",
    "planned": "planned", "in_progress": "in progress", "achieved": "achieved",
}


def evidence_text(entries: list[dict[str, Any]]) -> str:
    """Plain text of every entry for the Twin's evidence, one line each."""
    groups = ordered(entries)
    lines: list[str] = []
    for e in groups["papers"]:
        parts = [f"Paper ({STATUS_TEXT.get(e.get('status'), e.get('status'))}"
                 + (f", {e['date']}" if e.get("date") else "") + f"): {e.get('title')}"]
        if e.get("authors") or e.get("year"):
            parts.append(f"by {e.get('authors') or 'unknown authors'}" + (f" ({e['year']})" if e.get("year") else ""))
        if e.get("note"):
            parts.append(f"Jeremiah's takeaway: {e['note']}")
        if e.get("url"):
            parts.append(f"Link: {e['url']}")
        if e.get("tags"):
            parts.append("Tags: " + ", ".join(e["tags"]))
        lines.append(". ".join(parts))
    for e in groups["goals"]:
        parts = [f"Goal ({STATUS_TEXT.get(e.get('status'), e.get('status'))}"
                 + (f", target {e['date']}" if e.get("date") else "") + f"): {e.get('title')}"]
        if e.get("note"):
            parts.append(f"Why and how: {e['note']}")
        if e.get("url"):
            parts.append(f"Link: {e['url']}")
        if e.get("tags"):
            parts.append("Tags: " + ", ".join(e["tags"]))
        lines.append(". ".join(parts))
    return "\n".join(lines)
