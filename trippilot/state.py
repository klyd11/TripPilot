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


class DynamoState(State):
    """Same interface as State, stored as one item in the kit's bookings table.

    Used on AgentCore Runtime, where local files do not last. Holds the demo clock, pending
    actions and approval records for one traveler. Every write is conditional on the version
    it read, so two requests at the same moment cannot both apply.
    """

    def __init__(self, traveler_id: str, table=None):
        from . import config
        self._table = table if table is not None else config.resource("dynamodb").Table(config.ssm_param("bookings-table"))
        self.key = f"STATE#{config.APP_TAG}#{traveler_id}"
        self._tag = config.APP_TAG + "-state"  # not "trippilot-gitex", so booking scans and Reset skip it
        self._lock = threading.RLock()

    def _get(self) -> tuple[dict, int]:
        it = self._table.get_item(Key={"booking_id": self.key}, ConsistentRead=True).get("Item")
        if not it:
            return _default(), 0
        data = json.loads(it["payload"])
        for k, v in _default().items():
            data.setdefault(k, v)
        return data, int(it.get("version", 0))

    def _put(self, data: dict, version: int) -> bool:
        from botocore.exceptions import ClientError
        data["events"] = data.get("events", [])[-100:]
        item = {"booking_id": self.key, "trip_id": "-", "traveler_id": "-", "type": "state", "status": "STATE",
                "demo_app": self._tag, "payload": json.dumps(data, ensure_ascii=False), "version": version + 1}
        kw = ({"ConditionExpression": "attribute_not_exists(booking_id)"} if version == 0 else
              {"ConditionExpression": "version = :v", "ExpressionAttributeValues": {":v": version}})
        try:
            self._table.put_item(Item=item, **kw)
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def read(self) -> dict:
        return self._get()[0]

    def _read(self) -> dict:
        return self._get()[0]

    def mutate(self, fn):
        with self._lock:
            for _ in range(8):
                data, version = self._get()
                result = fn(data)
                if self._put(data, version):
                    return result
            raise RuntimeError("The demo state is busy; try again.")

    def reset(self) -> None:
        """Restore the clock and clear pending actions and approvals. The generation number goes up,
        so the agent starts a fresh conversation after Reset."""
        def fn(d):
            gen = int(d.get("generation", 0)) + 1
            d.clear()
            d.update(_default())
            d["generation"] = gen
        self.mutate(fn)
