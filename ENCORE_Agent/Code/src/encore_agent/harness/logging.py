"""Structured local event log. File contents are never logged."""

import json
from datetime import datetime, timezone

from .permissions import ProjectAccess


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventLog:
    def __init__(self, access: ProjectAccess):
        self.access = access

    def record(self, event: str, **details) -> None:
        path = self.access.state_path("logs/events.jsonl")
        if path.exists() and path.stat().st_nlink > 1:
            raise ValueError("Refusing to append to a hard-linked log")
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": utc_now(), "event": event, **details}) + "\n")
