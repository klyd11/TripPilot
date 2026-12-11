"""Send messages to the deployed TripPilotAgent on AgentCore Runtime and print what happened.

    python deploy/ac_invoke.py --session <id> "message one" "message two" ...
    python deploy/ac_invoke.py --flow en|ar [--repeat N] [--paste]

Each message is sent with format=json so the reply comes back with the tool steps, trip status and
pending approval. The session id (>= 33 characters) is reused for the whole run.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid

import boto3
from botocore.config import Config

ARN = "arn:aws:bedrock-agentcore:us-west-2:297391029647:runtime/AgentCoreProject_default_TripPilotAgent-5FZKPEBbHn"
EN = "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation."
AR = "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني."
PASTE = "Gulf Horizon Air: Flight GH 211 Riyadh to Dubai on 7 Dec 2026 at 18:40 has been CANCELLED."
FLOWS = {
    "en": ["Reset demo", EN, "Yes, book it", "Please book this trip again.", "Simulate airline cancellation", "Yes, rebook me"],
    "ar": ["إعادة ضبط العرض", AR, "نعم، احجز", "احجز هذه الرحلة مرة أخرى من فضلك.", "محاكاة إلغاء شركة الطيران", "نعم، أعد حجزي"],
}

client = boto3.client("bedrock-agentcore", region_name="us-west-2",
                      config=Config(read_timeout=600, connect_timeout=20, retries={"max_attempts": 1}))


def send(session: str, text: str, actor: str = "TRV-03") -> dict:
    body = json.dumps({"prompt": text, "actor_id": actor, "format": "json"}, ensure_ascii=False).encode("utf-8")
    t0 = time.time()
    r = client.invoke_agent_runtime(agentRuntimeArn=ARN, runtimeSessionId=session, payload=body,
                                    contentType="application/json", accept="application/json")
    raw = r["response"].read().decode("utf-8")
    try:
        out = json.loads(raw)
        if isinstance(out, str):
            out = {"reply": out}
    except json.JSONDecodeError:
        out = {"reply": raw}
    out["wall_seconds"] = round(time.time() - t0, 1)
    return out


def show(i: int, text: str, r: dict) -> None:
    print(f"\n### {i}. USER: {text}")
    print(f"    kind={r.get('kind')} agent={r.get('seconds')}s wall={r.get('wall_seconds')}s "
          f"trip={r.get('trip_id')} status={r.get('trip_status')} pending={r.get('pending')} clock={r.get('clock')}")
    for s in r.get("steps", []):
        print(f"    [ours] {s['status']:<7} {s['tool']:<36} {s['summary']}")
    print("    tools in order: " + ", ".join(f"{t['tool']}({t['status']})" for t in r.get("tools", [])))
    print("    REPLY: " + str(r.get("reply", "")).replace("\n", "\n           "))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session")
    ap.add_argument("--flow", choices=["en", "ar"])
    ap.add_argument("--paste", action="store_true", help="start the rescue with the pasted airline message")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("messages", nargs="*")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ok_all = True
    for n in range(a.repeat):
        session = a.session or f"trippilot-gitex-{uuid.uuid4().hex}"
        msgs = list(FLOWS[a.flow]) if a.flow else a.messages
        if a.flow and a.paste:
            msgs[4] = PASTE
        print(f"\n======== run {n + 1} session {session}")
        results = []
        for i, m in enumerate(msgs, 1):
            try:
                r = send(session, m)
            except Exception as e:  # report plainly
                r = {"reply": f"INVOKE ERROR: {type(e).__name__}: {e}"}
            show(i, m, r)
            results.append(r)
        if a.flow:
            ok = check(results)
            ok_all &= ok
    return 0 if ok_all else 1


def check(rs: list[dict]) -> bool:
    def tl(r):
        return [t["tool"] for t in r.get("tools", [])]
    c = [
        ("reset", rs[0].get("kind") == "reset" and rs[0].get("trip_id") is None),
        ("plan: hold_trip called, trip Held, approval pending", "hold_trip" in tl(rs[1]) and rs[1].get("trip_status") == "Held" and rs[1].get("pending") == "confirm_trip"),
        ("plan: did not confirm", "confirm_trip" not in tl(rs[1])),
        ("approve: confirmed", "confirm_trip" in tl(rs[2]) and rs[2].get("trip_status") == "Confirmed"),
        ("book again: same trip, no new hold", rs[3].get("trip_id") == rs[2].get("trip_id") and rs[3].get("trip_status") == "Confirmed" and rs[3].get("pending") is None),
        ("rescue: LS 401 proposed", rs[4].get("pending") == "rebook" and "get_rescue_options" in tl(rs[4]) and rs[4].get("trip_status") == "Disrupted"),
        ("rebook: rescued", "rebook_after_airline_cancellation" in tl(rs[5]) and rs[5].get("trip_status") == "Rescued"),
        ("rebook: SAR 0 extra, 4 h 15 min", (rs[5].get("rescue_summary") or {}).get("extra_flight_cost", {}).get("amount") == 0.0
         and (rs[5].get("rescue_summary") or {}).get("after", {}).get("time_before_meeting") == "4 h 15 min"),
    ]
    print("\nCHECKS")
    for name, ok in c:
        print(("  PASS " if ok else "  FAIL ") + name)
    print("  planning seconds:", rs[1].get("seconds"), "| rescue seconds:", rs[4].get("seconds"), "+ rebook", rs[5].get("seconds"))
    good = all(ok for _, ok in c)
    print("RESULT:", "PASS" if good else "FAIL")
    return good


if __name__ == "__main__":
    raise SystemExit(main())
