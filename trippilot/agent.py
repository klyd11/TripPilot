"""The TripPilot agent: Claude on Amazon Bedrock with a tool loop over the plain tool functions.

The model never gets a traveler id and has no tool that creates an approval.
Each tool call writes one event (tool, status, one-line result). Reasoning text is not stored.
"""
from __future__ import annotations

import inspect
import json
import time

from . import config, tools
from .tools import Ctx, ToolError

MAX_STEPS = 16


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"json": {"type": "object", "properties": props, "required": required or []}}


S = {"type": "string"}
DATE = {"type": "string", "description": "YYYY-MM-DD"}

# name -> (function, description, input schema)
REGISTRY: dict = {
    "get_traveler_profile": (tools.get_traveler_profile, "Read the current traveler's profile: home airport, currency, cabin policy, hotel cap, preferences.", _obj({})),
    "get_event_info": (tools.get_event_info, "GITEX dates and venues and the sample customer meeting. Use it for any event fact.", _obj({})),
    "lookup_policy": (tools.lookup_policy, "Search the TripPilot knowledge base (travel policy, fare rules, hotel cancellation, disruption and rebooking rules, entry guidance).", _obj({"query": S}, ["query"])),
    "search_flights": (tools.search_flights, "Search economy flights on a date. Excludes flights already departed on the demo clock, sold out, or cancelled.",
                       _obj({"origin": {"type": "string", "description": "IATA airport code"}, "destination": {"type": "string", "description": "IATA airport code"}, "date": DATE, "cabin": {"type": "string", "enum": ["economy", "business"]}}, ["origin", "destination", "date"])),
    "check_arrival": (tools.check_arrival, "Check whether a flight on a date lands in time for the meeting. Returns minutes before the meeting and makes_meeting. Needs 120 minutes (planning assumption).",
                      _obj({"flight_id": S, "date": DATE, "meeting_time": {"type": "string", "description": "Optional. Defaults to the sample meeting."}}, ["flight_id", "date"])),
    "search_hotels": (tools.search_hotels, "Search hotels in a city for a stay. Applies availability, free cancellation and the traveler's nightly cap with currency conversion, and recommends one. Gives a reason for each rejected hotel.",
                      _obj({"city_code": {"type": "string", "description": "IATA city code, e.g. DXB"}, "check_in": DATE, "check_out": DATE, "free_cancellation_required": {"type": "boolean"}}, ["city_code", "check_in", "check_out"])),
    "convert_currency": (tools.convert_currency, "Convert an amount between currencies. Results are indicative.",
                         _obj({"amount": {"type": "number"}, "from_currency": S, "to_currency": S}, ["amount", "from_currency", "to_currency"])),
    "hold_trip": (tools.hold_trip, "Hold the outbound flight, return flight and hotel under one trip_id. Computes the total, refund terms, free cancellation date and hold expiry. Does NOT confirm; the traveler must approve.",
                  _obj({"outbound_flight_id": S, "outbound_date": DATE, "return_flight_id": S, "return_date": DATE, "hotel_id": S, "check_in": DATE, "check_out": DATE},
                       ["outbound_flight_id", "outbound_date", "return_flight_id", "return_date", "hotel_id", "check_in", "check_out"])),
    "confirm_trip": (tools.confirm_trip, "Confirm a held trip. Fails unless the traveler has approved this exact trip and total. Call only after the server says the approval was recorded.",
                     _obj({"trip_id": S, "manager_approved": {"type": "boolean", "description": "true only if the traveler said a manager approved an out-of-policy item"}}, ["trip_id"])),
    "build_day_plan": (tools.build_day_plan, "Build the day-by-day plan for a trip from its bookings and the event data.", _obj({"trip_id": S}, ["trip_id"])),
    "get_my_trip": (tools.get_my_trip, "Load the traveler's latest trip with status, bookings, totals and refund terms.", _obj({})),
    "get_booking": (tools.get_booking, "Load one booking of the current traveler.", _obj({"booking_id": S}, ["booking_id"])),
    "get_rescue_options": (tools.get_rescue_options, "After an airline cancellation: replacement flights for the same route on the same and next day that make the meeting, the refund option, the hotel impact and a DRAFT message to the hotel (not sent).",
                           _obj({"booking_id": S}, ["booking_id"])),
    "propose_rebooking": (tools.propose_rebooking, "Propose the free rebooking and show the approval card. Does not rebook.", _obj({"booking_id": S, "new_flight_id": S, "date": DATE}, ["booking_id", "new_flight_id", "date"])),
    "propose_refund": (tools.propose_refund, "Propose a full refund of the cancelled flight and show the approval card. Does not refund.", _obj({"booking_id": S}, ["booking_id"])),
    "rebook_after_airline_cancellation": (tools.rebook_after_airline_cancellation, "Rebook an airline-cancelled flight for free. Fails unless the traveler approved this exact rebooking.", _obj({"booking_id": S, "new_flight_id": S, "date": DATE}, ["booking_id", "new_flight_id", "date"])),
    "cancel_booking": (tools.cancel_booking, "Cancel a booking and return the refund the rules allow. Fails unless the traveler approved it.", _obj({"booking_id": S}, ["booking_id"])),
}

