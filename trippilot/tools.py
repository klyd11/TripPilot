"""Tool logic as plain functions. The same code runs locally, in tests and in Lambda.

Every function takes a Ctx first. The traveler id comes from the Ctx (set by the server),
never from the model. Totals, conversions, refunds, deadlines and policy checks are
computed here; the model only repeats results.
"""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache, wraps

from . import approvals, config
from .data_access import KitData
from .money import D, convert, fmt, num, q, sum_by_currency, total_key
from .state import State
from .timeutil import flight_times, hm, local_dt, operates_on, parse_date


class ToolError(Exception):
    """A tool refused or failed in a way the agent should report plainly."""


@dataclass
class Ctx:
    data: KitData
    state: State
    bookings: object
    traveler_id: str
    run_id: str | None = None
    readonly: bool = False  # set by the server when an approval phrase arrives with nothing pending

    def now(self) -> datetime:
        return self.state.now()


ACTIVE = ("HELD", "CONFIRMED")
BOOKED = ("CONFIRMED", "AIRLINE_CANCELLED")
_WRITE_LOCK = threading.RLock()


def _serialized(fn):
    """Run write tools one at a time in this process. Conditional writes protect across processes."""
    @wraps(fn)
    def inner(*args, **kwargs):
        with _WRITE_LOCK:
            return fn(*args, **kwargs)
    return inner


def _guard_readonly(ctx: "Ctx") -> None:
    if ctx.readonly:
        raise ToolError("Nothing is waiting for approval, so nothing was held, booked or changed. "
                        "Tell the traveler the current state and ask what they want to change.")


def _set_status(ctx: "Ctx", b: dict, expected: str, **changes) -> bool:
    """Conditional write: succeeds only if the stored booking still has the expected status."""
    return ctx.bookings.transition(b["booking_id"], expected, {**b, **changes})


@lru_cache(maxsize=1)
def event_data() -> dict:
    return json.loads((config.DATA_DIR / "gitex.json").read_text("utf-8"))


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def _traveler(ctx: Ctx) -> dict:
    t = ctx.data.traveler(ctx.traveler_id)
    if not t:
        raise ToolError(f"Traveler {ctx.traveler_id} not found")
    return t


def _mine(ctx: Ctx) -> list[dict]:
    return ctx.bookings.list_for(ctx.traveler_id)


def _booking(ctx: Ctx, booking_id: str) -> dict:
    b = ctx.bookings.get(booking_id)
    if not b or b["traveler_id"] != ctx.traveler_id:
        raise ToolError(f"Booking {booking_id} not found")  # same message for other travelers' bookings
    return b


def _trip_bookings(ctx: Ctx, trip_id: str) -> list[dict]:
    bs = [b for b in _mine(ctx) if b["trip_id"] == trip_id]
    if not bs:
        raise ToolError(f"Trip {trip_id} not found")
    return sorted(bs, key=lambda b: (b["type"] != "flight", b.get("date") or b.get("check_in") or "", b["booking_id"]))


def _latest_trip_id(ctx: Ctx) -> str | None:
    bs = [b for b in _mine(ctx) if b["status"] != "RELEASED"]
    return max(bs, key=lambda b: b["created_at"])["trip_id"] if bs else None


def _save(ctx: Ctx, b: dict) -> None:
    ctx.bookings.put(b)


# ---------------------------------------------------------------- flights

def _cabin_allowed(traveler: dict, flight: dict, cabin: str) -> tuple[bool, str]:
    policy = traveler["cabin_policy"]
    if cabin == "economy":
        return True, "Economy is allowed."
    if policy == "business_over_6h" and flight["duration_min"] > 360:
        return True, "Business is allowed on flights over 6 hours."
    return False, "Business is not allowed by this traveler's policy and would need manager approval."


def _flight_view(f: dict, d: date, cabin: str) -> dict:
    dep, arr = flight_times(f, d)
    c = f["cabins"][cabin]
    return {
        "flight_id": f["flight_id"], "flight_number": f["flight_number"], "airline": f["airline"],
        "origin": f["origin"], "destination": f["destination"], "date": d.isoformat(), "cabin": cabin,
        "depart_at": dep.isoformat(), "arrive_at": arr.isoformat(),
        "depart_local": dep.strftime("%H:%M"), "arrive_local": arr.strftime("%H:%M"),
        "arrive_date": arr.date().isoformat(), "duration_min": f["duration_min"], "stops": f["stops"],
        "currency": f["currency"], "fare": num(c["fare"]), "seats_left": c["seats"],
        "refundable": bool(c["refundable"]), "change_fee": num(c["change_fee"]),
        "baggage_kg": f.get("baggage_kg", {}).get(cabin),
    }


def _cancelled_key(flight_id: str, d: str) -> str:
    return f"{flight_id}|{d}"


def _find_flights(ctx: Ctx, origin: str, destination: str, d: date, cabin: str = "economy") -> tuple[list[dict], dict]:
    now = ctx.now()
    cancelled = set(ctx.state.read()["cancelled_flights"])
    traveler = _traveler(ctx)
    out, excluded = [], {"not_operating": 0, "sold_out": 0, "already_departed": 0, "airline_cancelled": 0}
    for f in ctx.data.flights_between(origin, destination):
        if cabin not in f["cabins"]:
            continue
        if not operates_on(f, d):
            excluded["not_operating"] += 1
            continue
        if _cancelled_key(f["flight_id"], d.isoformat()) in cancelled:
            excluded["airline_cancelled"] += 1
            continue
        v = _flight_view(f, d, cabin)
        if datetime.fromisoformat(v["depart_at"]) <= now:
            excluded["already_departed"] += 1
            continue
        if v["seats_left"] <= 0:
            excluded["sold_out"] += 1
            continue
        ok, why = _cabin_allowed(traveler, f, cabin)
        v["in_policy"], v["policy_note"] = ok, why
        out.append(v)
    out.sort(key=lambda v: v["depart_at"])
    return out, excluded


