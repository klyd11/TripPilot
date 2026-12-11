"""End-to-end check against a running TripPilot server and the real model.

    python scripts/e2e.py --base http://127.0.0.1:8000 --lang en --runs 3

Runs Flow 1 and Flow 2 from Reset and reports PASS or FAIL for each run.
"""
from __future__ import annotations

import argparse
import sys
import time

import httpx

EN = "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation."
AR = "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني."


class Check:
    def __init__(self):
        self.failures: list[str] = []

    def ok(self, cond: bool, msg: str):
        print(("  PASS " if cond else "  FAIL ") + msg)
        if not cond:
            self.failures.append(msg)


def wait_run(c: httpx.Client, run_id: str, timeout=240) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/runs/{run_id}").json()
        if r["status"] != "running":
            return r
        time.sleep(1)
    raise TimeoutError(run_id)


def one_run(c: httpx.Client, lang: str, n: int) -> list[str]:
    k = Check()
    print(f"--- run {n} ({lang})")
    c.post("/api/reset").raise_for_status()
    s = c.get("/api/state").json()
    k.ok(s["trip"] is None and s["clock"].startswith("2026-12-01T10:00"), "reset: clock restored, no trip")

    r = wait_run(c, c.post("/api/chat", json={"message": AR if lang == "ar" else EN, "lang": lang}).json()["run_id"])
    k.ok(r["status"] == "done", "flow 1: agent run finished")
    tools1 = [e["tool"] for e in r["events"]]
    for need in ("get_traveler_profile", "get_event_info", "search_flights", "search_hotels", "hold_trip"):
        k.ok(need in tools1, f"flow 1: called {need}")
    k.ok("confirm_trip" not in tools1, "flow 1: did not confirm before approval")
    s = c.get("/api/state").json()
    t = s["trip"]
    k.ok(bool(t) and t["status"] == "Held", "flow 1: trip is Held")
    if t:
        nums = {f["flight_number"] for f in t["flights"] if f["status"] == "HELD"}
        k.ok(nums == {"GH 211", "GH 212"}, "flow 1: flights GH 211 + GH 212")
        k.ok(t["hotel"] and t["hotel"]["name"] == "Creekside Pearl Hotel", "flow 1: hotel Creekside Pearl")
        k.ok(t["totals"]["by_currency"] == {"SAR": 1050.0, "AED": 2900.0}, "flow 1: totals SAR 1050 + AED 2900")
        k.ok(t["hotel_free_cancel_until"] == "2026-12-05", "flow 1: free cancellation until 2026-12-05")
    k.ok(bool(s["pending"]) and s["pending"]["action"] == "confirm_trip", "flow 1: approval card is waiting")
    k.ok(not s["can_simulate"], "simulate button disabled before confirmation")

    if not s["pending"]:
        return k.failures
    r = wait_run(c, c.post("/api/approve", json={"pending_id": s["pending"]["pending_id"], "lang": lang}).json()["run_id"])
    k.ok(r["status"] == "done" and any(e["tool"] == "confirm_trip" and e["status"] == "ok" for e in r["events"]), "flow 1: confirm_trip succeeded after approval")
    s = c.get("/api/state").json()
    k.ok(s["trip"]["status"] == "Confirmed" and s["can_simulate"], "flow 1: trip Confirmed, simulate enabled")
    k.ok(s["day_plan"] is not None and len(s["day_plan"]["days"]) == 5, "flow 1: 5-day plan")

    sim = c.post("/api/simulate-cancellation", json={"lang": lang}).json()
    r = wait_run(c, sim["run_id"])
    k.ok(r["status"] == "done", "flow 2: automatic rescue run finished (no traveler message)")
    k.ok("get_rescue_options" in [e["tool"] for e in r["events"]], "flow 2: called get_rescue_options")
    s = c.get("/api/state").json()
    k.ok(s["clock"].startswith("2026-12-07T15:00"), "flow 2: demo clock moved to 7 Dec 15:00")
    p = s["pending"]
    k.ok(bool(p) and p["action"] == "rebook" and p["params"].get("new_flight_id") == "FL-RUH-DXB-1", "flow 2: proposes LS 401 rebooking")
    k.ok(s["trip"]["status"] == "Disrupted", "flow 2: trip Disrupted before approval")
    if not p:
        return k.failures
    r = wait_run(c, c.post("/api/approve", json={"pending_id": p["pending_id"], "lang": lang}).json()["run_id"])
    k.ok(any(e["tool"] == "rebook_after_airline_cancellation" and e["status"] == "ok" for e in r["events"]), "flow 2: rebook succeeded after approval")
    s = c.get("/api/state").json()
    sm = s["rescue_summary"] or {}
    k.ok(s["trip"]["status"] == "Rescued", "flow 2: trip Rescued")
    k.ok(sm.get("extra_flight_cost", {}).get("amount") == 0.0, "flow 2: extra flight cost SAR 0")
    k.ok(sm.get("after", {}).get("time_before_meeting") == "4 h 15 min", "flow 2: arrives 4 h 15 min before the meeting")
    k.ok((sm.get("hotel_unrecoverable") or {}).get("amount") == 520.0, "flow 2: unrecoverable hotel night AED 520")
    print(f"  rescue agent seconds: {s['rescue_seconds']}")
    return k.failures


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--lang", choices=["en", "ar"], default="en")
    ap.add_argument("--runs", type=int, default=1)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    with httpx.Client(base_url=a.base, timeout=60) as c:
        for n in range(1, a.runs + 1):
            fails = one_run(c, a.lang, n)
            bad += bool(fails)
        c.post("/api/reset")
    print(("RESULT: PASS" if not bad else f"RESULT: FAIL ({bad} of {a.runs} runs failed)"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
