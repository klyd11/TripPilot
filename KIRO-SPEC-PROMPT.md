# TripPilot for GITEX: builder's guide for Kiro

You are building our hackathon app in Kiro. Follow the steps in order: set up, paste the main prompt, then paste one phase prompt at a time.

**Deadline:** submission at 3:00 pm. Features stop at 2:15 pm.

**What we are building:** an AI agent that books a visitor's trip to GITEX in Dubai. When the airline cancels the flight, the agent rescues the trip so the visitor still makes the meeting. The rescue is our "wow" moment, so it matters more than anything optional.

---

## 1. Set up (10 minutes)

1. In the event page, open Idea tracks > TripPilot > Deploy the kit. Follow it to get the starter kit code.
2. Copy the newest AWS credentials from the event page. The region must be `us-west-2`.
3. Run `aws sts get-caller-identity`. It should show `WSParticipantRole`.
4. Create a new, empty GitHub repository on a personal account. Put the kit code in it and make the first commit.
5. Open that folder in Kiro and start a new **Spec** session.
6. Paste the main prompt below. Read the requirements, design and tasks Kiro writes, correct anything that differs from the prompt, then approve.

Ask the support team this now, because the answer can take time: **"Lambda public URLs are blocked in our account. How should we host our web page and API to get a public URL?"**

**Use only the starter kit and new code.** The rules say no code from before the start signal, so do not copy from older projects.

---

## 2. Main prompt (paste all of this into Kiro)