def search_flights(ctx: Ctx, origin: str, destination: str, date: str, cabin: str = "economy") -> dict:
    d = parse_date(date)
    flights, excluded = _find_flights(ctx, origin, destination, d, cabin.lower())
    names = ", ".join(f"{v['flight_number']} {v['depart_local']}" for v in flights) or "none"
    return {"flights": flights, "excluded": excluded,
            "summary": f"Searched {origin.upper()} to {destination.upper()} on {d}: {len(flights)} flight(s) ({names})"}


def _require_flight(ctx: Ctx, flight_id: str, d: str, cabin: str = "economy", route: tuple[str, str] | None = None) -> dict:
    f = ctx.data.flight(flight_id)
    if not f:
        raise ToolError(f"Flight {flight_id} not found")
    if route and (f["origin"], f["destination"]) != route:
        raise ToolError("A rebooking must keep the same origin and destination.")
    dd = parse_date(d)
    flights, _ = _find_flights(ctx, f["origin"], f["destination"], dd, cabin)
    v = next((x for x in flights if x["flight_id"] == flight_id), None)
    if not v:
        raise ToolError(f"{f['flight_number']} on {dd} is not available (not operating, sold out, departed or cancelled).")
    return v


def check_arrival(ctx: Ctx, flight_id: str, date: str, meeting_time: str | None = None) -> dict:
    """Arrival time vs meeting. meeting_time is 'YYYY-MM-DDTHH:MM' or 'HH:MM' (Dubai time); default is the sample meeting."""
    f = ctx.data.flight(flight_id)
    if not f:
        raise ToolError(f"Flight {flight_id} not found")
    ev = event_data()
    m = ev["meeting"]
    tzname = m["timezone"]
    if not meeting_time:
        meeting = local_dt(m["date"], m["time"], tzname)
    elif "T" in meeting_time:
        dpart, tpart = meeting_time.split("T", 1)
        meeting = local_dt(dpart, tpart[:5], tzname)
    else:
        meeting = local_dt(m["date"], meeting_time[:5], tzname)
    dep, arr = flight_times(f, parse_date(date))
    minutes = int((meeting - arr).total_seconds() // 60)
    need = ev["min_buffer_minutes"]
    ok = minutes >= need
    return {
        "flight_id": flight_id, "flight_number": f["flight_number"], "date": date,
        "arrival_local": arr.strftime("%Y-%m-%d %H:%M"), "arrival_timezone": str(arr.tzinfo),
        "meeting_local": meeting.strftime("%Y-%m-%d %H:%M"), "minutes_before_meeting": minutes,
        "time_before_meeting": hm(minutes), "makes_meeting": ok, "required_minutes": need,
        "assumption": ev["buffer_note"],
        "summary": (f"{f['flight_number']} on {date} lands {arr.strftime('%H:%M')}, "
                    f"{hm(minutes)} before the meeting: {'makes it' if ok else 'misses it (needs 2 h buffer)'}"),
    }


# ---------------------------------------------------------------- profile, event, currency, policy

def get_traveler_profile(ctx: Ctx) -> dict:
    t = _traveler(ctx)
    return {**t, "summary": (f"Read profile of {t['name']}: {t['cabin_policy']} policy, "
                             f"hotel cap {t['preferred_currency']} {t['hotel_cap_per_night']} per night")}


def get_event_info(ctx: Ctx) -> dict:
    ev = {k: v for k, v in event_data().items() if k not in ("sample_stands", "simulated_airline_status")}
    ev["summary"] = "Read GITEX dates and venues and the sample meeting (8 Dec 14:00 Dubai, sample data)"
    return ev


def convert_currency(ctx: Ctx, amount: float, from_currency: str, to_currency: str) -> dict:
    r = convert(amount, from_currency, to_currency)
    return {"amount": num(amount), "from": from_currency.upper(), "to": to_currency.upper(), "converted": num(r),
            "indicative": True,
            "summary": f"Converted {fmt(amount, from_currency.upper())} to {fmt(r, to_currency.upper())} (indicative)"}


def lookup_policy(ctx: Ctx, query: str) -> dict:
    """Retrieve policy excerpts from the TripPilot Knowledge Base."""
    kb = config.ssm_param("knowledge-base-id")
    r = config.client("bedrock-agent-runtime").retrieve(
        knowledgeBaseId=kb, retrievalQuery={"text": query[:900]},
        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 3}})
    ex = [{"score": round(x.get("score", 0), 3), "text": x["content"]["text"][:2200]} for x in r["retrievalResults"]]
    return {"excerpts": ex, "summary": f"Read {len(ex)} policy excerpt(s) for: {query[:60]}"}


# ---------------------------------------------------------------- hotels

def free_cancel_deadline(check_in: str, free_cancel_days: int) -> str | None:
    """Last day to cancel for free. None when the rate is non-refundable (0 days)."""
    if int(free_cancel_days) <= 0:
        return None
    return (parse_date(check_in) - timedelta(days=int(free_cancel_days))).isoformat()


def hotel_refund(hotel_booking: dict, on_date: str) -> Decimal:
    """Refund if the stay is cancelled on on_date. Full amount up to the deadline, otherwise 0."""
    dl = hotel_booking.get("free_cancel_until")
    if dl and parse_date(on_date) <= parse_date(dl):
        return q(hotel_booking["amount"])
    return q(0)


