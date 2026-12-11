#!/usr/bin/env bash
# Copy our tested trippilot package into the kit's runtime folder, then deploy with the kit's own
# AgentCore CLI (CDK). Do NOT re-run setup.sh after this: it rewrites main.py and drops our changes.
# Usage: bash deploy/agentcore_deploy.sh
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP=$ROOT/AgentCoreProject/app/TripPilotAgent
rm -rf "$APP/trippilot"
cp -r "$ROOT/trippilot" "$APP/trippilot"
find "$APP" -name __pycache__ -type d -prune -exec rm -rf {} +
mkdir -p "$ROOT/.build"
bash "$ROOT/deploy/ac.sh" "$ROOT/.build/deploy.txt" deploy --skip-bootstrap --json
tail -5 "$ROOT/.build/deploy.txt"
