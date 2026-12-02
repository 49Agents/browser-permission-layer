"""Append-only JSONL audit log of every gate decision and approval: <home>/audit.jsonl."""
from __future__ import annotations
import json, os, threading, time
from pathlib import Path

from .jev import home


class AuditLog:
    _lock = threading.Lock()

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or os.environ.get("SIGNOFF_AUDIT") or home() / "audit.jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, event: str, data: dict):
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **data}
        with self._lock, open(self.path, "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def __bool__(self):
        return True