```text
Build "TripPilot for GITEX", an agentic AI web app, by extending the TripPilot starter kit in this workspace. We have until 2:15 pm today for features, so choose the simplest design that meets these requirements.

FIRST, INSPECT. Before designing, read the kit's README, tools, mock APIs, data and deployment files. List the tools that exist with their real names, inputs and outputs. Reuse them. If this prompt and the kit disagree about a name, schema or framework, follow the kit and tell me. Do not rebuild anything the kit already provides.

=== GOAL ===
A business visitor asks once, in English or Arabic, for a trip to GITEX GLOBAL in Dubai. The agent plans it, applies company policy, holds the best options, and books only after approval. When the airline later cancels the outbound flight, the agent reacts by itself: it finds a replacement that still makes the meeting, explains the money honestly, and rebooks only after approval.
This must be an agent that completes the job through several tool calls, not a chatbot that only gives advice.

=== USER ===
Kit traveler TRV-03, "Sam Placeholder":
- Home airport RUH (Riyadh), preferred currency SAR
- Economy policy, hotel cap SAR 900 per night
- Aisle seat, Lionstar loyalty (Blue)
Our sample data: a customer meeting at GITEX on Tuesday 8 December 2026 at 14:00 Dubai time.

=== DEMO CLOCK ===
Never use the real date. Use a demo clock that the server controls.
- Planning happens on Tuesday 1 December 2026, 10:00 Riyadh time.
- The cancellation happens on Monday 7 December 2026, 15:00 Riyadh time.
- Riyadh is UTC+3 and Dubai is UTC+4. Flight times are local to each airport.
- A Reset button restores the clock and removes only the bookings, approvals and events our demo created.

=== KIT DATA THE DEMO RELIES ON ===
Read these from the kit's DynamoDB tables in us-west-2. Do not hardcode them in the agent or the UI. Use them as expected values in tests.
Tables: workshop-trippilot-travelers, workshop-trippilot-flights, workshop-trippilot-hotels, workshop-trippilot-bookings.
Knowledge base: workshop-trippilot-kb (ID IU29HYAIXD), holding travel policy, fare rules, hotel cancellation, disruption and entry guidance.

Flights (all daily, non-stop, economy):
- GH 211, RUH to DXB, 18:40 to 21:30, SAR 1,050, refundable
- LS 401, RUH to DXB, 06:50 to 09:45, SAR 780, non-refundable, change fee SAR 150
- GH 212, DXB to RUH, 22:30 to 23:25, AED 820, refundable

Dubai hotels (per night):
- Creekside Pearl Hotel, AED 520, 4 stars, Old town, breakfast included, free cancellation until 2 days before check-in
- Marina Lantern Hotel, AED 690, 4 stars, Waterfront, non-refundable
- Saffron Dunes Business Suites, AED 980, 5 stars, Business district, breakfast included, free cancellation until 7 days before check-in
- Terminal Gate Rest Hotel, AED 410, 3 stars, Airport, 0 rooms available

=== GITEX DATA (add as a small data file) ===
- GITEX Summit: 7 December 2026, Dubai World Trade Centre, invitation only
- GITEX GLOBAL Expo: 8 to 11 December 2026, Dubai Exhibition Centre, Expo City Dubai
- Sample meeting: Tuesday 8 December 2026, 14:00, at the Expo venue. Mark it as sample data.
Do not invent speakers, sessions, stands or opening hours.

=== FLOW 1: PLAN AND BOOK ===
English request: "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation."
Arabic request: "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني."

The agent must:
1. Read the traveler profile.
2. Read the travel policy and the event data.
3. Search outbound flights for 7 December and choose GH 211, because the traveler asked to leave after work. It mentions that LS 401 is cheaper but leaves in the morning.
4. Search return flights for 11 December and choose GH 212.
5. Check that the outbound arrival makes the meeting.
6. Search Dubai hotels for 7 to 11 December (4 nights), convert prices to SAR with the kit's conversion tool, and recommend Creekside Pearl. It gives one short reason for each rejected hotel:
   - Marina Lantern: non-refundable, but free cancellation was requested
   - Saffron Dunes: above the SAR 900 cap after conversion, so it needs manager approval
   - Terminal Gate Rest: fully booked
7. Hold the flights and hotel. If the kit holds only one flight per booking, create the holds needed and link them with a trip_id.
8. Show the total in SAR with the original currencies, refund terms, the hotel's free cancellation date (5 December 2026) and the hold expiry (24 hours). Base amounts are SAR 1,050 + AED 820 + AED 2,080.
9. Stop and wait for approval.
10. After approval, confirm the booking and create a day-by-day plan for 7 to 11 December.

=== FLOW 2: RESCUE THE TRIP ===
The presenter presses "Simulate airline cancellation". The server moves the demo clock to 7 December 15:00 and records that the airline cancelled GH 211. This starts an agent run automatically, with no chat message from the traveler.

The agent must:
1. Load the affected booking.
2. Read the disruption rules: after an airline cancellation, the traveler may choose a free rebooking on the same route (no change fee, no fare difference in the same cabin) or a full refund, on any fare type.
3. Search the same route for the same day and the next day. Exclude flights that have already departed on the demo clock.
4. Check each option against the 14:00 meeting:
   - LS 401 on 8 December lands at 09:45 and makes it, with 4 h 15 min between landing and the meeting
   - GH 211 on 8 December lands at 21:30 and misses it
5. Offer two choices: free rebooking to LS 401, or a full refund of SAR 1,050 for the cancelled flight. Recommend LS 401 and say why.
6. Check the hotel. Free cancellation ended on 5 December, so the unused first night is not refunded. Say this plainly. Recommend keeping the stay, and draft a message asking the hotel to keep the room for arrival on 8 December, because a no-show is not refunded. Show the message as a draft. Do not claim it was sent.
7. Stop and wait for approval.
8. After approval, rebook, update the trip and the day plan, and show a before-and-after summary: new arrival, time before the meeting, extra flight cost (SAR 0), and hotel cost that cannot be recovered (one night, AED 520).

=== RULES ENFORCED IN CODE ===
The prompt alone is not enough for these.
1. Approval: the confirm, rebook and cancel tools must fail unless an approval record exists for that exact action, booking and total. Only the server creates approval records, when the user presses the approve button or sends an explicit approval such as "Yes, book it" or "نعم، احجز" while exactly one action is pending. The model must have no tool that creates an approval. An approval works once. If the total changes, a new approval is needed.
2. Money and dates: tools calculate totals, conversions, refunds, deadlines, policy checks and time before the meeting. The model only repeats tool results.
3. Visas: never state a visa or entry rule as fact. Tell the traveler to check the official government website and the airline. This is a starter kit rule.
4. Privacy: the agent can read only the current traveler's profile and bookings. The server sets the traveler ID, not the model.
5. Honesty: label converted prices "indicative". The UI must show that bookings and the cancellation are simulated.
6. Failure: if a tool fails, retry once, then tell the user plainly. Never invent a result.

=== TOOLS ===
Reuse the kit's tools. Its documents mention get_traveler_profile, search_flights, convert_currency, hold_booking, get_booking and cancel_booking; there should also be hotel search and confirmation tools. Add only what is missing:
- get_event_info(): GITEX dates and venues, plus the sample meeting
- check_arrival(flight_id, date, meeting_time): arrival time, minutes before the meeting, makes_meeting true or false. Handle time zones and next-day arrivals. Require at least 120 minutes between landing and the meeting, and label this a planning assumption.
- rebook_after_airline_cancellation(booking_id, new_flight_id, date): applies the free rebooking rule and requires approval
- build_day_plan(trip_id): a plan for each day, based only on the booking and event data
The simulated cancellation is a server endpoint, not an agent tool.

=== ARCHITECTURE ===
Follow the kit's pattern. Target: web page -> API -> agent on Amazon Bedrock AgentCore Runtime -> tools through AgentCore Gateway and AWS Lambda -> DynamoDB, plus the Bedrock knowledge base.
- Model: Claude Sonnet 5.5 through Amazon Bedrock, ID global.anthropic.claude-sonnet-5-5
- Keep the tool logic in plain functions, so the same code runs locally, in tests and in Lambda.
- The app must run locally with one command, whether or not the deployment works.
- An agent run can take longer than a web request allows. Start the run, return a run_id at once, and let the page poll for events every second.
- Save one event per tool call: run_id, sequence, time, tool name, status, and a one-line result in plain language. Never save the model's private reasoning or any credentials.
- Keep conversation state between turns, so "Yes, book it" refers to the pending hold.

=== AWS LIMITS ===
- Use us-west-2 only. Other regions are denied.
- Never change or delete the stacks alltracksstack or sharedfoundationstack, the kit's seed functions, or its knowledge base. Treat the kit's traveler, flight and hotel tables as read-only.
- New IAM roles must start with "workshop-", "AgentCore" or "BedrockAgentCore", and must use the existing policy "workshop-permissions-boundary" as their permissions boundary.
- Lambda function URLs without authentication are denied. Do not try to work around this. Ask me how the organisers want us to host.
- If AWS denies a permission, stop and show me the exact message.

=== SCREEN ===
One page, designed for a projector at 1080p and usable on a phone:
- Header: app name, demo clock, English/Arabic switch, Reset, and "Simulate airline cancellation", which is enabled only after a trip is confirmed
- Left: the conversation, with a text box and one button that fills in the example request
- Right, top: the trip card, showing status (Planning, Held, Confirmed, Disrupted, Rescued), flights, hotel, total, and time before the meeting
- Right, below: live agent steps in plain language, such as "Checked 4 Dubai hotels: 1 fits"
- Approval card: exactly what will happen, the total, the refund terms, and buttons "Yes, book it" and "Not now"
- After the rescue: the before-and-after summary and how many seconds the agent took
Arabic: translate all interface text, set the page direction to right-to-left, and keep flight numbers, times and prices readable inside Arabic text. The agent replies in the user's language.
Accessibility: full keyboard use, visible focus, labels on controls, strong contrast, status shown by text as well as colour, and new agent steps announced to screen readers.

=== TESTS ===
Write automated tests for the tool logic, without calling the model:
1. Creekside Pearl is the only hotel that fits the request.
2. Converted hotel prices are compared with the SAR 900 cap correctly.
3. The free cancellation date for check-in on 7 December is 5 December.
4. LS 401 on 8 December makes the meeting; GH 211 on 8 December does not.
5. A flight that has already departed is not offered.
6. Confirming without approval fails. Reusing an approval fails. An approval for a different total fails.
7. Rebooking after an airline cancellation costs SAR 0 extra; the refund choice returns SAR 1,050.
8. The hotel refund on 7 December is 0.
9. Reset restores the start state.
Then add one end-to-end script that runs both flows against the real model and reports pass or fail.

=== REPOSITORY ===
- Never commit credentials, .env files or tokens. Add a .gitignore first, and provide .env.example with names only.
- Keep the .kiro folder in the repository, to show how we used Kiro.
- Commit after every working phase with a clear message.

=== OUT OF SCOPE ===
Real payments, real airline or hotel bookings, user accounts, restaurant and tour booking, SIM cards, voice, and any city other than the demo route. Do not build the 3D globe until I ask for it.

=== DONE WHEN ===
From Reset, both flows succeed three times in a row in English and once in Arabic, all tests pass, and nothing is booked without approval.

Write the requirements, design and task list now. Split the tasks into these phases and stop for my review after each one: (1) tools and tests, (2) agent, (3) screen, (4) deployment, (5) polish. If something would block the work, ask me. Otherwise make a sensible choice and note it.
```

