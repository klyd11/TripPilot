"""Backend for the local page that uses the deployed TripPilotAgent on Amazon Bedrock AgentCore Runtime.

The agent runs only on AgentCore. This server relays each chat message there, and turns the page's
buttons into the same chat messages a user could type ("Yes, book it", "Not now",
"Simulate airline cancellation", "Reset demo"); our code on AgentCore records approvals from them.
To draw the trip card and approval card, this server only reads the demo trip and pending action
from the kit's DynamoDB bookings table. It never books, approves or calls the model itself.
AWS credentials stay on this server; the browser never sees them.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime

from botocore.config import Config

from . import approvals, config, extras, tools
from .bookings import DynamoBookings
from .data_access import KitData
from .service import Busy
from .state import DynamoState, LiveSteps

RUNTIME_ARN = os.getenv(
    "TRIPPILOT_AGENT_RUNTIME_ARN",
    "arn:aws:bedrock-agentcore:us-west-2:297391029647:runtime/AgentCoreProject_default_TripPilotAgent-5FZKPEBbHn")
SESSION_FILE = config.ROOT / ".state" / "agentcore_session.txt"
PHRASES = {
    "en": {"confirm_trip": "Yes, book it", "confirm_booking": "Yes, book it", "rebook": "Yes, rebook me",
           "cancel_booking": "Yes, refund me", "cancel_booking_kit": "Yes, cancel it", "cancel_trip": "Yes, cancel it",
           "no": "Not now", "simulate": "Simulate airline cancellation", "reset": "Reset demo"},
    "ar": {"confirm_trip": "نعم، احجز", "confirm_booking": "نعم، احجز", "rebook": "نعم، أعد حجزي",
           "cancel_booking": "نعم، استرد المبلغ", "cancel_booking_kit": "نعم، تابع", "cancel_trip": "نعم، ألغِ الحجز",
           "no": "ليس الآن",
           "simulate": "محاكاة إلغاء شركة الطيران", "reset": "إعادة ضبط العرض"},
}


class RemoteError(Exception):
    pass


class AgentCoreService:
    """Same interface as Service (used by server.py), backed by the deployed agent."""

    def __init__(self, traveler_id: str = config.DEMO_TRAVELER_ID):
        self.traveler_id = traveler_id
        import boto3
        self.client = boto3.client("bedrock-agentcore", region_name=config.REGION,
                                   config=Config(read_timeout=600, connect_timeout=20, retries={"max_attempts": 1}))
        self.data = KitData()
        self.state = DynamoState(traveler_id)
        self.bookings = DynamoBookings()
        self._lock = threading.Lock()
        self.runs: dict[str, dict] = {}
        self.transcript: list[dict] = []
        SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.session = SESSION_FILE.read_text().strip() if SESSION_FILE.exists() else self._new_session()

    def _new_session(self) -> str:
        sid = "trippilot-gitex-" + uuid.uuid4().hex  # 48 characters, reused for the whole demo
        SESSION_FILE.write_text(sid)
        return sid

    def ctx(self) -> tools.Ctx:
        return tools.Ctx(data=self.data, state=self.state, bookings=self.bookings, traveler_id=self.traveler_id)

    # ------------------------------------------------------------ calling AgentCore
    def _invoke(self, text: str, extra: dict | None = None) -> dict:
        body = json.dumps({"prompt": text, "actor_id": self.traveler_id, "format": "json", **(extra or {})}, ensure_ascii=False)
        r = self.client.invoke_agent_runtime(agentRuntimeArn=RUNTIME_ARN, runtimeSessionId=self.session,
                                             payload=body.encode("utf-8"), contentType="application/json",
                                             accept="application/json")
        raw = r["response"].read().decode("utf-8")
        out = json.loads(raw)
        return out if isinstance(out, dict) else {"reply": str(out)}

    @staticmethod
    def _events(run_id: str, res: dict) -> list[dict]:
        """One event per tool call, in order, from the agent's response."""
        steps = list(res.get("steps") or [])
        server = [s for s in steps if s["tool"].endswith("(server)")]
        ours = [s for s in steps if not s["tool"].endswith("(server)")]
        evs = [{"tool": s["tool"].replace(" (server)", ""), "status": s["status"], "summary": s["summary"]} for s in server]
        for t in res.get("tools") or []:
            match = next((s for s in ours if s["tool"] == t["tool"]), None)
            if match:
                ours.remove(match)
                evs.append({"tool": t["tool"], "status": match["status"], "summary": match["summary"]})
            else:
                evs.append({"tool": t["tool"], "status": "ok" if t["status"] == "success" else "failed",
                            "summary": "Kit tool through AgentCore Gateway"})
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        return [{"run_id": run_id, "sequence": i, "time": now, **e} for i, e in enumerate(evs, 1)]

    def _launch(self, kind: str, text: str, shown: str, role: str = "user", extra: dict | None = None) -> dict:
        with self._lock:
            if any(r["status"] == "running" for r in self.runs.values()):
                raise Busy("The agent is still working on the previous request.")
            run_id = "RUN-" + uuid.uuid4().hex[:8].upper()
            self.runs[run_id] = {"run_id": run_id, "kind": kind, "status": "running", "started": time.time(),
                                 "duration_s": None, "reply": None, "error": None, "events": []}
            self.transcript.append({"role": role, "text": shown, "kind": "message"})
        threading.Thread(target=self._execute, args=(run_id, text, extra), daemon=True).start()
        return {"run_id": run_id}

    def _execute(self, run_id: str, text: str, extra: dict | None = None) -> None:
        run = self.runs[run_id]
        try:
            res = self._invoke(text, {**(extra or {}), "run_id": run_id})
            run.update(status="done", reply=res.get("reply"), events=self._live(run_id) or self._events(run_id, res),
                       duration_s=res.get("seconds"), kind=res.get("kind") or run["kind"])
            self.transcript.append({"role": "assistant", "text": res.get("reply") or "", "kind": "message"})
        except Exception as e:  # report plainly, never invent a result
            run.update(status="error", error=f"{type(e).__name__}: {e}", duration_s=round(time.time() - run["started"], 1))
            self.transcript.append({"role": "system", "text": f"The AgentCore agent could not answer: {type(e).__name__}: {e}",
                                    "kind": "error"})

    # ------------------------------------------------------------ the page's actions (all become chat messages)
    def chat(self, text: str, lang: str = "en") -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("Message is empty")
        return self._launch("chat", text, text)

    def approve(self, pending_id: str | None, lang: str = "en") -> dict:
        p = approvals.pending(self.state, self.traveler_id)
        if len(p) != 1:
            raise approvals.ApprovalError("Nothing is waiting for approval.")
        phrase = PHRASES.get(lang, PHRASES["en"]).get(p[0]["action"], PHRASES[lang if lang in PHRASES else "en"]["confirm_trip"])
        return self._launch("approval", phrase, phrase)

    def scan(self, image_b64: str, media_type: str, lang: str = "en") -> dict:
        """A photo of an airline notice. The agent on AgentCore reads it; this server does not store it."""
        shown = "صورة إشعار شركة الطيران" if lang == "ar" else "Photo of the airline notice"
        return self._launch("scan", "", shown, extra={"image_b64": image_b64, "media_type": media_type, "lang": lang})

    def _live(self, run_id: str) -> list[dict]:
        """Steps the agent has written to DynamoDB so far for this run."""
        try:
            steps = LiveSteps(self.traveler_id, run_id, self.state._table).read()
        except Exception:  # the final response still carries the steps
            return []
        return [{"run_id": run_id, "sequence": i, **s} for i, s in enumerate(steps, 1)]

    def reject(self, lang: str = "en") -> dict:
        phrase = PHRASES.get(lang, PHRASES["en"])["no"]
        return self._launch("chat", phrase, phrase)

    def simulate_cancellation(self, lang: str = "en") -> dict:
        phrase = PHRASES.get(lang, PHRASES["en"])["simulate"]
        return self._launch("rescue", phrase, phrase)

    def reset(self) -> dict:
        if any(r["status"] == "running" for r in self.runs.values()):
            raise Busy("Wait for the agent to finish before resetting.")
        res = self._invoke(PHRASES["en"]["reset"])
        with self._lock:
            self.session = self._new_session()
            self.runs.clear()
            self.transcript.clear()
        return {"reply": res.get("reply"), "clock": res.get("clock")}

    def run_status(self, run_id: str, after: int = 0) -> dict:
        r = self.runs.get(run_id)
        if not r:
            return {"run_id": run_id, "status": "unknown", "events": []}
        events = self._live(run_id) if r["status"] == "running" else r["events"]
        return {**{k: v for k, v in r.items() if k != "events"}, "events": [e for e in events if e["sequence"] > after]}

    # ------------------------------------------------------------ page state, read from DynamoDB
    def snapshot(self) -> dict:
        ctx = self.ctx()
        s = self.state.read()
        tid = tools._latest_trip_id(ctx)
        try:
            trip = tools.trip_view(ctx, tid) if tid else None
        except tools.ToolError:  # a reset removed the bookings between the two reads
            tid = trip = None
        pend = approvals.pending(self.state, self.traveler_id)
        runs = sorted(self.runs.values(), key=lambda r: r["started"])
        rescue = next((r for r in reversed(runs) if r["kind"] == "rescue" and r["status"] == "done"), None)
        busy = any(r["status"] == "running" for r in runs)
        return {
            "clock": s["clock"], "trip": trip,
            "day_plan": tools.build_day_plan(ctx, tid) if trip and trip["status"] in ("Confirmed", "Rescued") else None,
            "pending": pend[0] if len(pend) == 1 else None,
            "can_simulate": bool(trip and trip["status"] == "Confirmed"), "busy": busy,
            "active_run_id": runs[-1]["run_id"] if runs else None,
            "last_run": {k: v for k, v in runs[-1].items() if k != "events"} if runs else None,
            "rescue_summary": s["flags"].get("rescue_summary"),
            "rescue_seconds": rescue["duration_s"] if rescue else None,
            "transcript": list(self.transcript), "traveler": self.data.traveler(self.traveler_id),
            **extras.page_extras(ctx, s["flags"], trip),
            "simulated": True, "backend": "agentcore",
        }