def _evaluate_hotel(h: dict, traveler: dict, check_in: str, check_out: str, free_required: bool, today: date) -> dict:
    nights = (parse_date(check_out) - parse_date(check_in)).days
    pref = traveler["preferred_currency"]
    nightly_pref = convert(h["nightly_rate"], h["currency"], pref)
    cap = D(traveler["hotel_cap_per_night"])
    deadline = free_cancel_deadline(check_in, h["free_cancel_days"])
    window_open = bool(deadline) and today <= parse_date(deadline)
    reasons = []
    if h["rooms_available"] <= 0:
        reasons.append("Fully booked.")
    if free_required and h["free_cancel_days"] <= 0:
        reasons.append("Non-refundable, but free cancellation was requested.")
    if nightly_pref > cap:
        reasons.append(f"Above the {pref} {cap:,.0f} cap after conversion (indicative {fmt(nightly_pref, pref)} per night), "
                       "so it needs manager approval.")
    if free_required and h["free_cancel_days"] > 0 and not window_open:
        reasons.append("The free cancellation window has already closed.")
    return {
        "hotel_id": h["hotel_id"], "name": h["name"], "stars": h["stars"], "area": h["area"],
        "nightly_rate": h["nightly_rate"], "currency": h["currency"], "nights": nights,
        "total": num(D(h["nightly_rate"]) * nights), "nightly_in_preferred": num(nightly_pref),
        "preferred_currency": pref, "converted_is_indicative": True, "within_cap": nightly_pref <= cap,
        "rooms_available": h["rooms_available"], "breakfast_included": h["breakfast_included"],
        "free_cancel_days": h["free_cancel_days"], "free_cancel_until": deadline,
        "free_cancel_window_open": window_open, "fits": not reasons, "reasons": reasons,
    }


def search_hotels(ctx: Ctx, city_code: str, check_in: str, check_out: str, free_cancellation_required: bool = False) -> dict:
    t = _traveler(ctx)
    ci, co = parse_date(check_in), parse_date(check_out)
    if co <= ci:
        raise ToolError("check_out must be after check_in")
    hs = ctx.data.hotels_in_city(city_code)
    views = [_evaluate_hotel(h, t, check_in, check_out, free_cancellation_required, ctx.now().date()) for h in hs]
    fits = sorted((v for v in views if v["fits"]), key=lambda v: v["nightly_in_preferred"])
    rec = fits[0]["hotel_id"] if fits else None
    return {"hotels": views, "fits_count": len(fits), "recommended_hotel_id": rec,
            "summary": f"Checked {len(views)} {city_code.upper()} hotels: {len(fits)} fit{'s' if len(fits) == 1 else ''}"}


# ---------------------------------------------------------------- trips

def _totals(ctx: Ctx, bs: list[dict]) -> dict:
    active = [b for b in bs if b["status"] in ACTIVE]
    by_cur = sum_by_currency([(b["currency"], D(b["amount"])) for b in active])
    pref = _traveler(ctx)["preferred_currency"]
    ind = sum((convert(v, c, pref) for c, v in by_cur.items()), D(0))
    return {"by_currency": {c: num(v) for c, v in by_cur.items()}, "key": total_key(by_cur),
            "text": " + ".join(fmt(v, c) for c, v in by_cur.items()),
            "indicative_total": {"amount": num(ind), "currency": pref, "indicative": True}}


def _trip_status(bs: list[dict]) -> str:
    if any(b.get("airline_cancelled") for b in bs):
        return "Rescued" if any(b.get("rebooked_from") and b["status"] in ACTIVE for b in bs) else "Disrupted"
    active = [b for b in bs if b["status"] in ACTIVE]
    if not active:
        return "Cancelled"
    return "Confirmed" if all(b["status"] == "CONFIRMED" for b in active) else "Held"


def _meeting_check(ctx: Ctx, bs: list[dict]) -> dict | None:
    out = next((b for b in bs if b["type"] == "flight" and b["leg"] == "outbound" and b["status"] in ACTIVE), None)
    return check_arrival(ctx, out["flight_id"], out["date"]) if out else None


def _terms(bs: list[dict]) -> list[str]:
    terms = []
    for b in bs:
        if b["status"] not in ACTIVE:
            continue
        if b["type"] == "flight":
            terms.append(f"{b['flight_number']}: refundable, full refund before departure." if b["refundable"] else
                         f"{b['flight_number']}: non-refundable, changes cost {fmt(b['change_fee'], b['currency'])} plus any fare difference.")
        else:
            terms.append(f"{b['name']}: free cancellation until {b['free_cancel_until']}, then non-refundable."
                         if b.get("free_cancel_until") else f"{b['name']}: non-refundable.")
    return terms


def trip_view(ctx: Ctx, trip_id: str) -> dict:
    bs = _trip_bookings(ctx, trip_id)
    hotel = next((b for b in bs if b["type"] == "hotel" and b["status"] in ACTIVE + ("AIRLINE_CANCELLED",)), None)
    active = [b for b in bs if b["status"] in ACTIVE]
    hold = min((b["hold_expires_at"] for b in bs if b["status"] == "HELD" and b.get("hold_expires_at")), default=None)
    return {
        "trip_id": trip_id, "status": _trip_status(bs),
        "flights": [b for b in bs if b["type"] == "flight"], "hotel": hotel,
        "totals": _totals(ctx, bs), "refund_terms": _terms(bs),
        "hotel_free_cancel_until": hotel.get("free_cancel_until") if hotel else None,
        "hold_expires_at": hold, "meeting_check": _meeting_check(ctx, bs),
        "bookings": [{"booking_id": b["booking_id"], "type": b["type"], "status": b["status"]} for b in active],
        "simulated": True,
    }


def get_my_trip(ctx: Ctx) -> dict:
    tid = _latest_trip_id(ctx)
    if not tid:
        return {"trip": None, "summary": "No trip yet for this traveler"}
    v = trip_view(ctx, tid)
    booked = v["status"] in ("Confirmed", "Disrupted", "Rescued")
    return {"trip": v, "already_booked": booked, "booking_reference": tid if booked else None,
            "summary": f"Loaded trip {tid}: {v['status']}" + (" (already booked)" if booked else "")}


