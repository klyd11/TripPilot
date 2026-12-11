#!/usr/bin/env bash
# Run the AgentCore CLI in AgentCoreProject with the [default] credentials exported for this shell only.
# Nothing is printed or written. Usage: bash deploy/ac.sh <outfile> <agentcore args...>
out="$1"; shift
CF="$HOME/.aws/credentials"
val() { awk -v k="$1" '/^\[/{f=($0=="[default]")} f { line=$0; sub(/^[ \t]+/,"",line); n=index(line,"="); if(n){ key=substr(line,1,n-1); gsub(/[ \t]/,"",key); if(toupper(key)==k){ v=substr(line,n+1); gsub(/^[ \t]+|[ \t\r]+$/,"",v); print v; exit } } }' "$CF"; }
if [ -z "${AWS_ACCESS_KEY_ID:-}" ] && [ -f "$CF" ]; then
  export AWS_ACCESS_KEY_ID="$(val AWS_ACCESS_KEY_ID)" AWS_SECRET_ACCESS_KEY="$(val AWS_SECRET_ACCESS_KEY)" AWS_SESSION_TOKEN="$(val AWS_SESSION_TOKEN)"
fi
export AWS_REGION=us-west-2 AWS_DEFAULT_REGION=us-west-2 MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/../AgentCoreProject"
{ echo "== $(date +%H:%M:%S) agentcore $*"; agentcore "$@"; echo "== exit $? $(date +%H:%M:%S)"; } > "$out" 2>&1
