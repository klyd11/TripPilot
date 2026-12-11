"""TripPilot for GITEX: our layer on top of the kit's TripPilotAgent.

Our code reads each message before the model does:
  - "Reset demo" and "Simulate airline cancellation" are handled here, not by the model.
  - An approval is recorded only for an explicit phrase ("Yes, book it", "Yes, rebook me", "نعم، احجز")
    while exactly one action is pending. The model has no tool that creates an approval.
Our tools (the plain functions in the trippilot package, the same code our tests use) are added as
local tools. The kit's 9 Gateway tools stay; the ones that book, confirm or cancel are wrapped so
they go through our approval check and always use the server-set traveler.
State (demo clock, pending actions, approvals) and bookings live in the kit's bookings table.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
import uuid

from strands import tool

from trippilot import approvals, extras as X, tools as T
from trippilot.bookings import DynamoBookings
from trippilot.data_access import KitData
from trippilot.money import q, total_key
from trippilot.state import DynamoState, LiveSteps
from trippilot.tools import Ctx, ToolError

DEMO_TRAVELER = "TRV-03"
WRAPPED_GATEWAY_TOOLS = {"hold_booking", "confirm_booking", "cancel_booking", "get_traveler_profile", "get_booking"}
RESET = {"reset demo", "إعادة ضبط العرض", "اعادة ضبط العرض"}
SIMULATE = {"simulate airline cancellation", "محاكاة إلغاء شركة الطيران", "محاكاة الغاء شركة الطيران"}

_LOCK = threading.Lock()   # one request at a time per session microVM
_CTX: Ctx | None = None
_GW = None                 # the kit's Gateway MCP client during a run
_GW_NAMES: dict[str, str] = {}
_STEPS: list[dict] = []
_DATA: KitData | None = None
_LIVE: LiveSteps | None = None  # steps of the current run, written to DynamoDB for the page


def _kit_data() -> KitData:
    global _DATA
    if _DATA is None:
        _DATA = KitData()
    return _DATA


# ---------------------------------------------------------------- tool plumbing

def _record(name: str, status: str, summary: str) -> None:
    _STEPS.append({"tool": name, "status": status, "summary": summary[:300]})
    if _LIVE:
        _LIVE.add(name, status, summary[:300])


def _live_hook():
    """Report the kit's own Gateway tools to the page as they finish (ours report themselves in _record)."""
    from strands.hooks import AfterToolCallEvent, HookProvider

    ours = {t.tool_name for t in local_tools()}

    class Hook(HookProvider):
        def register_hooks(self, registry, **_):
            registry.add_callback(AfterToolCallEvent, self.after)

        def after(self, event):
            name = event.tool_use["name"].split("___")[-1]
            if name not in ours and _LIVE:
                ok = (event.result or {}).get("status", "success") == "success"
                _LIVE.add(name, "ok" if ok else "failed", "Kit tool through AgentCore Gateway")
    return Hook()


def _run(name: str, fn, *args, **kwargs) -> str:
    """Run one of our tools. Refusals are reported, unexpected failures are retried once."""
    last = None
    for _ in (1, 2):
        try:
            res = fn(_CTX, *args, **kwargs)
            _record(name, "ok", res.get("summary", name) if isinstance(res, dict) else name)
            return json.dumps(res, default=str, ensure_ascii=False)
        except ToolError as e:
            _record(name, "blocked" if "approval" in str(e).lower() else "failed", str(e))
            return json.dumps({"error": str(e)}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.5)
    _record(name, "failed", f"failed after a retry: {last}")
    return json.dumps({"error": f"{name} failed twice: {last}"})


def _gateway(short: str, args: dict) -> dict:
    """Call one of the kit's Gateway tools from our code (not from the model)."""
    full = _GW_NAMES.get(short)
    if not full or _GW is None:
        raise ToolError(f"The kit tool {short} is not available.")
    r = _GW.call_tool_sync(tool_use_id="gitex-" + uuid.uuid4().hex[:8], name=full, arguments=args)
    texts = [c.get("text", "") for c in (r.get("content") or []) if isinstance(c, dict)]
    raw = "".join(texts).strip()
    try:
        out = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        out = {"text": raw}
    if r.get("status") == "error":
        raise ToolError(str(out.get("error") or raw or f"{short} failed"))
    return out