def get_booking(ctx: Ctx, booking_id: str) -> dict:
    b = _booking(ctx, booking_id)
    return {"booking": b, "trip_status": _trip_status(_trip_bookings(ctx, b["trip_id"])),
            "summary": f"Loaded booking {booking_id}: {b['status']}"}


def _flight_booking(ctx: Ctx, trip_id: str, leg: str, v: dict, status: str, now: datetime) -> dict:
    return {
        "booking_id": _id("BK"), "trip_id": trip_id, "traveler_id": ctx.traveler_id, "type": "flight", "leg": leg,
        "status": status, "demo_app": config.APP_TAG, "simulated": True, "created_at": now.isoformat(),
        "hold_expires_at": (now + timedelta(hours=24)).isoformat() if status == "HELD" else None,
        "flight_id": v["flight_id"], "flight_number": v["flight_number"], "airline": v["airline"],
        "origin": v["origin"], "destination": v["destination"], "date": v["date"], "cabin": v["cabin"],
        "depart_at": v["depart_at"], "arrive_at": v["arrive_at"], "currency": v["currency"], "fare": v["fare"],
        "amount": v["fare"], "refundable": v["refundable"], "change_fee": v["change_fee"], "airline_cancelled": False,
    }


def _trip_span(bs: list[dict]) -> tuple[str, str]:
    ds = [b["date"] for b in bs if b["type"] == "flight"] + [x for b in bs if b["type"] == "hotel" for x in (b["check_in"], b["check_out"])]
    return min(ds), max(ds)


def _booked_trip_overlapping(ctx: Ctx, start: str, end: str) -> str | None:
    """The traveler's booked (confirmed) trip whose dates overlap start..end, if any."""
    trips: dict[str, list[dict]] = {}
    for b in _mine(ctx):
        trips.setdefault(b["trip_id"], []).append(b)
    for tid, bs in trips.items():
        if any(b["status"] in BOOKED or b.get("rebooked_from") for b in bs):
            s, e = _trip_span(bs)
            if s <= end and start <= e:
                return tid
    return None


def _already_booked(ctx: Ctx, trip_id: str) -> dict:
    v = trip_view(ctx, trip_id)
    v["already_booked"] = True
    v["booking_reference"] = trip_id
    v["summary"] = f"Trip {trip_id} is already booked ({v['status']}); nothing was changed"
    return v


def _hold_signature(bs: list[dict]) -> tuple:
    fl = {b["leg"]: (b["flight_id"], b["date"]) for b in bs if b["type"] == "flight"}
    h = next((b for b in bs if b["type"] == "hotel"), None)
    return (fl.get("outbound"), fl.get("return"), h and (h["hotel_id"], h["check_in"], h["check_out"]))


def _propose_confirm(ctx: Ctx, trip_id: str) -> dict:
    t = _traveler(ctx)
    view = trip_view(ctx, trip_id)
    bs = [b for b in _trip_bookings(ctx, trip_id) if b["status"] == "HELD"]
    fl = [b for b in bs if b["type"] == "flight"]
    h = next(b for b in bs if b["type"] == "hotel")
    card = {
        "title_key": "confirm_trip", "action": "confirm_trip", "target_id": trip_id,
        "lines": [
            {"key": "flights", "value": [f"{b['flight_number']} {b['origin']} to {b['destination']}, {b['date']} {b['depart_at'][11:16]} to {b['arrive_at'][11:16]}" for b in fl]},
            {"key": "hotel", "value": f"{h['name']}, {h['check_in']} to {h['check_out']} ({h['nights']} nights)"},
            {"key": "total", "value": view["totals"]["text"] + f" (indicative total {fmt(view['totals']['indicative_total']['amount'], t['preferred_currency'])})"},
            {"key": "refund_terms", "value": view["refund_terms"]},
            {"key": "free_cancel_until", "value": view["hotel_free_cancel_until"]},
            {"key": "hold_expires", "value": view["hold_expires_at"]},
            {"key": "meeting", "value": view["meeting_check"]["time_before_meeting"] + " before the meeting" if view["meeting_check"] else None},
        ],
    }
    approvals.propose(ctx.state, ctx.traveler_id, "confirm_trip", trip_id, view["totals"]["key"], {}, card)
    view["needs_manager_approval"] = bool(h.get("needs_manager_approval"))
    view["awaiting_approval"] = "confirm_trip"
    return view


