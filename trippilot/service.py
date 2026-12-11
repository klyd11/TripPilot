"""Application service used by the web server and the CLI.

Runs the agent in a background thread (start returns a run_id at once), records one event per
tool call, creates approvals only from user actions, and exposes a snapshot for the page.
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime

from . import agent, approvals, config, tools
from .bookings import make_backend
from .data_access import KitData
from .state import State

EXAMPLE = {
    "en": "I have a meeting at GITEX on Tuesday at 2 pm. Fly me from Riyadh on Monday after work, back on Friday night, and find a hotel with free cancellation.",
    "ar": "لدي اجتماع في جيتكس يوم الثلاثاء الساعة 2 ظهراً. أريد السفر من الرياض يوم الاثنين بعد العمل والعودة مساء الجمعة، مع فندق يتيح الإلغاء المجاني.",
}
SESSION = "main"


class Busy(Exception):
    pass


class Service:
    def __init__(self, state: State | None = None, bookings=None, data: KitData | None = None,
                 traveler_id: str = config.DEMO_TRAVELER_ID, bedrock=None):
        self.state = state or State(config.STATE_FILE)
        self.bookings = bookings if bookings is not None else make_backend()
        self.data = data or KitData()
        self.traveler_id = traveler_id
        self.bedrock = bedrock
        self._lock = threading.Lock()

    # The server sets the traveler id. The model never supplies it.
    def ctx(self, run_id: str | None = None) -> tools.Ctx:
        return tools.Ctx(data=self.data, state=self.state, bookings=self.bookings, traveler_id=self.traveler_id, run_id=run_id)

    # ------------------------------------------------------------ runs
    def _busy(self) -> bool:
        return any(r["status"] == "running" for r in self.state.read()["runs"].values())

    def _transcript(self, role: str, text: str, kind: str = "message") -> None:
        def fn(d):
            s = d["sessions"].setdefault(SESSION, {"messages": [], "transcript": [], "lang": "en"})
            s["transcript"].append({"role": role, "text": text, "kind": kind, "at": datetime.now().isoformat(timespec="seconds")})
        self.state.mutate(fn)

    def _launch(self, kind: str, content: str, lang: str) -> str:
        with self._lock:
            if self._busy():
                raise Busy("The agent is still working on the previous request.")
            run_id = "RUN-" + uuid.uuid4().hex[:8].upper()
            rec = {"run_id": run_id, "kind": kind, "status": "running", "started": time.time(), "duration_s": None,
                   "reply": None, "error": None, "lang": lang}
            self.state.mutate(lambda d: d["runs"].__setitem__(run_id, rec))
        threading.Thread(target=self._execute, args=(run_id, content, lang), daemon=True).start()
        return run_id

    def _execute(self, run_id: str, content: str, lang: str) -> None:
        t0 = time.time()
        reply, error = None, None
        try:
            s = self.state.read()["sessions"].get(SESSION, {})
            history = s.get("messages", [])
            reply, msgs = agent.run_turn(self.ctx(run_id), history, content, lang, self.bedrock)

            def save(d):
                sess = d["sessions"].setdefault(SESSION, {"messages": [], "transcript": [], "lang": lang})
                sess["messages"], sess["lang"] = msgs, lang
            self.state.mutate(save)
            self._transcript("assistant", reply)
        except Exception as e:  # tell the user plainly; never invent a result
            error = f"{type(e).__name__}: {e}"
            self._transcript("system", f"The agent could not finish: {error}", "error")

        def done(d):
            r = d["runs"][run_id]
            r.update(status="error" if error else "done", reply=reply, error=error, duration_s=round(time.time() - t0, 1))
        self.state.mutate(done)

    def run_status(self, run_id: str, after: int = 0) -> dict:
        r = self.state.read()["runs"].get(run_id)
        if not r:
            return {"run_id": run_id, "status": "unknown", "events": []}
        return {**r, "events": self.state.events(run_id, after)}

    def wait(self, run_id: str, timeout: float = 300) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            r = self.run_status(run_id)
            if r["status"] != "running":
                return r
            time.sleep(0.5)
        raise TimeoutError(f"Run {run_id} did not finish in {timeout}s")

    # ------------------------------------------------------------ user actions
    def chat(self, text: str, lang: str = "en") -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("Message is empty")
        if self._busy():
            raise Busy("The agent is still working on the previous request.")
        note, recorded = "", None
        pend = approvals.pending(self.state, self.traveler_id)
        if len(pend) == 1 and approvals.is_explicit_approval(text):
            recorded = approvals.approve(self.state, self.traveler_id, pend[0]["pending_id"])
            note = self._approval_note(recorded)
        elif len(pend) == 1 and approvals.is_refusal(text):
            approvals.reject(self.state, self.traveler_id)
        self._transcript("user", text)
        run_id = self._launch("chat", text + note, lang)
        return {"run_id": run_id, "approval_recorded": bool(recorded)}

    @staticmethod
    def _approval_note(a: dict) -> str:
        return (f"\n\n[server] Approval recorded for action {a['action']} on {a['target_id']} (total {a['total']}). "
                "Proceed with exactly that action now.")

    def approve(self, pending_id: str | None, lang: str = "en") -> dict:
        if self._busy():
            raise Busy("The agent is still working on the previous request.")
        a = approvals.approve(self.state, self.traveler_id, pending_id)
        self._transcript("user", "Yes, book it" if lang == "en" else "نعم، احجز", "approval")
        return {"run_id": self._launch("approval", "Yes, I approve." + self._approval_note(a), lang)}

    def reject(self, lang: str = "en") -> dict:
        n = approvals.reject(self.state, self.traveler_id)
        self._transcript("user", "Not now" if lang == "en" else "ليس الآن", "approval")
        return {"rejected": n}

    def simulate_cancellation(self, lang: str = "en") -> dict:
        """Server endpoint: moves the clock, records the cancellation, then starts an agent run with no traveler message."""
        if self._busy():
            raise Busy("The agent is still working on the previous request.")
        info = tools.simulate_airline_cancellation(self.ctx())
        msg = (f"Airline cancelled {info['flight_number']} on {info['date']} (simulated)")
        self._transcript("system", msg, "event")
        content = (f"[SYSTEM EVENT, not from the traveler] The airline cancelled the outbound flight {info['flight_number']} "
                   f"(booking {info['booking_id']}, trip {info['trip_id']}) on {info['date']}. The demo clock is now "
                   f"{self.state.now().strftime('%A %Y-%m-%d %H:%M')} Riyadh time. Start the rescue.")
        return {**info, "run_id": self._launch("rescue", content, lang)}

    def reset(self) -> dict:
        if self._busy():
            raise Busy("Wait for the agent to finish before resetting.")
        return tools.reset_demo(self.ctx())

    # ------------------------------------------------------------ page state
    def snapshot(self) -> dict:
        s = self.state.read()
        ctx = self.ctx()
        tid = tools._latest_trip_id(ctx)
        trip = tools.trip_view(ctx, tid) if tid else None
        plan = tools.build_day_plan(ctx, tid) if trip and trip["status"] in ("Confirmed", "Rescued") else None
        pend = approvals.pending(self.state, self.traveler_id)
        runs = sorted(s["runs"].values(), key=lambda r: r["started"])
        rescue = next((r for r in reversed(runs) if r["kind"] == "rescue"), None)
        sess = s["sessions"].get(SESSION, {})
        return {
            "clock": s["clock"], "trip": trip, "day_plan": plan,
            "pending": pend[0] if len(pend) == 1 else None,
            "can_simulate": bool(trip and trip["status"] == "Confirmed"),
            "busy": any(r["status"] == "running" for r in runs),
            "active_run_id": runs[-1]["run_id"] if runs else None,
            "last_run": runs[-1] if runs else None,
            "rescue_summary": s["flags"].get("rescue_summary"),
            "rescue_seconds": rescue["duration_s"] if rescue else None,
            "transcript": sess.get("transcript", []),
            "traveler": self.data.traveler(self.traveler_id),
            "simulated": True,
        }