---

## 3. Phase prompts (paste one at a time)

Move on only when the check passes. The times are targets.

### Phase 1: tools and tests (by 1:05)

```text
Build phase 1 only: the tool logic, the GITEX data file, the approval check, the demo clock, Reset, and the automated tests. Read from the real kit tables. Run the tests and show me the results. Then list every tool with its inputs and an example output.
```

**Check:** all tests pass, including "confirming without approval fails". Commit and push.

### Phase 2: agent (by 1:30)

```text
Build phase 2: the agent, its system prompt, the per-tool event log, and conversation state. Give me one command that runs Flow 1 and Flow 2 in the terminal and prints each tool call. Run it in English, then in Arabic. Fix any case where the model calculated a price or date itself, skipped a check, or acted without approval.
```

**Check:** both flows finish in the terminal, and the rescue picks LS 401. Commit and push.

### Phase 3: screen (by 1:55)

```text
Build phase 3: the single page, exactly as described in the SCREEN section, connected to the real agent. No fake responses in the UI. Include English and Arabic with right-to-left layout. Then run the app and walk through both flows from Reset, and fix what breaks.
```

**Check:** click through both flows yourself, in both languages. Commit and push.

### Phase 4: deployment (by 2:15)

```text
Build phase 4: deploy using the kit's own method, in us-west-2, within the AWS LIMITS section. Before running anything, show me the resources you will create. After deployment, run the end-to-end script against the deployed version and give me the URL. If a permission is denied, stop and show me the message. Keep the local version working.
```

