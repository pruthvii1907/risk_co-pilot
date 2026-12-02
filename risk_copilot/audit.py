"""Append-only audit trail: every tool call, with a hash of its output, as JSON lines."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config


class AuditLog:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.LOG_DIR / "audit.jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.session = uuid.uuid4().hex[:8]
        self.entries: list[dict] = []

    def record(self, question: str, step: int, tool: str, args: dict, result: str, started: float) -> dict:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session": self.session, "question": question[:200], "step": step,
            "tool": tool, "args": args,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "result_sha256": hashlib.sha256(result.encode()).hexdigest()[:16],
            "result": result,
        }
        self.entries.append(entry)
        with open(self.path, "a") as fh:
            fh.write(json.dumps(entry) + "\n")
        return entry