def _wrap_kit(name: str, fn) -> str:
    try:
        res = fn()
        if isinstance(res, dict) and res.get("error"):
            raise ToolError(str(res["error"]))
        _record(name, "ok", res.get("summary", name) if isinstance(res, dict) else name)
        return json.dumps(res, default=str, ensure_ascii=False)
    except ToolError as e:
        _record(name, "blocked" if "approval" in str(e).lower() else "failed", str(e))
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001  report plainly, never crash the turn
        _record(name, "failed", f"{type(e).__name__}: {e}")
        return json.dumps({"error": f"{name} failed: {type(e).__name__}: {e}"})


def _kit_booking(booking_id: str) -> dict:
    """A kit booking (from hold_booking) of the current traveler. GITEX trip bookings are refused here."""
    b = _gateway("get_booking", {"booking_id": booking_id})
    if str(b.get("traveler_id")) != _CTX.traveler_id:
        raise ToolError(f"Booking {booking_id} not found")
    if "payload" in b or "total" not in b:
        raise ToolError(f"{booking_id} is part of a GITEX trip. Use propose_trip_cancellation with the trip_id from get_my_trip.")
    return b


# ---------------------------------------------------------------- Group A: meeting check

@tool
def get_event_info() -> str:
    """GITEX GLOBAL dates and venues, and the sample customer meeting (Tuesday 8 December 2026, 14:00 Dubai).
    Use it for every event fact. It holds no speakers, sessions, stands or opening hours."""
    return _run("get_event_info", T.get_event_info)


@tool
def check_arrival(flight_id: str, date: str, meeting_time: str = "") -> str:
    """Check whether a flight on a date lands in time for the meeting. Handles time zones and next-day
    arrivals. Returns the arrival time, minutes before the meeting and makes_meeting. Needs at least
    120 minutes (planning assumption).

    Args:
        flight_id: Flight id from search_flights, for example FL-RUH-DXB-2.
        date: Departure date, YYYY-MM-DD.
        meeting_time: Optional "YYYY-MM-DDTHH:MM" or "HH:MM" in Dubai time. Defaults to the sample meeting.
    """
    return _run("check_arrival", T.check_arrival, flight_id, date, meeting_time or None)


# ---------------------------------------------------------------- whole-trip hold and confirm (approval-gated)

@tool
def hold_trip(outbound_flight_id: str, outbound_date: str, return_flight_id: str, return_date: str,
              hotel_id: str, check_in: str, check_out: str) -> str:
    """Hold the outbound flight, the return flight and the hotel together under one trip_id. Calculates the
    total, refund terms, the hotel free-cancellation date, the hold expiry and the time before the meeting.
    Shows an approval card. It does NOT confirm. If the trip is already booked it changes nothing and
    returns already_booked with the reference.

    Args:
        outbound_flight_id: Flight id, for example FL-RUH-DXB-2.
        outbound_date: YYYY-MM-DD.
        return_flight_id: Flight id, for example FL-DXB-RUH-1.
        return_date: YYYY-MM-DD.
        hotel_id: Hotel id, for example HT-DXB-1.
        check_in: YYYY-MM-DD.
        check_out: YYYY-MM-DD.
    """
    res = _run("hold_trip", T.hold_trip, outbound_flight_id, outbound_date, return_flight_id, return_date,
               hotel_id, check_in, check_out)
    held = json.loads(res)
    if held.get("awaiting_approval"):  # always look for a Plan B before the traveler decides
        held["plan_b"] = json.loads(_run("build_backup_plan", X.build_backup_plan, held["trip_id"]))
        res = json.dumps(held, ensure_ascii=False)
    return res


@tool
def confirm_trip(trip_id: str, manager_approved: bool = False) -> str:
    """Confirm a held trip. Fails unless the traveler approved this exact trip and total; only call it after
    a "[server] Approval recorded" note. If it is already booked it returns already_booked and changes nothing.

    Args:
        trip_id: The trip id from hold_trip.
        manager_approved: True only if the traveler said a manager approved an out-of-policy item.
    """
    return _run("confirm_trip", T.confirm_trip, trip_id, manager_approved)