**Check:** the URL opens on a phone that is not signed in to AWS. Commit and push.

If it isn't deployed by 2:15, stop trying. Record the demo from the local version; a video meets the demo requirement.

### Optional: 3D globe (only if everything above works before 2:00)

```text
Add a small 3D globe above the trip card, using a free open-source library. Show the Riyadh to Dubai route: blue when held, green when confirmed, red when cancelled, green again when rebooked. Drive it from the real trip status. It must never block the page: if it fails to load, hide it. Respect the reduced motion setting. Spend no more than 20 minutes on this, and commit the working version before you start.
```

### Final check (2:15)

```text
Stop adding features. Check the repository for secrets, including the git history. Run all tests. Run both flows three times from Reset and report any failure. Then write the README: what it does, the problem, an impact statement with [MEASURED RESULT] left as a placeholder, an architecture summary that matches what we actually built, how to run it, what is simulated, known limits, and "What we'd build next". Do not claim anything we have not built or measured.
```

---

## 4. If something goes wrong

| Problem | What to do |
|---|---|
| `ExpiredToken` or `InvalidClientTokenId` | Copy fresh credentials from the event page |
| `Unable to parse config file` | The credentials file has a duplicate line. Delete its contents and paste the newest block once |
| `AccessDenied` mentioning a region | Something is using a region other than `us-west-2` |
| `AccessDenied` when creating a role | Check the role name and the permissions boundary |
| Agent books without asking | Stop. The approval check must be in the tool, not only in the prompt |
| Agent gives a wrong price or date | Make the tool return the finished value and have the agent repeat it |
| Kiro starts rebuilding the kit | Reply: "Stop. Reuse the kit's existing tool and only add what is missing." |
| Stuck for more than 10 minutes | Ask the support team; they also note each team's progress |

## 5. Send to the team as you go

- The repository link, right after setup
- A screenshot when each phase passes
- By 2:15: the URL, or a message saying we will record locally
- The seconds shown after the rescue, for the impact claim
- A list of anything unfinished, so the presentation is honest about it
