# Tasks

## Phase 1: tools and tests
- [x] Config via SSM, GITEX data file, FX sample rates
- [x] Time zone aware flight math, check_arrival
- [x] Flight and hotel search with cap, free cancellation and departed-flight rules
- [x] Hold, confirm, rebook, cancel with server-side approvals (one use, exact total and params)
- [x] Demo clock, simulated cancellation, Reset
- [x] Automated tests for the nine required cases plus privacy and approval phrases

## Phase 2: agent
- [x] Bedrock Converse tool loop, system prompt, per-tool events, conversation state
- [x] CLI that runs Flow 1 and Flow 2 and prints each tool call (`python -m trippilot.cli`)
- [x] English run, Arabic run

## Phase 3: screen
- [x] Single page: header, conversation, trip card, live steps, approval card, rescue summary
- [x] English/Arabic with RTL, keyboard use, labels, live regions
- [x] Page renders with live data (screenshot checked); full click-through left to the team

## Phase 4: deployment
- [ ] Ask organisers how to host (Lambda URLs denied)
- [ ] Show resources before creating anything; roles use `workshop-` / `AgentCore` prefix and the `workshop-permissions-boundary`
- [ ] AgentCore Runtime + Gateway + Lambda tools, if permitted

## Phase 5: polish
- [ ] Secrets scan including history, README, three clean runs per language