@_serialized
def hold_trip(ctx: Ctx, outbound_flight_id: str, outbound_date: str, return_flight_id: str, return_date: str,
              hotel_id: str, check_in: str, check_out: str) -> dict:
    """Hold both flights and the hotel under one trip_id, then wait for approval. Does not confirm.
    One active trip per traveler for the same dates: a booked trip is returned unchanged, an identical hold is reused."""
    t = _traveler(ctx)
    now = ctx.now()
    start, end = min(outbound_date, check_in), max(return_date, check_out)
    booked = _booked_trip_overlapping(ctx, start, end)
    if booked:
        return _already_booked(ctx, booked)
    _guard_readonly(ctx)
    sig = ((outbound_flight_id, outbound_date), (return_flight_id, return_date), (hotel_id, check_in, check_out))
    held: dict[str, list[dict]] = {}
    for b in _mine(ctx):
        if b["status"] == "HELD":
            held.setdefault(b["trip_id"], []).append(b)
    for tid, bs in held.items():
        fresh = all(datetime.fromisoformat(b["hold_expires_at"]) > now for b in bs if b.get("hold_expires_at"))
        if fresh and _hold_signature(bs) == sig:
            view = _propose_confirm(ctx, tid)
            view["reused_existing_hold"] = True
            view["summary"] = f"Identical hold {tid} already active; reused it, no new booking; waiting for approval"
            return view
    out_v = _require_flight(ctx, outbound_flight_id, outbound_date)
    ret_v = _require_flight(ctx, return_flight_id, return_date)
    if not (out_v["origin"] == ret_v["destination"] and out_v["destination"] == ret_v["origin"]):
        raise ToolError("The return flight must fly the outbound route in reverse.")
    h = ctx.data.hotel(hotel_id)
    if not h:
        raise ToolError(f"Hotel {hotel_id} not found")
    hv = _evaluate_hotel(h, t, check_in, check_out, False, now.date())
    if h["rooms_available"] <= 0:
        raise ToolError(f"{h['name']} is fully booked.")
    approvals.reject(ctx.state, ctx.traveler_id)  # the request changed: drop the old approval card
    for bs in held.values():  # release the old hold before creating the new one
        for b in bs:
            _set_status(ctx, b, "HELD", status="RELEASED", hold_expires_at=None)
    trip_id = _id("TRIP")
    bs = [_flight_booking(ctx, trip_id, "outbound", out_v, "HELD", now), _flight_booking(ctx, trip_id, "return", ret_v, "HELD", now)]
    bs.append({
        "booking_id": _id("BK"), "trip_id": trip_id, "traveler_id": ctx.traveler_id, "type": "hotel", "status": "HELD",
        "demo_app": config.APP_TAG, "simulated": True, "created_at": now.isoformat(),
        "hold_expires_at": (now + timedelta(hours=24)).isoformat(), "hotel_id": hotel_id, "name": h["name"],
        "city_code": h["city_code"], "area": h["area"], "check_in": check_in, "check_out": check_out, "nights": hv["nights"],
        "nightly_rate": h["nightly_rate"], "currency": h["currency"], "amount": hv["total"],
        "free_cancel_days": h["free_cancel_days"], "free_cancel_until": hv["free_cancel_until"],
        "breakfast_included": h["breakfast_included"], "within_cap": hv["within_cap"],
        "needs_manager_approval": not hv["within_cap"], "airline_cancelled": False,
    })
    for b in bs:
        _save(ctx, b)
    view = _propose_confirm(ctx, trip_id)
    view["summary"] = f"Held 2 flights and {h['name']} under {trip_id}; total {view['totals']['text']}; waiting for approval"
    return view


@_serialized
def confirm_trip(ctx: Ctx, trip_id: str, manager_approved: bool = False) -> dict:
    bs = _trip_bookings(ctx, trip_id)
    held = [b for b in bs if b["status"] == "HELD"]
    if not held and any(b["status"] in BOOKED or b.get("rebooked_from") for b in bs):
        return _already_booked(ctx, trip_id)  # idempotent: nothing changes, no approval used
    _guard_readonly(ctx)
    if not held:
        raise ToolError("Nothing on hold to confirm for this trip.")
    now = ctx.now()
    if any(b.get("hold_expires_at") and datetime.fromisoformat(b["hold_expires_at"]) < now for b in held):
        raise ToolError("The hold has expired. Search again and create a new hold.")
    if any(b.get("needs_manager_approval") for b in held) and not manager_approved:
        raise ToolError("This trip is out of policy and needs manager approval before it can be confirmed.")
    key = total_key(sum_by_currency([(b["currency"], D(b["amount"])) for b in held]))
    try:
        approvals.consume(ctx.state, ctx.traveler_id, "confirm_trip", trip_id, key, {})
    except approvals.ApprovalError as e:
        raise ToolError(str(e)) from e
    wrote = [_set_status(ctx, b, "HELD", status="CONFIRMED", confirmed_at=now.isoformat(), hold_expires_at=None) for b in held]
    if not any(wrote):  # another request confirmed it first
        return _already_booked(ctx, trip_id)
    v = trip_view(ctx, trip_id)
    v["summary"] = f"Confirmed trip {trip_id} (simulated booking); total {v['totals']['text']}"
    return v


# ---------------------------------------------------------------- day plan

def build_day_plan(ctx: Ctx, trip_id: str) -> dict:
    bs = _trip_bookings(ctx, trip_id)
    ev = event_data()
    m = ev["meeting"]
    days: dict[str, list[dict]] = {}

    def add(d, time, text):
        days.setdefault(d, []).append({"time": time, "text": text})

    hotel = next((b for b in bs if b["type"] == "hotel" and b["status"] in ACTIVE), None)
    for b in bs:
        if b["type"] != "flight":
            continue
        dep, arr = datetime.fromisoformat(b["depart_at"]), datetime.fromisoformat(b["arrive_at"])
        if b["status"] in ACTIVE:
            add(dep.date().isoformat(), dep.strftime("%H:%M"), f"Depart {b['origin']} on {b['flight_number']}")
            add(arr.date().isoformat(), arr.strftime("%H:%M"), f"Arrive {b['destination']} ({b['flight_number']})")
        elif b.get("airline_cancelled"):
            add(dep.date().isoformat(), dep.strftime("%H:%M"), f"{b['flight_number']} cancelled by the airline (replaced)" if b["status"] == "REBOOKED" else f"{b['flight_number']} cancelled by the airline")
    if hotel:
        add(hotel["check_in"], "", f"Hotel booked: {hotel['name']} from this date (check-in day; first night unused if you arrive later)")
        add(hotel["check_out"], "", f"Check out of {hotel['name']}")
    for e in ev["events"]:
        s, en = parse_date(e["start"]), parse_date(e["end"])
        d = s
        while d <= en:
            note = f"{e['name']} at {e['venue']}" + (f" ({e['access']})" if e["access"] else "")
            add(d.isoformat(), "", note + ". Opening hours are not in our data; check the organiser.")
            d += timedelta(days=1)
    add(m["date"], m["time"], f"{m['title']} at {m['venue']}")
    for v in (ctx.state.read()["flags"].get("visits") or {}).get("visits", []):
        add(v["date"], v["start"], f"Visit {v['name']}, {v['hall']} (sample stand)")
    plan = [{"date": d, "items": sorted(items, key=lambda i: (i["time"] == "", i["time"]))} for d, items in sorted(days.items())]
    return {"trip_id": trip_id, "days": plan, "sample_meeting": True,
            "summary": f"Built a day-by-day plan for {len(plan)} days"}


