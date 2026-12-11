# TripPilot for GITEX

An AI agent that books a business visitor's trip to GITEX GLOBAL in Dubai and rescues it when the airline cancels the flight. It checks every flight against the visitor's meeting, and it books or rebooks only after the visitor approves.

## The problem

Sam is based in Riyadh and has a customer meeting at GITEX on Tuesday 8 December at 14:00. Flights, hotel, company travel policy and stand visits are all planned separately. If the airline cancels the flight the evening before, Sam has to work out alone which flight still makes the meeting, what is refunded, and what happens to the hotel.

## Impact

**Context, from published research:** business travelers lost 4 hours 45 minutes per disrupted trip on average, according to a [2025 Perk survey of 7,000 business travelers](https://www.perk.com/blog/business-travel-chaos-survey). That is total time lost, not only rebooking time.

**Our own result, measured on the deployed agent:**

| Step | Time taken by the agent |
|---|---|
| Plan the trip and hold flights and hotel | 17.1 seconds |
| After the cancellation: check the options and propose a rescue | 8.4 seconds |
| After approval: rebook and update the plan | 8.9 seconds |

In the demo, Sam's replacement flight lands 4 h 15 min before the meeting at no extra flight cost. The two sets of numbers measure different things, so we do not subtract one from the other.

## What it does

1. **Plans and books.** From one request in English or Arabic, the agent reads the traveler profile, travel policy and event data, picks flights and a hotel, and holds them. It confirms only after approval.
2. **Plan B before booking** (`build_backup_plan`). Shows which later flights would still make the meeting if the chosen flight were cancelled.
3. **Rescues the trip.** When the airline cancels, the agent checks the same day and the next day, rejects flights that land too late, and offers a free rebooking or a full refund. It says plainly which hotel cost cannot be recovered.
4. **Reads the airline's message.** The traveler pastes the text or scans a photo. Our code matches it to the confirmed booking before the rescue starts. A message alone never changes a booking.
5. **GITEX matchmaking** (`plan_gitex_visits`). Picks stands by interest and pace, keeps the meeting free, and moves the visits after a rescue.
6. **Draft messages** (`draft_trip_updates`). Writes updates for the meeting host and the manager in English and Arabic. They are never sent.
7. **Travel style plans** (`compare_trip_plans`). Compares Saver, Balanced and Premium trips on cost, budget, policy and backup flights.
8. **AR stand guide.** Point the camera at a demo stand sign and a card follows it, showing why the stand matches and when it is in the plan.

## What the kit gave us and what we added

| From the starter kit | Added by us |
|---|---|
| TripPilotAgent with 9 tools: `search_flights`, `search_hotels`, `get_traveler_profile`, `convert_currency`, `hold_booking`, `confirm_booking`, `cancel_booking`, `get_booking`, `search_travel_policies` | Meeting check: `get_event_info`, `check_arrival` |
| DynamoDB tables and the policy knowledge base | One approval for the whole trip: `hold_trip`, `confirm_trip`, `get_my_trip`, `propose_trip_cancellation`, `cancel_trip` |
| AgentCore Gateway, Memory and Identity setup | Rescue: `get_rescue_options`, `propose_rebooking`, `rebook_after_airline_cancellation`, `propose_refund`, `refund_cancelled_flight` |
| | Planning: `build_day_plan`, `build_backup_plan`, `plan_gitex_visits`, `draft_trip_updates`, `compare_trip_plans` |
| | Approval checks in code, our web page in English and Arabic, and the AR guide |

## A person approves every booking

- The agent can propose, but it has no tool that creates an approval.
- Our code reads the traveler's message before the model does. It records an approval only for an explicit phrase such as "Yes, book it" or "نعم، احجز", and only when exactly one action is waiting.
- An approval covers one action and one exact total, and works once.
- Asking to book twice returns the existing booking. It does not create a second one.
- Tools calculate totals, refunds, dates and policy checks. The model repeats the results.
- The agent never states visa rules as fact. It points to the official source.

## Architecture

```mermaid
flowchart LR
  U[Traveler] --> W[Web page: chat, trip, AR guide]
  W --> S[FastAPI server, runs locally]
  S --> R[AgentCore Runtime<br>TripPilotAgent]
  R --> M[Claude Sonnet 5.5<br>on Amazon Bedrock]
  R --> T[Our tools and approval check<br>inside the runtime]
  R --> G[AgentCore Gateway] --> L[Lambda: kit tools]
  R -.-> I[AgentCore Identity<br>Gateway token]
  R -.-> Y[AgentCore Memory]
  L --> D[(DynamoDB)]
  T --> D
  L --> K[Bedrock Knowledge Base<br>travel policies]
  S -. reads trip state .-> D
```

The agent runs on Amazon Bedrock AgentCore Runtime in `us-west-2`. The page and its small server run on a laptop. AWS credentials stay on the server and never reach the browser.

## Run it

```bash
pip install -r requirements.txt
# Put AWS credentials for us-west-2 in your environment (names are in .env.example)
python -m trippilot
```

Open http://127.0.0.1:8000. Other pages: `/ar` (AR guide), `/signs` (demo stand signs to print or show on a phone) and `/notice` (sample cancellation notice). Browsers allow the camera on `localhost` or over HTTPS only.

To deploy the agent: `bash deploy/agentcore_deploy.sh`

## Tests

```bash
python -m pytest                          # tool logic, no model calls
python deploy/ac_invoke.py --flow en      # full flow on the deployed agent
python deploy/ac_invoke.py --flow ar
```

## What is simulated

- Bookings, payments and the airline cancellation. Flights, hotels and airlines are the kit's fictional data.
- The traveler, the meeting, the GITEX stands and the stand signs. They are sample data, not official GITEX information.
- Exchange rates are fixed sample rates, so converted prices are labelled "indicative".
- The date is a demo clock, not today's date.

## Known limits

- There is no public link. CloudFront, Amplify, API Gateway and public Lambda URLs are not available in the event account, so the page runs locally and calls the deployed agent.
- There is no end-user sign-in yet. The traveler ID comes from the request.
- All users share one demo state, so only one person should use it at a time.
- The 120 minutes required between landing and the meeting is our planning assumption.
- Manager approval relies on what the traveler tells the agent.

## What we'd build next

- End-user sign-in, with the traveler ID taken from the signed-in user
- A hosted web page
- Live airline status, so the rescue starts without a message from the traveler
- Real exhibitor data and a venue map, so the AR guide can give directions
- Sending the draft messages after the traveler approves them

## Open-source software

[jsQR](https://github.com/cozmo/jsQR) (Apache-2.0) reads the QR codes in the AR guide. Its licence is in `web/vendor/`.
