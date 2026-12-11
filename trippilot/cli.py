"""Run Flow 1 and Flow 2 in the terminal and print each tool call.

    python -m trippilot.cli --flow both --lang en
"""
from __future__ import annotations

import argparse
import sys
import time

from .service import EXAMPLE, Service


def wait_and_print(svc: Service, run_id: str) -> dict:
    seen = 0
    while True:
        r = svc.run_status(run_id, seen)
        for e in r["events"]:
            print(f"  [{e['sequence']:>2}] {e['status']:<7} {e['tool']:<34} {e['summary']}")
            seen = e["sequence"]
        if r["status"] != "running":
            return r
        time.sleep(0.5)


def show(r: dict) -> None:
    if r["status"] == "error":
        print(f"\nRUN ERROR: {r['error']}\n")
    else:
        print(f"\nAGENT ({r['duration_s']}s):\n{r['reply']}\n")


def flow1(svc: Service, lang: str) -> str:
    print(f"== Flow 1 ({lang}): plan and hold")
    r = wait_and_print(svc, svc.chat(EXAMPLE[lang], lang)["run_id"])
    show(r)
    snap = svc.snapshot()
    assert snap["trip"] and snap["trip"]["status"] == "Held", f"expected Held, got {snap['trip'] and snap['trip']['status']}"
    assert snap["pending"], "no approval card after the hold"
    print("== Approval: user presses 'Yes, book it'")
    r = wait_and_print(svc, svc.approve(snap["pending"]["pending_id"], lang)["run_id"])
    show(r)
    assert svc.snapshot()["trip"]["status"] == "Confirmed"
    return "Confirmed"


def flow2(svc: Service, lang: str) -> dict:
    print(f"== Flow 2 ({lang}): airline cancels, agent rescues")
    out = svc.simulate_cancellation(lang)
    r = wait_and_print(svc, out["run_id"])
    show(r)
    snap = svc.snapshot()
    assert snap["pending"] and snap["pending"]["action"] == "rebook", "no rebooking proposal"
    assert snap["pending"]["params"]["new_flight_id"] == "FL-RUH-DXB-1", "rescue did not pick LS 401"
    print("== Approval: user presses 'Yes, rebook it'")
    r = wait_and_print(svc, svc.approve(snap["pending"]["pending_id"], lang)["run_id"])
    show(r)
    snap = svc.snapshot()
    assert snap["trip"]["status"] == "Rescued", f"expected Rescued, got {snap['trip']['status']}"
    return snap["rescue_summary"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--flow", choices=["1", "2", "both"], default="both")
    ap.add_argument("--lang", choices=["en", "ar"], default="en")
    ap.add_argument("--no-reset", action="store_true")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    svc = Service()
    if not a.no_reset:
        print("Reset:", svc.reset())
    flow1(svc, a.lang)
    if a.flow in ("2", "both"):
        print("Before and after:", flow2(svc, a.lang))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