# ---------------------------------------------------------------- refunds and rescue

def compute_refund(b: dict, now: datetime) -> dict:
    """What the traveler gets back if this booking is cancelled now."""
    cur = b["currency"]
    if b["type"] == "flight":
        if b.get("airline_cancelled"):
            amt, why = q(b["amount"]), "Airline cancelled: full refund on any fare type."
        elif b["status"] == "HELD":
            amt, why = q(0), "Unpaid hold is released; nothing was charged."
        elif b["refundable"] and now < datetime.fromisoformat(b["depart_at"]):
            amt, why = q(b["amount"]), "Refundable fare cancelled before departure."
        else:
            amt, why = q(0), "Non-refundable fare: no refund."
    else:
        amt = hotel_refund(b, now.date().isoformat())
        why = "Cancelled by the free cancellation deadline." if amt > 0 else "Free cancellation has ended or the rate is non-refundable: no refund."
    return {"amount": num(amt), "currency": cur, "reason": why}


def _hotel_impact(ctx: Ctx, bs: list[dict], new_arrival: date | None) -> dict | None:
    hotel = next((b for b in bs if b["type"] == "hotel" and b["status"] in ACTIVE), None)
    if not hotel:
        return None
    now = ctx.now()
    refund_now = compute_refund(hotel, now)
    unused = 0
    if new_arrival:
        unused = max(0, min((new_arrival - parse_date(hotel["check_in"])).days, hotel["nights"]))
    window_open = bool(hotel.get("free_cancel_until")) and now.date() <= parse_date(hotel["free_cancel_until"])
    lost = D(0) if window_open else D(hotel["nightly_rate"]) * unused
    return {
        "hotel_booking_id": hotel["booking_id"], "name": hotel["name"], "check_in": hotel["check_in"],
        "free_cancel_until": hotel.get("free_cancel_until"), "free_cancellation_open": window_open,
        "refund_if_cancelled_now": refund_now, "unused_nights": unused,
        "unrecoverable": {"amount": num(lost), "currency": hotel["currency"], "nights": unused if lost > 0 else 0},
        "recommendation": "Keep the stay and ask the hotel to hold the room for the new arrival date.",
    }


def _draft_hotel_message(traveler: dict, hotel: dict, new_arrival: date | None) -> dict:
    arrival = new_arrival.isoformat() if new_arrival else "the new arrival date"
    text = (f"Dear {hotel['name']} reservations team,\n\n"
            f"I have a booking for {traveler['name']} from {hotel['check_in']} to {hotel['check_out']}. "
            f"The airline cancelled the outbound flight, so the guest will now arrive on {arrival}. "
            f"Please keep the room for arrival on {arrival} and keep the rest of the stay unchanged. "
            "We understand the first night remains chargeable.\n\nThank you.")
    return {"text": text, "sent": False, "note": "Draft only. Nothing has been sent."}


def get_rescue_options(ctx: Ctx, booking_id: str) -> dict:
    b = _booking(ctx, booking_id)
    if b["type"] != "flight" or not b.get("airline_cancelled") or b["status"] != "AIRLINE_CANCELLED":
        raise ToolError("This booking is not an airline-cancelled flight waiting for a rescue.")
    start = parse_date(b["date"])
    options = []
    for d in (start, start + timedelta(days=1)):
        flights, _ = _find_flights(ctx, b["origin"], b["destination"], d, b["cabin"])
        for v in flights:
            c = check_arrival(ctx, v["flight_id"], v["date"])
            options.append({**v, "makes_meeting": c["makes_meeting"], "minutes_before_meeting": c["minutes_before_meeting"],
                            "time_before_meeting": c["time_before_meeting"],
                            "extra_cost": {"amount": 0.0, "currency": b["currency"]},
                            "rule": "Free rebooking on the same route: no change fee, no fare difference in the same cabin."})
    options.sort(key=lambda o: o["arrive_at"])
    good = [o for o in options if o["makes_meeting"]]
    rec = good[0] if good else None
    bs = _trip_bookings(ctx, b["trip_id"])
    new_arrival = parse_date(rec["arrive_date"]) if rec else None
    t = _traveler(ctx)
    hotel = _hotel_impact(ctx, bs, new_arrival)
    hotel_b = next((x for x in bs if x["type"] == "hotel" and x["status"] in ACTIVE), None)
    refund = compute_refund(b, ctx.now())
    return {
        "cancelled_booking": {"booking_id": booking_id, "flight_number": b["flight_number"], "date": b["date"],
                              "arrival_was": b["arrive_at"]},
        "options": options, "recommended_flight_id": rec["flight_id"] if rec else None,
        "recommended_date": rec["date"] if rec else None,
        "refund_option": {**refund, "label": "Full refund of the cancelled flight"},
        "hotel": hotel,
        "draft_message_to_hotel": _draft_hotel_message(t, hotel_b, new_arrival) if hotel_b else None,
        "summary": (f"Found {len(options)} replacement option(s); {len(good)} make the meeting"
                    + (f"; recommend {rec['flight_number']} on {rec['date']}" if rec else "")),
    }