# ---------------------------------------------------------------- Group B: rescue

@tool
def get_rescue_options(booking_id: str) -> str:
    """After an airline cancellation: replacement flights on the same route for the same day and the next
    day (already-departed flights excluded on the demo clock), whether each makes the meeting, the full
    refund option, the hotel impact and a DRAFT message to the hotel (not sent).

    Args:
        booking_id: The airline-cancelled flight booking id.
    """
    return _run("get_rescue_options", T.get_rescue_options, booking_id)


@tool
def propose_rebooking(booking_id: str, new_flight_id: str, date: str) -> str:
    """Propose the free rebooking and show the approval card. It does not rebook.

    Args:
        booking_id: The airline-cancelled flight booking id.
        new_flight_id: The replacement flight id.
        date: Departure date of the replacement, YYYY-MM-DD.
    """
    return _run("propose_rebooking", T.propose_rebooking, booking_id, new_flight_id, date)


@tool
def rebook_after_airline_cancellation(booking_id: str, new_flight_id: str, date: str) -> str:
    """Rebook an airline-cancelled flight for free (no change fee, no fare difference). Fails unless the
    traveler approved this exact rebooking. Approving twice rebooks only once.

    Args:
        booking_id: The airline-cancelled flight booking id.
        new_flight_id: The approved replacement flight id.
        date: Departure date, YYYY-MM-DD.
    """
    return _run("rebook_after_airline_cancellation", T.rebook_after_airline_cancellation, booking_id, new_flight_id, date)


# ---------------------------------------------------------------- Group C

@tool
def propose_refund(booking_id: str) -> str:
    """Propose a full refund of the airline-cancelled flight and show the approval card. It does not refund.

    Args:
        booking_id: The airline-cancelled flight booking id.
    """
    return _run("propose_refund", T.propose_refund, booking_id)


@tool
def refund_cancelled_flight(booking_id: str) -> str:
    """Refund the airline-cancelled flight after the traveler approved the refund card.

    Args:
        booking_id: The airline-cancelled flight booking id.
    """
    return _run("refund_cancelled_flight", T.cancel_booking, booking_id)


@tool
def propose_trip_cancellation(trip_id: str) -> str:
    """The traveler wants to cancel their GITEX trip: calculate the refund for every booking under the fare
    and hotel terms and show an approval card. It does not cancel.

    Args:
        trip_id: The trip id from get_my_trip.
    """
    return _run("propose_trip_cancellation", T.propose_trip_cancellation, trip_id)


@tool
def cancel_trip(trip_id: str) -> str:
    """Cancel the whole GITEX trip after the traveler approved the cancellation card. Fails without that approval.
    Cancelling twice changes nothing.

    Args:
        trip_id: The trip id.
    """
    return _run("cancel_trip", T.cancel_trip, trip_id)


@tool
def build_day_plan(trip_id: str) -> str:
    """Day-by-day plan for a trip, built only from its bookings and the event data.

    Args:
        trip_id: The trip id.
    """
    return _run("build_day_plan", T.build_day_plan, trip_id)


@tool
def get_my_trip() -> str:
    """Load the current traveler's latest GITEX trip: status, bookings, totals, refund terms and the time
    before the meeting. already_booked is true when the trip is confirmed."""
    return _run("get_my_trip", T.get_my_trip)


# ---------------------------------------------------------------- our original features

@tool
def build_backup_plan(trip_id: str) -> str:
    """Plan B: if the outbound flight of this trip were cancelled, which later flights still make the meeting,
    compared with the other outbound flight that day. hold_trip already runs this; call it only for questions.

    Args:
        trip_id: The trip id.
    """
    return _run("build_backup_plan", X.build_backup_plan, trip_id)


@tool
def compare_trip_plans(pace: str, budget: float) -> str:
    """Compare three priced GITEX plans (Saver, Balanced, Premium) with budget, policy, refundability and number
    of backup flights, and recommend one. Returns the flight, hotel and date arguments for hold_trip.

    Args:
        pace: relaxed, balanced or packed, as stated by the traveler.
        budget: Total trip budget in the traveler's preferred currency.
    """
    return _run("compare_trip_plans", X.compare_trip_plans, pace, budget)


