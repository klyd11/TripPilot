# TripPilot for GITEX

An AI agent that books a business visitor's trip to GITEX GLOBAL in Dubai. When the airline cancels the outbound flight, the agent finds a replacement that still makes the meeting, explains the money, and rebooks after approval.

## The problem
Business travelers lose meetings when a flight is cancelled and nobody checks arrival times, fare rules and hotel cancellation terms together.

## Impact
[MEASURED RESULT]

## What it does
- **Flow 1, plan and book.** From one request (English or Arabic) the agent reads the traveler profile, the travel policy and the event data, picks flights, checks the arrival against the meeting, recommends a hotel within the nightly cap with free cancellation, holds everything, and waits for approval.
- **Flow 2, rescue.** The presenter presses "Simulate airline cancellation". The server moves the demo clock to 7 Dec 15:00 and starts an agent run with no traveler message. The agent offers a free rebooking (LS 401, SAR 0 extra, lands 4 h 15 min before the meeting) or a full SAR 1,050 refund, explains the unrecoverable hotel night (AED 520), drafts a message to the hotel (not sent), and rebooks only after approval.

## Rules enforced in code
- `confirm_trip`, `rebook_after_airline_cancellation` and `cancel_booking` fail unless an unused approval matches the exact action, target, total and parameters. Only server code creates approvals (button, or an explicit "Yes, book it" / "نعم، احجز" while exactly one action is pending). The model has no tool that creates one.
- Tools compute totals, conversions, refunds, deadlines and time before the meeting. The model repeats results.
- The server sets the traveler id; the model never supplies it.
- Visa and entry rules are never stated as fact.
- A failing tool is retried once, then reported.

## Architecture (what is built)
```
Browser (web/) --polls 1s--> FastAPI (trippilot/server.py)
   -> Service (runs, approvals, clock) -> Agent (Bedrock Converse tool loop, global.anthropic.claude-sonnet-5-5)
   -> Tools (plain Python) -> DynamoDB kit tables (flights, hotels, travelers: read only; bookings: demo items tagged)
                           -> Bedrock Knowledge Base (policy lookup)
```
The agent runs inside the web process. **Not built:** AgentCore Runtime, AgentCore Gateway and Lambda tools (phase 4 was blocked on the hosting question; see Known limits).

## Run it
```
pip install -r requirements.txt
# AWS credentials for us-west-2 in the environment (see .env.example for names)
python -m trippilot                 # http://127.0.0.1:8000
python -m pytest                    # tool tests, no model calls
python -m trippilot.cli --flow both --lang en    # both flows in the terminal
python scripts/e2e.py --lang en --runs 3         # end to end against the real model
```

## What is simulated
Bookings, payments, the airline cancellation, and the hotel message (a draft). Exchange rates are fixed sample rates and always labelled indicative. The meeting is sample data. Kit inventory is not decremented by holds.

## Known limits
- No public URL: Lambda function URLs are denied in this account and the organisers' hosting answer is pending. Run locally.
- Arrival buffer of 120 minutes is a planning assumption.
- Live step summaries are in English in the Arabic UI.
- Single traveler and a single demo route; one run at a time.
- Out-of-policy confirmation relies on the agent passing `manager_approved` only when the traveler says so.

## What we'd build next
Deploy the agent on AgentCore Runtime with tools behind AgentCore Gateway and Lambda, once hosting is agreed; translate step summaries; real fare and hotel inventory holds.
