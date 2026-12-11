"""Request journal: an append-only record of everything the mock saw.

Every request is journaled — matched, unmatched (404), error-injected and
dropped alike — because contract tests often need to prove a call did
*not* happen. A dropped connection is recorded with ``status: 0`` and
``dropped: true`` since no HTTP status was ever sent.

The journal can be persisted to a JSON file (a JSON array of entries) so
the ``verify`` and ``journal`` CLI commands can inspect a past run.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class JournalEntry:
    method: str
    path: str
    query: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    json_body: Any = None
    timestamp: str = field(default_factory=_now_iso)
    matched_route: str | None = None
    path_params: dict[str, str] = field(default_factory=dict)
    status: int = 0
    dropped: bool = False
    delay_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "path": self.path,
            "query": dict(self.query),
            "headers": dict(self.headers),
            "body": self.body,
            "json_body": self.json_body,
            "timestamp": self.timestamp,
            "matched_route": self.matched_route,
            "path_params": dict(self.path_params),
            "status": self.status,
            "dropped": self.dropped,
            "delay_ms": self.delay_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JournalEntry":
        return cls(
            method=str(data.get("method", "")),
            path=str(data.get("path", "")),
            query=dict(data.get("query") or {}),
            headers=dict(data.get("headers") or {}),
            body=str(data.get("body") or ""),
            json_body=data.get("json_body"),
            timestamp=str(data.get("timestamp") or _now_iso()),
            matched_route=data.get("matched_route"),
            path_params=dict(data.get("path_params") or {}),
            status=int(data.get("status") or 0),
            dropped=bool(data.get("dropped")),
            delay_ms=float(data.get("delay_ms") or 0.0),
        )


class Journal:
    """Thread-safe in-memory journal with optional JSON-file persistence."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._entries: list[JournalEntry] = []
        self._lock = threading.Lock()
        self.path = Path(path) if path else None

    def record(self, entry: JournalEntry) -> JournalEntry:
        with self._lock:
            self._entries.append(entry)
            if self.path is not None:
                self._flush_locked()
        return entry

    def _flush_locked(self) -> None:
        # Rewrite the whole file: journals in a lab are small, and a full
        # rewrite keeps the file valid JSON after every single request.
        assert self.path is not None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps([e.to_dict() for e in self._entries], indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    @property
    def entries(self) -> list[JournalEntry]:
        with self._lock:
            return list(self._entries)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            if self.path is not None:
                self._flush_locked()

    def for_route(self, route_id: str) -> list[JournalEntry]:
        return [e for e in self.entries if e.matched_route == route_id]

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps([e.to_dict() for e in self.entries], indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Journal":
        journal = cls()
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):  # tolerate {"entries": [...]}
            data = data.get("entries", [])
        journal._entries = [JournalEntry.from_dict(d) for d in data]
        return journal