@tool
def plan_gitex_visits(interests: list[str] = [], pace: str = "", add_stand: str = "") -> str:  # noqa: B006
    """Match sample GITEX stands to the traveler's interests and place 45-minute visits around the meeting and
    flights. Call it again after a rescue (no arguments) to move visits that no longer fit, or with add_stand to
    add one stand. Arguments left empty reuse the earlier plan.

    Args:
        interests: Up to 3 of: AI, cybersecurity, fintech, health, cloud, robotics. Only what the traveler stated.
        pace: relaxed (2 a day), balanced (3) or packed (5).
        add_stand: Optional stand name or id to add, for example LedgerLeaf.
    """
    return _run("plan_gitex_visits", X.plan_gitex_visits, interests, pace, add_stand)


@tool
def draft_trip_updates(trip_id: str) -> str:
    """After a rebooking: draft short messages in English and Arabic to the meeting host and the manager.
    Nothing is sent.

    Args:
        trip_id: The trip id.
    """
    return _run("draft_trip_updates", X.draft_trip_updates, trip_id)


# ---------------------------------------------------------------- the kit's tools, routed through our checks

@tool
def get_traveler_profile() -> str:
    """Read the current traveler's profile: home airport, preferred currency, cabin policy and hotel cap.
    The traveler is set by the server."""
    return _wrap_kit("get_traveler_profile", lambda: _gateway("get_traveler_profile", {"traveler_id": _CTX.traveler_id}))


@tool
def get_booking(booking_id: str) -> str:
    """Return one of the current traveler's kit bookings (status, items, total, policy flags).

    Args:
        booking_id: A booking id from hold_booking.
    """
    def go():
        b = _gateway("get_booking", {"booking_id": booking_id})
        if str(b.get("traveler_id")) != _CTX.traveler_id:
            raise ToolError(f"Booking {booking_id} not found")
        return b
    return _wrap_kit("get_booking", go)


@tool
def hold_booking(flight_id: str = "", flight_date: str = "", cabin: str = "economy", hotel_id: str = "",
                 check_in: str = "", check_out: str = "") -> str:
    """Hold a single flight, a hotel, or both for 24 hours for the current traveler, without charging
    (the kit's tool). Returns the booking id, the total in the traveler's currency and any policy flags,
    and shows an approval card. For a GITEX trip with outbound, return and hotel, use hold_trip instead.

    Args:
        flight_id: Optional flight id.
        flight_date: YYYY-MM-DD, needed with flight_id.
        cabin: economy or business.
        hotel_id: Optional hotel id.
        check_in: YYYY-MM-DD, needed with hotel_id.
        check_out: YYYY-MM-DD, needed with hotel_id.
    """
    def go():
        args = {"traveler_id": _CTX.traveler_id, "flight_id": flight_id, "flight_date": flight_date, "cabin": cabin,
                "hotel_id": hotel_id, "check_in": check_in, "check_out": check_out}
        b = _gateway("hold_booking", {k: v for k, v in args.items() if v})
        if b.get("error"):
            return b
        key = total_key({b["currency"]: q(b["total"])})
        card = {"title_key": "confirm_booking", "action": "confirm_booking", "target_id": b["booking_id"], "lines": [
            {"key": "booking", "value": b["booking_id"]},
            {"key": "total", "value": f"{b['currency']} {b['total']:,.2f} (indicative)"},
            {"key": "policy_flags", "value": b.get("policy_flags") or None},
            {"key": "hold_expires", "value": b.get("hold_expires_at")}]}
        approvals.propose(_CTX.state, _CTX.traveler_id, "confirm_booking", b["booking_id"], key, {}, card)
        b["awaiting_approval"] = "confirm_booking"
        b["summary"] = f"Held {b['booking_id']} for {b['currency']} {b['total']:,.2f}; waiting for approval"
        return b
    return _wrap_kit("hold_booking", go)