def propose_rebooking(ctx: Ctx, booking_id: str, new_flight_id: str, date: str) -> dict:
    _guard_readonly(ctx)
    b = _booking(ctx, booking_id)
    if not b.get("airline_cancelled") or b["status"] != "AIRLINE_CANCELLED":
        raise ToolError("Only an airline-cancelled flight can be rebooked for free.")
    v = _require_flight(ctx, new_flight_id, date, b["cabin"], (b["origin"], b["destination"]))
    c = check_arrival(ctx, new_flight_id, date)
    bs = _trip_bookings(ctx, b["trip_id"])
    hotel = _hotel_impact(ctx, bs, parse_date(v["arrive_date"]))
    key = total_key({b["currency"]: q(0)})
    card = {"title_key": "rebook", "action": "rebook", "target_id": booking_id, "lines": [
        {"key": "from", "value": f"{b['flight_number']} on {b['date']} (cancelled by the airline)"},
        {"key": "to", "value": f"{v['flight_number']} on {date}, {v['depart_local']} to {v['arrive_local']}"},
        {"key": "time_before_meeting", "value": c["time_before_meeting"]},
        {"key": "total", "value": f"Extra flight cost {fmt(0, b['currency'])}"},
        {"key": "refund_terms", "value": ["Free rebooking after an airline cancellation: no change fee, no fare difference."]},
        {"key": "hotel_loss", "value": (f"{hotel['unrecoverable']['nights']} night(s) cannot be recovered: "
                                        f"{fmt(hotel['unrecoverable']['amount'], hotel['unrecoverable']['currency'])}") if hotel else None},
    ]}
    approvals.propose(ctx.state, ctx.traveler_id, "rebook", booking_id, key,
                      {"new_flight_id": new_flight_id, "date": date}, card)
    return {"awaiting_approval": "rebook", "summary": f"Proposed free rebooking to {v['flight_number']} on {date}; waiting for approval",
            "extra_cost": {"amount": 0.0, "currency": b["currency"]}, "time_before_meeting": c["time_before_meeting"]}


def propose_refund(ctx: Ctx, booking_id: str) -> dict:
    _guard_readonly(ctx)
    b = _booking(ctx, booking_id)
    if not b.get("airline_cancelled") or b["status"] != "AIRLINE_CANCELLED":
        raise ToolError("Only an airline-cancelled flight can be refunded through the rescue.")
    r = compute_refund(b, ctx.now())
    key = total_key({r["currency"]: q(r["amount"])})
    card = {"title_key": "refund", "action": "cancel_booking", "target_id": booking_id, "lines": [
        {"key": "from", "value": f"{b['flight_number']} on {b['date']} (cancelled by the airline)"},
        {"key": "total", "value": f"Refund {fmt(r['amount'], r['currency'])}"},
        {"key": "refund_terms", "value": [r["reason"]]}]}
    approvals.propose(ctx.state, ctx.traveler_id, "cancel_booking", booking_id, key, {}, card)
    return {"awaiting_approval": "cancel_booking", "refund": r,
            "summary": f"Proposed full refund of {fmt(r['amount'], r['currency'])}; waiting for approval"}


@_serialized
def rebook_after_airline_cancellation(ctx: Ctx, booking_id: str, new_flight_id: str, date: str) -> dict:
    old = _booking(ctx, booking_id)
    if old["status"] == "REBOOKED" and old.get("replaced_by"):  # idempotent: a second approval rebooks nothing
        new = _booking(ctx, old["replaced_by"])
        return {"rebooked": True, "already_rebooked": True, "new_booking_id": new["booking_id"],
                "before_after": ctx.state.read()["flags"].get("rescue_summary"), "trip": trip_view(ctx, old["trip_id"]),
                "summary": f"Already rebooked to {new['flight_number']} on {new['date']}; nothing was changed"}
    _guard_readonly(ctx)
    if old["type"] != "flight" or not old.get("airline_cancelled") or old["status"] != "AIRLINE_CANCELLED":
        raise ToolError("Only an airline-cancelled flight can be rebooked for free.")
    v = _require_flight(ctx, new_flight_id, date, old["cabin"], (old["origin"], old["destination"]))
    key = total_key({old["currency"]: q(0)})  # change fee 0 and no fare difference in the same cabin
    try:
        approvals.consume(ctx.state, ctx.traveler_id, "rebook", booking_id, key,
                          {"new_flight_id": new_flight_id, "date": date})
    except approvals.ApprovalError as e:
        raise ToolError(str(e)) from e
    now = ctx.now()
    before = check_arrival(ctx, old["flight_id"], old["date"])
    new = _flight_booking(ctx, old["trip_id"], old["leg"], v, "CONFIRMED", now)
    new.update({"amount": old["amount"], "currency": old["currency"], "rebooked_from": booking_id,
                "airline_cancelled": False, "confirmed_at": now.isoformat(), "carried_over_fare": old["amount"]})
    if not _set_status(ctx, old, "AIRLINE_CANCELLED", status="REBOOKED", replaced_by=new["booking_id"]):
        raise ToolError("This flight was already rebooked or refunded by another request; nothing was changed.")
    _save(ctx, new)
    after = check_arrival(ctx, new_flight_id, date)
    bs = _trip_bookings(ctx, old["trip_id"])
    impact = _hotel_impact(ctx, bs, parse_date(v["arrive_date"]))
    summary = {
        "before": {"flight": old["flight_number"], "arrival": before["arrival_local"], "time_before_meeting": before["time_before_meeting"],
                   "status": "cancelled by the airline"},
        "after": {"flight": v["flight_number"], "arrival": after["arrival_local"], "time_before_meeting": after["time_before_meeting"],
                  "minutes_before_meeting": after["minutes_before_meeting"], "makes_meeting": after["makes_meeting"]},
        "extra_flight_cost": {"amount": 0.0, "currency": old["currency"]},
        "hotel_unrecoverable": impact["unrecoverable"] if impact else None,
    }
    ctx.state.mutate(lambda d: d["flags"].__setitem__("rescue_summary", summary))
    return {"rebooked": True, "new_booking_id": new["booking_id"], "before_after": summary,
            "trip": trip_view(ctx, old["trip_id"]), "day_plan": build_day_plan(ctx, old["trip_id"]),
            "summary": f"Rebooked to {v['flight_number']} on {date}; extra cost {fmt(0, old['currency'])}; trip rescued (simulated)"}


