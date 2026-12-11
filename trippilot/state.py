"""Local JSON state: demo clock, pending actions, approvals, events, runs, chat sessions.

Bookings are stored separately (see bookings.py). Approvals are created only by server code.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

RIYADH = ZoneInfo("Asia/Riyadh")
CLOCK_START = datetime(2026, 12, 1, 10, 0, tzinfo=RIYADH)
CLOCK_CANCEL = datetime(2026, 12, 7, 15, 0, tzinfo=RIYADH)


def _default() -> dict:
    return {
        "clock": CLOCK_START.isoformat(),
        "pending": [],
        "approvals": [],
        "events": [],
        "runs": {},
        "sessions": {},
        "cancelled_flights": [],
        "flags": {},
    }


class State:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write(_default())

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            data = _default()
        for k, v in _default().items():
            data.setdefault(k, v)
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, self.path)

    def read(self) -> dict:
        with self._lock:
            return self._read()

    def mutate(self, fn):
        with self._lock:
            data = self._read()
            result = fn(data)
            self._write(data)
            return result

    # clock
    def now(self) -> datetime:
        return datetime.fromisoformat(self.read()["clock"])

    def set_now(self, dt: datetime) -> None:
        self.mutate(lambda d: d.__setitem__("clock", dt.isoformat()))

    # events: one per tool call. Never stores model reasoning or credentials.
    def add_event(self, run_id: str, tool: str, status: str, summary: str) -> dict:
        def fn(d):
            seq = 1 + sum(1 for e in d["events"] if e["run_id"] == run_id)
            ev = {
                "run_id": run_id, "sequence": seq, "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "demo_time": datetime.fromisoformat(d["clock"]).isoformat(timespec="minutes"),
                "tool": tool, "status": status, "summary": summary,
            }
            d["events"].append(ev)
            return ev
        return self.mutate(fn)

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        return [e for e in self.read()["events"] if e["run_id"] == run_id and e["sequence"] > after]

    def reset(self) -> None:
        with self._lock:
            self._write(_default())