@tool
def confirm_booking(booking_id: str) -> str:
    """Confirm a held kit booking. Fails unless the traveler approved this exact booking and total.

    Args:
        booking_id: The booking id from hold_booking.
    """
    def go():
        b = _gateway("get_booking", {"booking_id": booking_id})
        if str(b.get("traveler_id")) != _CTX.traveler_id:
            raise ToolError(f"Booking {booking_id} not found")
        if b.get("status") == "CONFIRMED":
            return {"booking_id": booking_id, "already_booked": True, "status": "CONFIRMED",
                    "summary": f"{booking_id} is already confirmed; nothing was changed"}
        T._guard_readonly(_CTX)
        key = total_key({b["currency"]: q(b["total"])})
        try:
            approvals.consume(_CTX.state, _CTX.traveler_id, "confirm_booking", booking_id, key, {})
        except approvals.ApprovalError as e:
            raise ToolError(str(e)) from e
        r = _gateway("confirm_booking", {"booking_id": booking_id})
        r["summary"] = f"Confirmed {booking_id} (simulated)"
        return r
    return _wrap_kit("confirm_booking", go)


@tool
def propose_cancel_booking(booking_id: str) -> str:
    """Show an approval card to cancel one of the current traveler's kit bookings. It does not cancel.

    Args:
        booking_id: The booking id.
    """
    def go():
        T._guard_readonly(_CTX)
        b = _kit_booking(booking_id)
        key = total_key({b["currency"]: q(b["total"])})
        card = {"title_key": "cancel_booking", "action": "cancel_booking_kit", "target_id": booking_id,
                "lines": [{"key": "booking", "value": booking_id}, {"key": "status", "value": b.get("status")}]}
        approvals.propose(_CTX.state, _CTX.traveler_id, "cancel_booking_kit", booking_id, key, {}, card)
        return {"awaiting_approval": "cancel_booking", "summary": f"Proposed cancelling {booking_id}; waiting for approval"}
    return _wrap_kit("propose_cancel_booking", go)


@tool
def cancel_booking(booking_id: str) -> str:
    """Cancel a kit booking and return the refund under its terms. Fails unless the traveler approved it.

    Args:
        booking_id: The booking id.
    """
    def go():
        T._guard_readonly(_CTX)
        b = _kit_booking(booking_id)
        key = total_key({b["currency"]: q(b["total"])})
        try:
            approvals.consume(_CTX.state, _CTX.traveler_id, "cancel_booking_kit", booking_id, key, {})
        except approvals.ApprovalError as e:
            raise ToolError(str(e)) from e
        return _gateway("cancel_booking", {"booking_id": booking_id})
    return _wrap_kit("cancel_booking", go)


GROUPS = {
    "A": [get_event_info, check_arrival],
    "TRIP": [hold_trip, confirm_trip],
    "B": [get_rescue_options, propose_rebooking, rebook_after_airline_cancellation],
    "C": [propose_refund, refund_cancelled_flight, propose_trip_cancellation, cancel_trip, build_day_plan, get_my_trip],
    "EXTRA": [build_backup_plan, compare_trip_plans, plan_gitex_visits, draft_trip_updates],
    "KIT": [get_traveler_profile, get_booking, hold_booking, confirm_booking, propose_cancel_booking, cancel_booking],
}
ENABLED = ["A", "TRIP", "B", "C", "EXTRA", "KIT"]


def local_tools() -> list:
    return [t for g in ENABLED for t in GROUPS[g]]


def wrap_gateway(client, gw_tools: list) -> list:
    """Remember the kit tool names, and hide the ones we replaced with checked versions."""
    global _GW
    _GW = client
    _GW_NAMES.clear()
    kept = []
    replaced = WRAPPED_GATEWAY_TOOLS if "KIT" in ENABLED else set()
    for t in gw_tools:
        short = t.tool_name.split("___")[-1]
        _GW_NAMES[short] = t.tool_name
        if short not in replaced:
            kept.append(t)
    return kept


# ---------------------------------------------------------------- prompt

