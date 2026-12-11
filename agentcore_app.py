"""Amazon Bedrock AgentCore Runtime entrypoint for TripPilot.

Implements the AgentCore HTTP contract (POST /invocations, GET /ping on port 8080) with the
standard library only, and wraps the existing Service. The agent and its 17 tools are unchanged.

Payload: {"action": "chat|approve|reject|simulate_cancellation|reset|get_state|run_status", ...}
"approve" is a server action triggered by the user's button or explicit message. It is not an
agent tool, so the model can never call it.
"""
from __future__ import annotations

import json
import os
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("TRIPPILOT_STATE_FILE", "/tmp/trippilot/state.json")
os.environ.setdefault("TRIPPILOT_BOOKINGS_BACKEND", "dynamodb")

from trippilot import approvals, tools  # noqa: E402
from trippilot.service import Busy, Service  # noqa: E402

_svc: Service | None = None


def svc() -> Service:
    global _svc
    if _svc is None:
        _svc = Service()
    return _svc


def _result(run_id: str | None, wait: bool) -> dict:
    s = svc()
    out: dict = {"run_id": run_id}
    if run_id and wait:
        r = s.wait(run_id, timeout=600)
        out.update(status=r["status"], reply=r.get("reply"), error=r.get("error"), duration_s=r.get("duration_s"),
                   steps=[{k: e[k] for k in ("sequence", "tool", "status", "summary")} for e in r["events"]])
    snap = s.snapshot()
    out.update(trip=snap["trip"], pending=snap["pending"], clock=snap["clock"], rescue_summary=snap["rescue_summary"])
    return out


def handle(p: dict) -> dict:
    s, action, lang, wait = svc(), p.get("action"), p.get("lang", "en"), bool(p.get("wait"))
    if action == "chat":
        return {**s.chat(p.get("message", ""), lang), **_result(None, False)} if not wait else _result(s.chat(p.get("message", ""), lang)["run_id"], True)
    if action == "approve":
        return _result(s.approve(p.get("pending_id"), lang)["run_id"], wait)
    if action == "reject":
        return {**s.reject(lang), **_result(None, False)}
    if action == "simulate_cancellation":
        return _result(s.simulate_cancellation(lang)["run_id"], wait)
    if action == "reset":
        return {"reset": s.reset(), **_result(None, False)}
    if action == "get_state":
        return s.snapshot()
    if action == "run_status":
        return s.run_status(p.get("run_id", ""), int(p.get("after", 0)))
    raise ValueError(f"Unknown action {action!r}")


class H(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/ping"):
            busy = _svc is not None and _svc._busy()
            return self._send(200, {"status": "HealthyBusy" if busy else "Healthy"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/invocations"):
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n) or b"{}")
            self._send(200, handle(payload))
        except Busy as e:
            self._send(200, {"error": str(e), "code": "busy"})
        except (ValueError, approvals.ApprovalError, tools.ToolError) as e:
            self._send(200, {"error": str(e), "code": "bad_request"})
        except Exception as e:  # report plainly, never invent a result
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
