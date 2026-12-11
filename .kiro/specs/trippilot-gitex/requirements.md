# Requirements: TripPilot for GITEX

Source: `KIRO-SPEC-PROMPT.md`. The starter "kit" is the pre-provisioned AWS data (four DynamoDB tables, a Knowledge Base, SSM parameters). It has no tool code, so every tool is new code.

## Findings from inspecting the kit (us-west-2)
- SSM `/app/workshop/trippilot/*`: flights-table, hotels-table, travelers-table, bookings-table, knowledge-base-id (`IU29HYAIXD`), data-source-id.
- Tables are keyed by `flight_id`, `hotel_id`, `traveler_id`, `booking_id`. Flights are weekly templates (`days` = ISO weekdays), times are local to each airport.
- No kit tool Lambdas, no AgentCore Gateway. The kit documents mention tool names; they were implemented here with the same names where they exist.
- The prompt names no currency converter; `convert_currency` uses fixed sample rates and always labels results indicative.
- Model `global.anthropic.claude-sonnet-5-5` is available in us-west-2.

## Requirements (EARS)
1. WHEN the traveler asks for a GITEX trip in English or Arabic, THE agent SHALL read the profile, policy and event data, search flights and hotels, hold the options and stop for approval.
2. THE agent SHALL choose GH 211 (after work), GH 212 (return), Creekside Pearl, and give a reason for each rejected hotel.
3. THE tools SHALL calculate totals, conversions, refunds, deadlines, policy checks and time before the meeting. The model only repeats results.
4. THE confirm, rebook and cancel tools SHALL fail unless an unused approval matches the exact action, target, total and parameters. Only server code creates approvals (button, or an explicit "Yes, book it" / "نعم، احجز" while exactly one action is pending).
5. WHEN the presenter presses "Simulate airline cancellation", THE server SHALL move the demo clock to 7 Dec 15:00 Riyadh, cancel GH 211 and start an agent run with no traveler message.
6. THE rescue SHALL offer free rebooking (recommended LS 401, SAR 0 extra) or a full SAR 1,050 refund, explain the unrecoverable hotel night (AED 520), draft but not send a hotel message, and wait for approval.
7. THE agent SHALL never state a visa or entry rule as fact.
8. THE traveler id SHALL be set by the server; the agent only sees the current traveler.
9. Failed tools SHALL be retried once, then reported plainly.
10. THE page SHALL show the trip card, live steps, approval card, before/after summary and agent seconds, in English and Arabic (RTL), and be keyboard and screen-reader usable.
11. Reset SHALL restore the clock and remove only the demo's bookings, approvals and events.
12. THE app SHALL run locally with one command.

## Out of scope
Real payments or bookings, accounts, restaurants, tours, SIMs, voice, other cities, the 3D globe.

## Assumptions
- Booked flights and hotels do not decrement kit inventory (kit tables are read-only).
- Bookings are written to the kit bookings table, tagged `demo_app=trippilot-gitex`.
- Arrival buffer: at least 120 minutes (planning assumption).
- The agent runs in-process locally first; AgentCore/Lambda comes in phase 4 and depends on the organisers' hosting answer.