def system_extra(ctx: Ctx, lang: str) -> str:
    from datetime import timedelta
    now = ctx.now()
    cal = ", ".join(f"{(now + timedelta(days=i)).strftime('%a %Y-%m-%d')}" for i in range(12))
    reply = "Arabic. Keep flight numbers, times and amounts in Latin digits" if lang == "ar" else "English"
    return f"""
GITEX MODE. The current traveler is {ctx.traveler_id} (set by the server; never use another traveler id).
DEMO CLOCK: it is {now.strftime('%A %Y-%m-%d %H:%M')} Riyadh time (UTC+3; Dubai is UTC+4). For GITEX trips ignore the real date and use this clock. Calendar: {cal}.
Reply in {reply}, the language of the user's message.

RULES (also enforced in code):
1. Tools do all arithmetic: totals, conversions, refunds, deadlines, policy checks and time before the meeting. Repeat tool results; never calculate or guess a number or date.
2. You cannot approve anything. hold_trip, hold_booking, propose_rebooking, propose_refund, propose_trip_cancellation and propose_cancel_booking show an approval card; then stop and ask the traveler to reply "Yes, book it" (Arabic: "نعم، احجز"). Never say something is booked, rebooked or refunded unless the tool succeeded.
3. Call confirm_trip, confirm_booking, rebook_after_airline_cancellation, refund_cancelled_flight, cancel_trip or cancel_booking only after a "[server] Approval recorded" note. If a tool says "No valid approval", say so plainly.
4. Never state a visa or entry rule as fact; tell the traveler to check the official government website and the airline.
5. Label converted prices "indicative". The meeting is sample data. Bookings and the airline cancellation are simulated; say so briefly.
6. If a tool fails, you may retry once with corrected input, then tell the user plainly. Never invent a result. Hotel messages are drafts; never say one was sent.
7. Do not invent GITEX speakers, sessions, stands or opening hours. Stands come only from plan_gitex_visits and are sample data; say so.
9. Keep replies short: at most about 12 lines. The page already shows the trip, plans, visits, steps and drafts, so give the key facts and the reason, not every detail. Call independent tools together in one step.
8. Never book twice. If get_my_trip, hold_trip or confirm_trip returns already_booked true, do not hold or book again: reply starting with "Your trip is already booked" (Arabic: "رحلتك محجوزة بالفعل"), give the reference (trip_id), a two-line summary and ask what they want to change.

TRAVEL STYLE: never guess style or interests from name, nationality or gender; use only what the traveler states. If the trip request states a budget and no plan was chosen yet, also call compare_trip_plans with the stated pace (default relaxed) and budget; when the traveler already said which flight they want (for example after work), hold the plan that respects it. "I choose the X plan" means hold that plan with the ids returned by compare_trip_plans. If the request states interests, call plan_gitex_visits after hold_trip. To add a stand, call plan_gitex_visits with add_stand only, then say when the visit is and that the meeting is untouched.

FLOW 1 (a GITEX trip request): get_my_trip first (if already booked, follow rule 8 and stop). Then get_traveler_profile, get_event_info, search_travel_policies (travel policy), search_flights outbound on the day before the meeting and return, check_arrival for the chosen outbound. "After work" means the evening flight: pick it and mention the cheaper morning flight and why not. Call search_hotels in DXB twice: once without a cap to see every hotel, and once with max_nightly_rate set to the traveler's hotel cap and currency set to the preferred currency; the tool filters in code, so a hotel missing from the capped result is above the cap and needs manager approval. With free cancellation requested, a hotel must be refundable and available. Give one short reason for each rejected hotel from these tool fields. Then hold_trip with the chosen flights and hotel, present flights, hotel, the total in original currencies plus the indicative total, refund terms, the free-cancellation date, the hold expiry, the time before the meeting and one line of plan_b from the hold_trip result (the backup flight and its time to spare), and ask for approval. After "[server] Approval recorded": confirm_trip, then build_day_plan, and summarise the plan day by day.

CANCEL (the traveler asks to cancel their GITEX trip): get_my_trip, then propose_trip_cancellation with its trip_id. Show each refund and the total exactly as the tool gives them, say the bookings are simulated, and ask the traveler to reply "Yes, cancel it" (Arabic: "نعم، ألغِ الحجز"). After "[server] Approval recorded": cancel_trip, then report the refunds from the tool. Never use cancel_booking or propose_cancel_booking for a GITEX trip; those are only for kit bookings made with hold_booking.

FLOW 2 (a "[SYSTEM EVENT]" says the airline cancelled a flight): get_my_trip, search_travel_policies (airline cancellation and rebooking), get_rescue_options. If it confirms the Plan B named at booking, say so. Offer free rebooking to the recommended flight or the full refund (amounts from the tool); recommend the rebooking and say why. Explain the hotel plainly (free cancellation has ended, the unused night is not refunded, amount from the tool), recommend keeping the stay and show the DRAFT hotel message, saying it was not sent. Then call propose_rebooking for the recommended flight and wait. If the traveler prefers the refund, call propose_refund. After "[server] Approval recorded": rebook_after_airline_cancellation (or refund_cancelled_flight), then plan_gitex_visits with no arguments if visits were planned before, draft_trip_updates and build_day_plan (together in one step). Say which visits moved and that the host and manager drafts are ready and not sent, and show before and after: new arrival, time before the meeting, extra flight cost, hotel cost that cannot be recovered.
"""


