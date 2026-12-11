# Design: TripPilot for GITEX

```
Browser (web/) --poll 1s--> FastAPI (trippilot/server.py)
                               |
                          Service (service.py): runs, approvals, clock, snapshot
                               |
                  Agent (agent.py): Bedrock Converse tool loop, Claude Sonnet 5.5
                               |
                  Tools (tools.py): plain functions, same code locally/tests/Lambda
                               |
        KitData (read-only) -> DynamoDB flights/hotels/travelers, Knowledge Base
        Bookings backend    -> DynamoDB bookings table (memory backend in tests)
        State (JSON file)   -> clock, pending, approvals, events, runs, chat
```

## Key decisions
- **Tool logic is plain Python**, so tests, the CLI and a future Lambda share it. The Bedrock loop uses the Converse API directly, which avoids a framework dependency.
- **Approvals live outside the model.** `propose_*` tools and `hold_trip` register a pending action. `approvals.approve()` is called only by the service from the button or an explicit approval message. `consume()` is called by `confirm_trip`, `rebook_after_airline_cancellation` and `cancel_booking`.
- **Demo clock** is stored in state. Flights already departed on the clock are not offered. The cancelled flight instance is recorded so it is not offered again.
- **Events**: one per tool call (run_id, sequence, time, tool, status, one-line result). No model reasoning is stored; stored chat history keeps only text and tool-use blocks.
- **Runs** are threads. `POST /api/chat` returns a `run_id`; the page polls `/api/runs/{id}?after=n` and `/api/state`.
- **Trip status** is derived from bookings: Held, Confirmed, Disrupted, Rescued (Planning = no trip).

## Tools
Read: get_traveler_profile, get_event_info, lookup_policy (KB), search_flights, check_arrival, search_hotels, convert_currency, get_my_trip, get_booking, build_day_plan, get_rescue_options.
Write (approval-gated): confirm_trip, rebook_after_airline_cancellation, cancel_booking.
Proposals (create a pending action only): hold_trip, propose_rebooking, propose_refund.
Server only: simulate_airline_cancellation, reset_demo.

## Phase 4 (deployment) open question
Lambda public URLs are denied in this account. The hosting method for the page and API must come from the organisers. The local app stays the fallback.