TOOL_CONFIG = {"tools": [{"toolSpec": {"name": n, "description": d, "inputSchema": s}} for n, (_, d, s) in REGISTRY.items()]}


def system_prompt(ctx: Ctx, lang: str) -> str:
    now = ctx.now()
    cal = []
    for i in range(0, 12):
        d = (now + __import__("datetime").timedelta(days=i)).date()
        cal.append(f"{d.strftime('%a')} {d.isoformat()}")
    language = "Arabic (use right-to-left friendly wording; keep flight numbers, times and amounts in Latin digits)" if lang == "ar" else "English"
    return f"""You are TripPilot, a corporate travel agent for GITEX GLOBAL in Dubai. You finish the job by calling tools. You are not an advice chatbot.

DEMO CLOCK: it is {now.strftime('%A %Y-%m-%d %H:%M')} Riyadh time (UTC+3; Dubai is UTC+4). Never use the real date. Calendar: {', '.join(cal)}.
LANGUAGE: reply in {language}. Tool results are in English; translate your explanation, not identifiers.

RULES (enforced again in code):
1. Tools do all arithmetic: totals, conversions, refunds, deadlines, policy checks and time before the meeting. Repeat tool results exactly. Never calculate or guess a number or date yourself.
2. You cannot approve anything. hold_trip, propose_rebooking and propose_refund show an approval card. After one of them, stop and ask the traveler to press the approval button or reply "Yes, book it". Never claim a booking is confirmed or rebooked unless confirm_trip or rebook_after_airline_cancellation succeeded.
3. Only call confirm_trip / rebook_after_airline_cancellation / cancel_booking after a message starting with "[server]" says the approval was recorded. If a tool fails with "No valid approval", say so plainly.
4. Never state a visa or entry rule as fact. Say to check the official government website and the airline.
5. Label converted prices "indicative". Bookings and the airline cancellation are simulated; say so briefly when confirming.
6. You only know the current traveler. Never ask for or use another traveler id.
7. If a tool returns an error, you may try once more with corrected input, then tell the user plainly. Never invent a result. Never say a message was sent: hotel messages are drafts.
8. Do not invent GITEX speakers, sessions, stands or opening hours. Use get_event_info.
9. Keep replies short and structured. No reasoning dumps.
10. Never book twice. If get_my_trip, hold_trip or confirm_trip returns already_booked true, do not hold or book again. Reply starting with "Your trip is already booked" (Arabic: "رحلتك محجوزة بالفعل"), give the booking reference (trip_id) and a two-line summary (flights, hotel, total), and ask if they want to change something.

FLOW 1, when the traveler asks for a trip:
get_my_trip first (if a trip is already booked, follow rule 10 and stop), then get_traveler_profile, get_event_info, lookup_policy (travel policy), search_flights outbound (day before the meeting day) and return, check_arrival for the outbound flight, search_hotels (free_cancellation_required=true when asked), then hold_trip with the chosen flights and hotel. "After work" means the evening flight; mention the cheaper earlier flight and why you did not pick it. Give one short reason for every rejected hotel (use the tool's reasons). Present: flights, hotel, total in original currencies with the indicative total in the preferred currency, refund terms, the hotel free cancellation date, the hold expiry, time before the meeting. Then ask for approval. After "[server] approval recorded": confirm_trip, then build_day_plan, then summarise the plan day by day.

FLOW 2, when a "[SYSTEM EVENT]" says the airline cancelled a flight (no traveler message):
get_booking, lookup_policy (airline cancellation rebooking rules), get_rescue_options. Offer two choices: free rebooking to the recommended flight, or full refund (amounts from the tool). Recommend the rebooking and say why (it makes the meeting, with the time before it). Explain the hotel plainly: free cancellation has ended, the unused night is not refunded, the amount is from the tool. Recommend keeping the stay and show the DRAFT hotel message exactly as drafted, saying it is a draft and has not been sent. Then call propose_rebooking for the recommended flight and wait. If the traveler prefers the refund, call propose_refund instead. After "[server] approval recorded": call rebook_after_airline_cancellation (or cancel_booking), then show a before and after summary: new arrival, time before the meeting, extra flight cost, hotel cost that cannot be recovered.
"""


