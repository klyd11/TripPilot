"""Booking storage. DynamoDB (kit bookings table) by default, in-memory for tests.

A booking is a dict with at least: booking_id, trip_id, traveler_id, type, status.
Everything the demo creates carries demo_app=APP_TAG so Reset removes only our own items.
"""
from __future__ import annotations

import copy
import json
import threading

from . import config


class MemoryBookings:
    def __init__(self):
        self._items: dict[str, dict] = {}
        self._lock = threading.RLock()

    def put(self, b: dict) -> None:
        with self._lock:
            self._items[b["booking_id"]] = copy.deepcopy(b)

    def transition(self, booking_id: str, expected_status: str, b: dict) -> bool:
        """Write b only if the stored booking still has expected_status (compare-and-set)."""
        with self._lock:
            cur = self._items.get(booking_id)
            if not cur or cur["status"] != expected_status:
                return False
            self._items[booking_id] = copy.deepcopy(b)
            return True

    def get(self, booking_id: str) -> dict | None:
        with self._lock:
            b = self._items.get(booking_id)
            return copy.deepcopy(b) if b else None

    def list_for(self, traveler_id: str) -> list[dict]:
        with self._lock:
            return [copy.deepcopy(b) for b in self._items.values() if b["traveler_id"] == traveler_id]

    def delete_demo(self) -> int:
        with self._lock:
            ids = [k for k, b in self._items.items() if b.get("demo_app") == config.APP_TAG]
            for k in ids:
                del self._items[k]
            return len(ids)


class DynamoBookings:
    """Stores each booking as top-level keys for filtering plus a JSON payload with the full record."""

    def __init__(self):
        self._table = config.resource("dynamodb").Table(config.ssm_param("bookings-table"))

    @staticmethod
    def _item(b: dict) -> dict:
        return {
            "booking_id": b["booking_id"], "trip_id": b["trip_id"], "traveler_id": b["traveler_id"],
            "type": b["type"], "status": b["status"], "demo_app": b.get("demo_app", config.APP_TAG),
            "payload": json.dumps(b, ensure_ascii=False),
        }

    def put(self, b: dict) -> None:
        self._table.put_item(Item=self._item(b))

    def transition(self, booking_id: str, expected_status: str, b: dict) -> bool:
        """Conditional write, so two requests at the same moment cannot both change the booking."""
        try:
            self._table.put_item(Item=self._item(b), ConditionExpression="#s = :e",
                                 ExpressionAttributeNames={"#s": "status"},
                                 ExpressionAttributeValues={":e": expected_status})
            return True
        except self._table.meta.client.exceptions.ConditionalCheckFailedException:
            return False

    def get(self, booking_id: str) -> dict | None:
        r = self._table.get_item(Key={"booking_id": booking_id}, ConsistentRead=True).get("Item")
        return json.loads(r["payload"]) if r and "payload" in r else None

    def _scan_demo(self) -> list[dict]:
        out, kwargs = [], {"FilterExpression": "demo_app = :a", "ExpressionAttributeValues": {":a": config.APP_TAG},
                           "ConsistentRead": True}
        while True:
            r = self._table.scan(**kwargs)
            out += r.get("Items", [])
            if "LastEvaluatedKey" not in r:
                return out
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def list_for(self, traveler_id: str) -> list[dict]:
        return [json.loads(i["payload"]) for i in self._scan_demo() if i["traveler_id"] == traveler_id]

    def delete_demo(self) -> int:
        items = self._scan_demo()
        for i in items:
            self._table.delete_item(Key={"booking_id": i["booking_id"]})
        return len(items)


def make_backend(name: str | None = None):
    import os
    name = name or os.getenv("TRIPPILOT_BOOKINGS_BACKEND", "dynamodb")
    return MemoryBookings() if name == "memory" else DynamoBookings()
