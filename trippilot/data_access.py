"""Read-only access to the kit's DynamoDB tables (flights, hotels, travelers)."""
from __future__ import annotations

from decimal import Decimal

from . import config


def plain(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


class KitData:
    """Reads tables named in SSM. Never writes. Results are cached for the process."""

    def __init__(self):
        self._db = config.resource("dynamodb")
        self._cache: dict = {}

    def _table(self, key: str):
        return self._db.Table(config.ssm_param(key))

    def _scan(self, param: str) -> list[dict]:
        if param in self._cache:
            return self._cache[param]
        t = self._table(param)
        items, kwargs = [], {}
        while True:
            r = t.scan(**kwargs)
            items += r.get("Items", [])
            if "LastEvaluatedKey" not in r:
                break
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        self._cache[param] = [plain(i) for i in items]
        return self._cache[param]

    def traveler(self, traveler_id: str) -> dict | None:
        return next((t for t in self._scan("travelers-table") if t["traveler_id"] == traveler_id), None)

    def flight(self, flight_id: str) -> dict | None:
        return next((f for f in self._scan("flights-table") if f["flight_id"] == flight_id), None)

    def flights_between(self, origin: str, destination: str) -> list[dict]:
        o, d = origin.upper(), destination.upper()
        return [f for f in self._scan("flights-table") if f["origin"] == o and f["destination"] == d]

    def hotels_in_city(self, city_code: str) -> list[dict]:
        c = city_code.upper()
        return sorted((h for h in self._scan("hotels-table") if h["city_code"] == c), key=lambda h: h["hotel_id"])

    def hotel(self, hotel_id: str) -> dict | None:
        return next((h for h in self._scan("hotels-table") if h["hotel_id"] == hotel_id), None)
