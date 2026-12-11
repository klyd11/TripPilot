"""Deploy the TripPilot agent to Amazon Bedrock AgentCore Runtime (us-west-2), direct code deployment.

    python deploy/deploy_agentcore.py

Creates (only if missing): IAM role workshop-trippilot-agentcore-runtime (with the
workshop-permissions-boundary), S3 bucket workshop-trippilot-agentcore-<account>, and the
AgentCore runtime trippilot_gitex_agent. Prints the runtime ARN and status.
Stops and prints the exact AWS error on any denial.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-west-2"
ROLE = "workshop-trippilot-agentcore-runtime"
RUNTIME = "trippilot_gitex_agent"
ZIP = Path(__file__).resolve().parent.parent / ".build" / "trippilot-agent.zip"
OUT = Path(__file__).resolve().parent.parent / ".build" / "agentcore.json"

sts = boto3.client("sts", region_name=REGION)
acct = sts.get_caller_identity()["Account"]
BUCKET = f"workshop-trippilot-agentcore-{acct}"
iam = boto3.client("iam")
s3 = boto3.client("s3", region_name=REGION)
ctl = boto3.client("bedrock-agentcore-control", region_name=REGION)


def step(name, fn):
    try:
        r = fn()
        print(f"OK   {name}")
        return r
    except ClientError as e:
        print(f"FAIL {name}: {e.response['Error'].get('Code')}: {e.response['Error'].get('Message')}")
        sys.exit(1)


def ensure_role() -> str:
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
             "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"aws:SourceAccount": acct}}}]}
    try:
        arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchEntity":
            raise
        arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust),
                              PermissionsBoundary=f"arn:aws:iam::{acct}:policy/workshop-permissions-boundary",
                              Description="TripPilot GITEX agent on AgentCore Runtime")["Role"]["Arn"]
    t = f"arn:aws:dynamodb:{REGION}:{acct}:table/workshop-trippilot-"
    policy = {"Version": "2012-10-17", "Statement": [
        {"Sid": "Models", "Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
         "Resource": ["arn:aws:bedrock:*::foundation-model/*", f"arn:aws:bedrock:*:{acct}:inference-profile/*"]},
        {"Sid": "KnowledgeBase", "Effect": "Allow", "Action": ["bedrock:Retrieve"],
         "Resource": f"arn:aws:bedrock:{REGION}:{acct}:knowledge-base/IU29HYAIXD"},
        {"Sid": "KitTablesRead", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:Scan", "dynamodb:Query", "dynamodb:DescribeTable"],
         "Resource": [t + "flights", t + "hotels", t + "travelers"]},
        {"Sid": "Bookings", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem", "dynamodb:Scan", "dynamodb:Query"],
         "Resource": t + "bookings"},
        {"Sid": "Params", "Effect": "Allow", "Action": ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"],
         "Resource": f"arn:aws:ssm:{REGION}:{acct}:parameter/app/workshop/trippilot*"},
        {"Sid": "Logs", "Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"],
         "Resource": f"arn:aws:logs:{REGION}:{acct}:log-group:/aws/bedrock-agentcore/*"},
        {"Sid": "Telemetry", "Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "cloudwatch:PutMetricData"], "Resource": "*"},
    ]}
    iam.put_role_policy(RoleName=ROLE, PolicyName="trippilot-runtime", PolicyDocument=json.dumps(policy))
    return arn


def ensure_bucket():
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError:
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})


def main():
    role_arn = step("IAM role " + ROLE, ensure_role)
    step("S3 bucket " + BUCKET, ensure_bucket)
    key = f"trippilot/agent-{int(time.time())}.zip"
    step("upload code " + key, lambda: s3.upload_file(str(ZIP), BUCKET, key))
    art = {"codeConfiguration": {"code": {"s3": {"bucket": BUCKET, "prefix": key}}, "runtime": "PYTHON_3_12",
                                 "entryPoint": ["agentcore_app.py"]}}
    env = {"TRIPPILOT_STATE_FILE": "/tmp/trippilot/state.json", "TRIPPILOT_BOOKINGS_BACKEND": "dynamodb"}
    existing = [r for r in ctl.list_agent_runtimes()["agentRuntimes"] if r["agentRuntimeName"] == RUNTIME]
    for attempt in range(6):  # a new role can take a few seconds to become assumable
        try:
            if existing:
                rid = existing[0]["agentRuntimeId"]
                r = ctl.update_agent_runtime(agentRuntimeId=rid, agentRuntimeArtifact=art, roleArn=role_arn,
                                             networkConfiguration={"networkMode": "PUBLIC"}, environmentVariables=env)
            else:
                r = ctl.create_agent_runtime(agentRuntimeName=RUNTIME, agentRuntimeArtifact=art, roleArn=role_arn,
                                             networkConfiguration={"networkMode": "PUBLIC"}, environmentVariables=env,
                                             description="TripPilot for GITEX agent")
            break
        except ClientError as e:
            msg = e.response["Error"].get("Message", "")
            if e.response["Error"]["Code"] == "ValidationException" and "role" in msg.lower() and attempt < 5:
                time.sleep(8)
                continue
            print(f"FAIL agent runtime: {e.response['Error'].get('Code')}: {msg}")
            sys.exit(1)
    rid, arn = r["agentRuntimeId"], r["agentRuntimeArn"]
    print("OK   agent runtime", arn)
    for _ in range(90):
        st = ctl.get_agent_runtime(agentRuntimeId=rid)
        if st["status"] in ("READY", "CREATE_FAILED", "UPDATE_FAILED"):
            break
        time.sleep(5)
    print("STATUS", st["status"], st.get("failureReason", ""))
    OUT.write_text(json.dumps({"agentRuntimeArn": arn, "agentRuntimeId": rid, "status": st["status"]}, indent=1))
    return 0 if st["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
