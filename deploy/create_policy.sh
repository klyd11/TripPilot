#!/usr/bin/env bash
# Create (once) the managed policy that lets the TripPilotAgent runtime read the kit tables and
# write demo bookings. Attached by the CDK deploy through additionalPolicies in agentcore.json.
export MSYS_NO_PATHCONV=1 AWS_REGION=us-west-2 AWS_DEFAULT_REGION=us-west-2
o=/d/Trippilot/.build/create_policy.txt; mkdir -p /d/Trippilot/.build
{
ARN=arn:aws:iam::297391029647:policy/workshop-team-trippilot-runtime-data
if aws iam get-policy --policy-arn "$ARN" >/dev/null 2>&1; then echo "exists $ARN"
else aws iam create-policy --policy-name workshop-team-trippilot-runtime-data \
  --policy-document file://d:/Trippilot/deploy/runtime-data-policy.json \
  --description "TripPilot GITEX runtime: read kit tables, write demo bookings" --query Policy.Arn --output text; echo "create exit $?"; fi
echo done
} > "$o" 2>&1
