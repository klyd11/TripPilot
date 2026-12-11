"""Drive the local page's API (backed by the deployed AgentCore agent) through both flows.

    python scripts/page_flow.py [--lang en|ar]
"""
from __future__ import annotations

import argparse
import sys
import time

import httpx

EN = "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation."
AR = "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني."


def wait(c, rid):
    while True:
        r = c.get(f"/api/runs/{rid}").json()
        if r["status"] != "running":
            return r
        time.sleep(1)


def show(name, r, s):
    print(f"\n== {name}: run {r.get('status')} in {r.get('duration_s')}s | trip {s['trip'] and s['trip']['status']} | "
          f"pending {s['pending'] and s['pending']['action']} | clock {s['clock']} | backend {s.get('backend')}")
    for e in r.get("events", []):
        print(f"   [{e['sequence']:>2}] {e['status']:<7} {e['tool']:<34} {e['summary']}")
    if r.get("error"):
        print("   ERROR:", r["error"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="en")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    c = httpx.Client(base_url="http://127.0.0.1:8000", timeout=600)
    ok = []
    print("reset:", c.post("/api/reset").json())
    s = c.get("/api/state").json()
    ok.append(("reset", s["trip"] is None and s["backend"] == "agentcore"))
    r = wait(c, c.post("/api/chat", json={"message": AR if a.lang == "ar" else EN, "lang": a.lang}).json()["run_id"])
    s = c.get("/api/state").json(); show("request", r, s)
    ok.append(("held + approval card", s["trip"] and s["trip"]["status"] == "Held" and s["pending"] and s["pending"]["action"] == "confirm_trip"))
    r = wait(c, c.post("/api/approve", json={"pending_id": s["pending"]["pending_id"], "lang": a.lang}).json()["run_id"])
    s = c.get("/api/state").json(); show("approve button", r, s)
    ok.append(("confirmed", s["trip"]["status"] == "Confirmed" and s["can_simulate"]))
    r = wait(c, c.post("/api/simulate-cancellation", json={"lang": a.lang}).json()["run_id"])
    s = c.get("/api/state").json(); show("simulate button", r, s)
    ok.append(("LS 401 proposed", s["pending"] and s["pending"]["action"] == "rebook"))
    r = wait(c, c.post("/api/approve", json={"pending_id": s["pending"]["pending_id"], "lang": a.lang}).json()["run_id"])
    s = c.get("/api/state").json(); show("approve rebooking", r, s)
    ok.append(("rescued", s["trip"]["status"] == "Rescued" and s["rescue_summary"]["after"]["time_before_meeting"] == "4 h 15 min"))
    print("\nrescue seconds shown on the page:", s["rescue_seconds"])
    for n, v in ok:
        print(("PASS " if v else "FAIL ") + n)
    print("RESULT:", "PASS" if all(v for _, v in ok) else "FAIL")


if __name__ == "__main__":
    main()
