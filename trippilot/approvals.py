"""Approval records. Only server code calls approve(). The model has no tool for it.

A pending action is what the agent proposes. An approval is created when the user presses
the approve button, or sends an explicit approval message while exactly one action is pending.
An approval binds to the exact action, target, total and parameters, and works once.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

from .state import State


class ApprovalError(Exception):
    """Raised by money-moving tools when no matching approval exists."""


def _params_key(params: dict | None) -> str:
    return json.dumps(params or {}, sort_keys=True, ensure_ascii=False)


def propose(state: State, traveler_id: str, action: str, target_id: str, total: str,
            params: dict | None, card: dict) -> dict:
    """Register what the agent wants to do. Replaces any older pending action (one at a time)."""
    rec = {
        "pending_id": "PA-" + uuid.uuid4().hex[:8].upper(), "traveler_id": traveler_id,
        "action": action, "target_id": target_id, "total": total,
        "params": params or {}, "card": card, "created_at": datetime.now().isoformat(timespec="seconds"),
    }

    def fn(d):
        d["pending"] = [p for p in d["pending"] if p["traveler_id"] != traveler_id]
        d["pending"].append(rec)
    state.mutate(fn)
    return rec


def pending(state: State, traveler_id: str) -> list[dict]:
    return [p for p in state.read()["pending"] if p["traveler_id"] == traveler_id]


def approve(state: State, traveler_id: str, pending_id: str | None = None) -> dict:
    """Server-only. Turns the single pending action into a one-time approval record."""
    def fn(d):
        mine = [p for p in d["pending"] if p["traveler_id"] == traveler_id]
        if pending_id:
            mine = [p for p in mine if p["pending_id"] == pending_id]
        if len(mine) != 1:
            raise ApprovalError("Exactly one pending action is required to approve.")
        p = mine[0]
        d["pending"] = [x for x in d["pending"] if x["pending_id"] != p["pending_id"]]
        rec = {
            "approval_id": "AP-" + uuid.uuid4().hex[:8].upper(), "traveler_id": traveler_id,
            "action": p["action"], "target_id": p["target_id"], "total": p["total"],
            "params": p["params"], "used": False,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        d["approvals"].append(rec)
        return rec
    return state.mutate(fn)


def reject(state: State, traveler_id: str) -> int:
    def fn(d):
        n = len([p for p in d["pending"] if p["traveler_id"] == traveler_id])
        d["pending"] = [p for p in d["pending"] if p["traveler_id"] != traveler_id]
        return n
    return state.mutate(fn)


def consume(state: State, traveler_id: str, action: str, target_id: str, total: str,
            params: dict | None = None) -> dict:
    """Used by confirm/rebook/cancel tools. Fails unless an unused approval matches exactly."""
    def fn(d):
        for a in d["approvals"]:
            if (not a["used"] and a["traveler_id"] == traveler_id and a["action"] == action
                    and a["target_id"] == target_id and a["total"] == total
                    and _params_key(a["params"]) == _params_key(params)):
                a["used"] = True
                return dict(a)
        raise ApprovalError(
            f"No valid approval for {action} on {target_id} with total {total}. "
            "Ask the traveler to approve with the approval card.")
    return state.mutate(fn)


_YES_EN = re.compile(r"^(yes|yep|yeah|ok|okay|sure)\b[\s,.!-]*(please[\s,.!-]*)?"
                     r"(book( it| me)?|confirm( it)?|rebook( it| me)?|go ahead|proceed|do it|refund( it| me)?|cancel( it)?)?[\s.!]*$",
                     re.I)
_YES_AR = re.compile(r"^نعم[\s،,.!]*(من فضلك[\s،,.!]*)?(احجز(ه|ها|هما|هم|لي)?|أكد(ه|ها)?|اكد(ه|ها)?|أعد الحجز|أعد حجزي|تابع|موافق|استرد المبلغ|(ألغ|الغ)\S*( الحجز| الرحلة)?)?[\s.!]*$")
_NO = re.compile(r"^(no|not now|لا|ليس الآن|cancel that)\b", re.I)


def is_explicit_approval(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 40:
        return False
    if _YES_EN.match(t) or _YES_AR.match(t):
        # a bare "yes" is too vague; require a verb that says what is approved
        return bool(re.search(r"book|confirm|rebook|go ahead|proceed|do it|refund|cancel|احجز|أكد|اكد|أعد|تابع|موافق|استرد|ألغ|الغ", t, re.I))
    return False


_CANCEL = re.compile(r"cancel|ألغ|الغ", re.I)
_REFUND = re.compile(r"refund|استرد", re.I)
_BOOK = re.compile(r"book|احجز|أعد", re.I)


def approval_fits(text: str, action: str) -> bool:
    """The words must match the action: "Yes, cancel it" never approves a booking, "Yes, book it" never a cancellation."""
    undo = action in ("cancel_booking", "cancel_booking_kit", "cancel_trip")
    if _CANCEL.search(text or "") or _REFUND.search(text or ""):
        return undo
    return not (undo and _BOOK.search(text or ""))


def is_refusal(text: str) -> bool:
    return bool(_NO.match((text or "").strip()))