@_serialized
def cancel_booking(ctx: Ctx, booking_id: str) -> dict:
    _guard_readonly(ctx)
    b = _booking(ctx, booking_id)
    if b["status"] not in ACTIVE + ("AIRLINE_CANCELLED",):
        raise ToolError(f"Booking {booking_id} is {b['status']} and cannot be cancelled.")
    now = ctx.now()
    r = compute_refund(b, now)
    key = total_key({r["currency"]: q(r["amount"])})
    try:
        approvals.consume(ctx.state, ctx.traveler_id, "cancel_booking", booking_id, key, {})
    except approvals.ApprovalError as e:
        raise ToolError(str(e)) from e
    if not _set_status(ctx, b, b["status"], status="CANCELLED", refund=r, cancelled_at=now.isoformat()):
        raise ToolError("This booking was changed by another request; nothing was cancelled.")
    return {"cancelled": True, "booking_id": booking_id, "refund": r,
            "summary": f"Cancelled {booking_id}; refund {fmt(r['amount'], r['currency'])} (simulated)"}


# ---------------------------------------------------------------- traveler cancels the whole trip (approval-gated)

def _trip_refunds(ctx: Ctx, trip_id: str) -> tuple[list[dict], list[dict], str]:
    bs = [b for b in _trip_bookings(ctx, trip_id) if b["status"] in ACTIVE + ("AIRLINE_CANCELLED",)]
    now = ctx.now()
    lines = []
    for b in bs:
        r = compute_refund(b, now)
        label = b["flight_number"] if b["type"] == "flight" else b["name"]
        lines.append({"booking_id": b["booking_id"], "item": label, "status": b["status"], **r})
    key = total_key(sum_by_currency([(x["currency"], D(x["amount"])) for x in lines]))
    return bs, lines, key


def propose_trip_cancellation(ctx: Ctx, trip_id: str) -> dict:
    """Show what cancelling the whole trip refunds now, and an approval card. Does not cancel."""
    _guard_readonly(ctx)
    bs, lines, key = _trip_refunds(ctx, trip_id)
    if not bs:
        return {"already_cancelled": True, "trip_id": trip_id, "summary": f"Trip {trip_id} has nothing left to cancel"}
    totals = sum_by_currency([(x["currency"], D(x["amount"])) for x in lines])
    text = " + ".join(fmt(v, c) for c, v in totals.items()) or "nothing"
    card = {"title_key": "cancel_trip", "action": "cancel_trip", "target_id": trip_id, "lines": [
        {"key": "cancel_items", "value": [f"{x['item']}: refund {fmt(x['amount'], x['currency'])} ({x['reason']})" for x in lines]},
        {"key": "total", "value": f"Total refund {text}"}]}
    approvals.propose(ctx.state, ctx.traveler_id, "cancel_trip", trip_id, key, {}, card)
    return {"awaiting_approval": "cancel_trip", "trip_id": trip_id, "refunds": lines, "total_refund": text,
            "summary": f"Proposed cancelling trip {trip_id}; refund {text}; waiting for approval"}


@_serialized
def cancel_trip(ctx: Ctx, trip_id: str) -> dict:
    """Cancel every active booking of the trip after the traveler approved the exact refund total."""
    bs, lines, key = _trip_refunds(ctx, trip_id)
    if not bs:
        return {"already_cancelled": True, "trip_id": trip_id, "summary": f"Trip {trip_id} is already cancelled; nothing was changed"}
    _guard_readonly(ctx)
    try:
        approvals.consume(ctx.state, ctx.traveler_id, "cancel_trip", trip_id, key, {})
    except approvals.ApprovalError as e:
        raise ToolError(str(e)) from e
    now = ctx.now()
    done = []
    for b, x in zip(bs, lines):
        r = {k: x[k] for k in ("amount", "currency", "reason")}
        if _set_status(ctx, b, b["status"], status="CANCELLED", refund=r, cancelled_at=now.isoformat()):
            done.append(x)
    totals = sum_by_currency([(x["currency"], D(x["amount"])) for x in done])
    text = " + ".join(fmt(v, c) for c, v in totals.items()) or "nothing"
    return {"cancelled": True, "trip_id": trip_id, "refunds": done, "total_refund": text,
            "summary": f"Cancelled trip {trip_id} (simulated); refund {text}"}


# ---------------------------------------------------------------- demo control (server only, not agent tools)

def simulate_airline_cancellation(ctx: Ctx) -> dict:
    """Server endpoint logic. Moves the clock and marks the outbound flight as cancelled by the airline."""
    from .state import CLOCK_CANCEL
    tid = _latest_trip_id(ctx)
    if not tid:
        raise ToolError("There is no trip to disrupt.")
    bs = _trip_bookings(ctx, tid)
    if _trip_status(bs) != "Confirmed":
        raise ToolError("Confirm the trip first; the cancellation can only hit a confirmed trip.")
    out = next(b for b in bs if b["type"] == "flight" and b["leg"] == "outbound" and b["status"] == "CONFIRMED")
    ctx.state.set_now(CLOCK_CANCEL)
    out["status"] = "AIRLINE_CANCELLED"
    out["airline_cancelled"] = True
    out["cancelled_at"] = CLOCK_CANCEL.isoformat()
    _save(ctx, out)
    ctx.state.mutate(lambda d: d["cancelled_flights"].append(_cancelled_key(out["flight_id"], out["date"])))
    return {"trip_id": tid, "booking_id": out["booking_id"], "flight_number": out["flight_number"], "date": out["date"]}


def reset_demo(ctx: Ctx) -> dict:
    """Restore the clock and remove only what this demo created."""
    n = ctx.bookings.delete_demo()
    ctx.state.reset()
    return {"removed_bookings": n, "clock": ctx.state.now().isoformat()}