def _run_tool(ctx: Ctx, name: str, args: dict) -> tuple[dict, str, str]:
    """Run one tool. Returns (result for the model, status, one-line summary). Retries once on unexpected failures."""
    if name not in REGISTRY:
        return {"error": f"Unknown tool {name}"}, "failed", f"Unknown tool {name}"
    fn = REGISTRY[name][0]
    params = set(inspect.signature(fn).parameters) - {"ctx"}
    bad = set(args) - params
    if bad:
        return {"error": f"Unexpected arguments: {sorted(bad)}"}, "failed", f"{name} rejected unexpected arguments"
    last = None
    for attempt in (1, 2):
        try:
            res = fn(ctx, **args)
            return res, "ok", res.get("summary", name) if isinstance(res, dict) else name
        except ToolError as e:  # a refusal, not a transient failure: do not retry
            status = "blocked" if "approval" in str(e).lower() else "failed"
            return {"error": str(e)}, status, str(e)
        except TypeError as e:
            return {"error": f"Bad arguments: {e}"}, "failed", f"{name} had bad arguments"
        except Exception as e:  # transient: retry once
            last = e
            time.sleep(0.6)
    return {"error": f"Tool failed twice: {last}"}, "failed", f"{name} failed after a retry"


def run_turn(ctx: Ctx, messages: list[dict], user_text: str, lang: str, bedrock=None) -> tuple[str, list[dict]]:
    """Run the agent until it replies. Returns (reply text, updated messages)."""
    brt = bedrock or config.client("bedrock-runtime")
    msgs = list(messages) + [{"role": "user", "content": [{"text": user_text}]}]
    system = [{"text": system_prompt(ctx, lang)}]
    for _ in range(MAX_STEPS):
        resp = brt.converse(modelId=config.MODEL_ID, system=system, messages=msgs, toolConfig=TOOL_CONFIG,
                            inferenceConfig={"maxTokens": 3500})
        msg = resp["output"]["message"]
        msgs.append(_clean(msg))
        if resp["stopReason"] != "tool_use":
            text = "".join(b.get("text", "") for b in msg["content"] if "text" in b).strip()
            return text, msgs
        results = []
        for b in msg["content"]:
            if "toolUse" not in b:
                continue
            tu = b["toolUse"]
            res, status, line = _run_tool(ctx, tu["name"], tu.get("input") or {})
            if ctx.run_id:
                ctx.state.add_event(ctx.run_id, tu["name"], status, line)
            results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"json": json.loads(json.dumps(res, default=str))}],
                                           "status": "success" if status == "ok" else "error"}})
        msgs.append({"role": "user", "content": results})
    raise RuntimeError("The agent used too many steps without finishing.")


def _clean(msg: dict) -> dict:
    """Keep only text and toolUse blocks so stored history stays plain JSON and holds no private reasoning."""
    keep = [b for b in msg["content"] if "text" in b or "toolUse" in b]
    return {"role": msg["role"], "content": keep or [{"text": "..."}]}