# ---------------------------------------------------------------- entry point

def _lang(text: str, ctx: Ctx) -> str:
    if re.search(r"[\u0600-\u06FF]", text or ""):
        return "ar"
    if text and re.search(r"[A-Za-z]", text):
        return "en"
    return ctx.state.read()["flags"].get("lang", "en")


def _snapshot(ctx: Ctx) -> dict:
    trip = T.get_my_trip(ctx)["trip"]
    pend = approvals.pending(ctx.state, ctx.traveler_id)
    s = ctx.state.read()
    return {"trip_id": trip and trip["trip_id"], "trip_status": trip and trip["status"],
            "totals": trip and trip["totals"]["text"],
            "pending": pend[0]["action"] if len(pend) == 1 else None,
            "pending_card": pend[0]["card"] if len(pend) == 1 else None,
            "clock": s["clock"], "rescue_summary": s["flags"].get("rescue_summary")}


def handle(payload: dict, context, run_agent):
    global _CTX, _STEPS, _LIVE
    t0 = time.time()
    text = str(payload.get("prompt") or "").strip()
    actor = str(payload.get("actor_id") or "")
    traveler = actor if re.fullmatch(r"TRV-0[1-4]", actor) else DEMO_TRAVELER
    want_json = payload.get("format") == "json"
    with _LOCK:
        ctx = Ctx(data=_kit_data(), state=DynamoState(traveler), bookings=DynamoBookings(), traveler_id=traveler)
        lang = _lang(text, ctx) if text else ("ar" if payload.get("lang") == "ar" else "en")
        ctx.state.mutate(lambda d: d["flags"].__setitem__("lang", lang))
        norm = text.lower().strip(" .!؟?")
        content, kind, note = text, "chat", ""

        def done(reply, tools_used=None):
            out = {"reply": reply, "kind": kind, "seconds": round(time.time() - t0, 1), "steps": _STEPS,
                   "tools": tools_used or [], **_snapshot(ctx)}
            return out if want_json else reply

        _STEPS = []
        _LIVE = LiveSteps(traveler, str(payload.get("run_id") or "")) if payload.get("run_id") else None
        airline = None  # an airline notice, pasted as text or sent as a photo
        if payload.get("image_b64"):
            kind = "scan"
            try:
                image = base64.b64decode(payload["image_b64"], validate=True)
                fmt = str(payload.get("media_type") or "image/jpeg").split("/")[-1].replace("jpg", "jpeg")
                if fmt not in ("jpeg", "png", "webp") or len(image) > 3_500_000:
                    raise ValueError("unsupported photo")
                airline = X.read_notice_photo(image, fmt, os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-5-5"))
            except Exception as e:  # noqa: BLE001
                _record("read_airline_message (server)", "failed", f"could not read the photo: {type(e).__name__}")
                airline = {"readable": False}
            if not airline["readable"]:
                return done("تعذّرت قراءة الإشعار. لم يتغير أي حجز. حاول التقاط صورة أوضح." if lang == "ar" else
                            "I couldn't read that notice, so nothing was changed. Please try a clearer photo.")
        else:
            airline = X.parse_airline_message(text)
        read = None
        if airline:
            read = X.match_airline_message(ctx, airline)
            _record("read_airline_message (server)", "ok" if read["result"] == "rescue" else "blocked", read["summary"])
        if norm in RESET:
            kind = "reset"
            r = T.reset_demo(ctx)
            msg = ("تمت إعادة ضبط العرض: أُزيلت حجوزات العرض والموافقات، وعادت ساعة العرض إلى 1 ديسمبر 2026 الساعة 10:00 بتوقيت الرياض."
                   if lang == "ar" else
                   f"Demo reset: removed {r['removed_bookings']} demo booking(s) and all approvals; the demo clock is back to 1 Dec 2026, 10:00 Riyadh time.")
            _record("reset_demo (server)", "ok", f"removed {r['removed_bookings']} demo bookings")
            return done(msg)
        if norm in SIMULATE or (read and read["result"] == "rescue"):
            kind = "rescue"
            try:
                info = T.simulate_airline_cancellation(ctx)
            except ToolError as e:
                return done(("لا يمكن المحاكاة الآن: " if lang == "ar" else "Cannot simulate yet: ") + str(e))
            _record("simulate_airline_cancellation (server)", "ok", f"airline cancelled {info['flight_number']} on {info['date']}")
            content = (f"[SYSTEM EVENT, not from the traveler] The airline cancelled the outbound flight {info['flight_number']} "
                       f"(booking {info['booking_id']}, trip {info['trip_id']}) on {info['date']}. The demo clock is now "
                       f"{ctx.now().strftime('%A %Y-%m-%d %H:%M')} Riyadh time. Start the rescue. Reply in {'Arabic' if lang == 'ar' else 'English'}.")
        elif read:
            ctx.readonly = True
            content = (f"[server] The traveler shared an airline notice. Our code read {json.dumps(airline, ensure_ascii=False)} and decided: "
                       f"{read['reason']}. Booking tools are disabled for this turn. Call get_my_trip, then explain this in two or three "
                       f"sentences and say what the traveler can check. Reply in {'Arabic' if lang == 'ar' else 'English'}.")
        else:
            pend = approvals.pending(ctx.state, traveler)
            if approvals.is_explicit_approval(text):
                if len(pend) == 1 and not approvals.approval_fits(text, pend[0]["action"]):
                    ctx.readonly = True
                    _record("record_approval (server)", "blocked", f"the words do not match the waiting action {pend[0]['action']}: nothing recorded")
                    note = (f"\n\n[server] The traveler's words do not match the action waiting for approval ({pend[0]['action']}). "
                            "No approval was recorded, nothing was changed, and booking tools are disabled for this turn. "
                            "In one or two sentences, say what is waiting and ask what they want to do.")
                elif len(pend) == 1:
                    a = approvals.approve(ctx.state, traveler, pend[0]["pending_id"])
                    _record("record_approval (server)", "ok", f"approval for {a['action']} on {a['target_id']} ({a['total']})")
                    note = (f"\n\n[server] Approval recorded for action {a['action']} on {a['target_id']} (total {a['total']}). "
                            "Proceed with exactly that action now.")
                else:
                    ctx.readonly = True
                    _record("record_approval (server)", "blocked", "approval phrase with nothing pending: nothing recorded")
                    note = ("\n\n[server] The traveler sent an approval phrase but nothing is waiting for approval. No approval was "
                            "recorded and booking tools are disabled for this turn. Call get_my_trip and tell the traveler the "
                            "current state; if the trip is already booked, follow rule 8.")
            elif len(pend) == 1 and approvals.is_refusal(text):
                approvals.reject(ctx.state, traveler)
                note = "\n\n[server] The traveler declined the pending action. Nothing was booked or changed."
            content = text + note
        _CTX = ctx
        gen = int(ctx.state.read().get("generation", 0))
        try:
            reply, used = run_agent(payload, context, [{"text": content}], local_tools=local_tools(),
                                    system_extra=system_extra(ctx, lang), session_suffix=f"g{gen}", wrap=wrap_gateway,
                                    hooks=[_live_hook()])
        finally:
            _CTX = None
        return done(reply, used)
