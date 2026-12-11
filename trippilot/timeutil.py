"""Time zones and flight time math. Flight times in the kit are local to each airport."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

AIRPORT_TZ = {
    "DXB": "Asia/Dubai", "AUH": "Asia/Dubai", "SHJ": "Asia/Dubai",
    "RUH": "Asia/Riyadh", "JED": "Asia/Riyadh", "DMM": "Asia/Riyadh",
    "DOH": "Asia/Qatar", "KWI": "Asia/Kuwait", "BAH": "Asia/Bahrain", "MCT": "Asia/Muscat",
    "LHR": "Europe/London", "LGW": "Europe/London", "CDG": "Europe/Paris",
    "FRA": "Europe/Berlin", "AMS": "Europe/Amsterdam", "MAD": "Europe/Madrid",
    "FCO": "Europe/Rome", "IST": "Europe/Istanbul",
    "SIN": "Asia/Singapore", "BOM": "Asia/Kolkata", "DEL": "Asia/Kolkata",
    "BLR": "Asia/Kolkata", "HKG": "Asia/Hong_Kong", "BKK": "Asia/Bangkok",
    "KUL": "Asia/Kuala_Lumpur", "CAI": "Africa/Cairo",
    "JFK": "America/New_York", "EWR": "America/New_York", "LAX": "America/Los_Angeles",
    "SFO": "America/Los_Angeles", "ORD": "America/Chicago", "YYZ": "America/Toronto",
}


class UnknownAirport(KeyError):
    pass


def tz_of(airport: str) -> ZoneInfo:
    try:
        return ZoneInfo(AIRPORT_TZ[airport.upper()])
    except KeyError as exc:
        raise UnknownAirport(f"No time zone known for airport {airport}") from exc


def parse_date(value: str | date) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"Date must be YYYY-MM-DD, got {value!r}") from exc


def operates_on(flight: dict, d: date) -> bool:
    return str(d.isoweekday()) in str(flight["days"])


def flight_times(flight: dict, d: date) -> tuple[datetime, datetime]:
    """Return (departure, arrival) as timezone-aware datetimes for a flight leaving on date d."""
    dep = datetime.combine(d, time.fromisoformat(flight["depart_time"]), tzinfo=tz_of(flight["origin"]))
    arr_date = d + timedelta(days=int(flight.get("arrive_day_offset", 0)))
    arr = datetime.combine(arr_date, time.fromisoformat(flight["arrive_time"]), tzinfo=tz_of(flight["destination"]))
    return dep, arr


def local_dt(d: str | date, hhmm: str, tzname: str) -> datetime:
    return datetime.combine(parse_date(d), time.fromisoformat(hhmm), tzinfo=ZoneInfo(tzname))


def hm(minutes: int) -> str:
    sign = "-" if minutes < 0 else ""
    m = abs(int(minutes))
    return f"{sign}{m // 60} h {m % 60:02d} min"
