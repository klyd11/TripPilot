"""Call the deployed AgentCore agent: request, approve, simulate cancellation, approve rebooking.

    python deploy/invoke_flows.py [--lang en|ar]
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

import boto3
from botocore.config import Config

EN = "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation."
AR = "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني."


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="en")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    arn = json.loads((Path(__file__).resolve().parent.parent / ".build" / "agentcore.json").read_text())["agentRuntimeArn"]
    c = boto3.client("bedrock-agentcore", region_name="us-west-2", config=Config(read_timeout=900, retries={"max_attempts": 2}))
    sid = "trippilot-e2e-" + uuid.uuid4().hex
    print("runtime:", arn, "\nsession:", sid)

    def call(p):
        r = c.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=sid, payload=json.dumps(p).encode(), contentType="application/json")
        return json.loads(r["response"].read())

    def show(title, r):
        print(f"\n== {title}")
        if r.get("error"):
            print("ERROR:", r["error"])
            return
        for s in r.get("steps", []):
            print(f"  [{s['sequence']:>2}] {s['status']:<7} {s['tool']:<34} {s['summary']}")
        t = r.get("trip")
        print("  trip:", t and t["status"], "| pending:", r.get("pending") and r["pending"]["action"], "| clock:", r.get("clock"))
        if r.get("reply"):
            print("  reply:", r["reply"][:600].replace("\n", " "), "...")

    ok = True
    show("reset", call({"action": "reset"}))
    r = call({"action": "chat", "message": AR if a.lang == "ar" else EN, "lang": a.lang, "wait": True}); show("1. request", r)
    ok &= bool(r.get("pending")) and r["trip"]["status"] == "Held"
    r = call({"action": "approve", "pending_id": r["pending"]["pending_id"] if r.get("pending") else None, "lang": a.lang, "wait": True}); show("2. approve booking", r)
    ok &= bool(r.get("trip")) and r["trip"]["status"] == "Confirmed"
    r = call({"action": "simulate_cancellation", "lang": a.lang, "wait": True}); show("3. simulate cancellation", r)
    ok &= bool(r.get("pending")) and r["pending"]["params"].get("new_flight_id") == "FL-RUH-DXB-1"
    r = call({"action": "approve", "pending_id": r["pending"]["pending_id"] if r.get("pending") else None, "lang": a.lang, "wait": True}); show("4. approve rebooking", r)
    ok &= bool(r.get("trip")) and r["trip"]["status"] == "Rescued"
    print("\nrescue summary:", json.dumps(r.get("rescue_summary"), ensure_ascii=False))
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
