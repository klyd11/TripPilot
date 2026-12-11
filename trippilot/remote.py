"""Backend client for the deployed agent on Amazon Bedrock AgentCore Runtime.

The web server uses this instead of the in-process Service when TRIPPILOT_AGENT_RUNTIME_ARN is set.
AWS credentials stay on the server; the browser never sees them. One session id (>= 33 chars) is
reused for the whole demo so requests reach the same session; Reset starts a new one.
"""
from __future__ import annotations

import json
import os
import threading
import uuid

from . import config
from .service import Busy

SESSION_FILE = config.ROOT / ".state" / "agentcore_session.txt"


class RemoteError(Exception):
    pass


class RemoteService:
    def __init__(self, arn: str | None = None):
        self.arn = arn or os.environ["TRIPPILOT_AGENT_RUNTIME_ARN"]
        self.client = config.client("bedrock-agentcore")
        self._lock = threading.Lock()
        SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
        self.session = SESSION_FILE.read_text().strip() if SESSION_FILE.exists() else self._new_session()

    def _new_session(self) -> str:
        sid = "trippilot-demo-" + uuid.uuid4().hex  # 47 characters
        SESSION_FILE.write_text(sid)
        return sid

    def call(self, payload: dict) -> dict:
        r = self.client.invoke_agent_runtime(agentRuntimeArn=self.arn, runtimeSessionId=self.session,
                                             payload=json.dumps(payload).encode("utf-8"), contentType="application/json",
                                             accept="application/json")
        body = json.loads(r["response"].read())
        if body.get("code") == "busy":
            raise Busy(body["error"])
        if body.get("error"):
            raise RemoteError(body["error"])
        return body

    # same interface as Service, as used by server.py
    def snapshot(self):
        return self.call({"action": "get_state"})

    def chat(self, text, lang="en"):
        return self.call({"action": "chat", "message": text, "lang": lang})

    def run_status(self, run_id, after=0):
        return self.call({"action": "run_status", "run_id": run_id, "after": after})

    def approve(self, pending_id, lang="en"):
        return self.call({"action": "approve", "pending_id": pending_id, "lang": lang})

    def reject(self, lang="en"):
        return self.call({"action": "reject", "lang": lang})

    def simulate_cancellation(self, lang="en"):
        return self.call({"action": "simulate_cancellation", "lang": lang})

    def reset(self):
        out = self.call({"action": "reset"})
        with self._lock:
            self.session = self._new_session()
        return out.get("reset", out)
