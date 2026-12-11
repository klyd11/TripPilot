"""Plan B, travel style plans, GITEX visits, drafts and the airline message reader. No model calls."""
import pytest

from tests.conftest import approve_and_confirm, hold, outbound_booking
from trippilot import approvals, extras as X, tools as T

NOTICE = "Gulf Horizon Air: Flight GH 211 Riyadh to Dubai on 7 Dec 2026 at 18:40 has been CANCELLED."


def rescue(ctx):
    tid = approve_and_confirm(ctx)
    T.simulate_airline_cancellation(ctx)
    b = outbound_booking(ctx, tid)
    T.propose_rebooking(ctx, b["booking_id"], "FL-RUH-DXB-1", "2026-12-08")
    approvals.approve(ctx.state, ctx.traveler_id)
    T.rebook_after_airline_cancellation(ctx, b["booking_id"], "FL-RUH-DXB-1", "2026-12-08")
    return tid


def test_backup_plan(ctx):
    p = X.build_backup_plan(ctx, hold(ctx)["trip_id"])
    assert p["backup_count"] == 1 and p["backups"][0]["flight_number"] == "LS 401"
    assert p["backups"][0]["time_before_meeting"] == "4 h 15 min"
    assert p["alternative"]["backup_count"] == 2 and p["alternative"]["price_difference"]["amount"] == -270


def test_plans(ctx):
    r = X.compare_trip_plans(ctx, "relaxed", 4500)
    s, b, p = r["plans"]
    assert r["recommended"] == "balanced" and b["recommended"]
    assert [round(x["total"]["amount"]) for x in (s, b, p)] == [3741, 4011, 5890]
    assert not p["within_budget"] and not p["within_policy"] and s["within_budget"]
    assert X.compare_trip_plans(ctx, "packed", 4500)["recommended"] == "saver"
    assert X.compare_trip_plans(ctx, "relaxed", 1000)["recommended"] is None


def _no_clash(r):
    for v in r["visits"]:
        assert not (v["date"] == "2026-12-08" and v["start"] < "15:00" and v["end"] > "14:00")


def test_visits(ctx):
    hold(ctx)
    r = X.plan_gitex_visits(ctx, ["AI", "fintech"], "relaxed")
    assert r["visits"][0]["name"] == "LedgerLeaf" and len(r["visits"]) == 4
    _no_clash(r)
    p = X.plan_gitex_visits(ctx, ["AI", "fintech"], "packed")
    assert len(p["visits"]) > len(r["visits"])
    _no_clash(p)
    ids = [v["stand_id"] for v in p["visits"]]
    assert len(ids) == len(set(ids))


def test_add_stand_keeps_plan(ctx):
    X.plan_gitex_visits(ctx, "AI and fintech", "relaxed")
    r = X.plan_gitex_visits(ctx, add_stand="MedPulse")
    assert "MedPulse" in [v["name"] for v in r["visits"]] and r["interests"] == ["AI", "fintech"] and not r["moved"]
    with pytest.raises(T.ToolError):
        X.plan_gitex_visits(ctx, add_stand="Not A Stand")


def test_visits_move_and_drafts_after_rescue(ctx):
    hold(ctx)
    X.plan_gitex_visits(ctx, ["AI", "fintech"], "relaxed")
    tid = rescue(ctx)
    r = X.plan_gitex_visits(ctx)
    assert r["moved"] and all(v["start"] >= "11:45" for v in r["visits"] if v["date"] == "2026-12-08")
    _no_clash(r)
    d = X.draft_trip_updates(ctx, tid)
    assert d["sent"] is False and "LS 401" in d["host"]["en"] and "AED 520.00" in d["manager"]["ar"]


def test_drafts_need_a_rebooking(ctx):
    tid = approve_and_confirm(ctx)
    with pytest.raises(T.ToolError):
        X.draft_trip_updates(ctx, tid)


def test_parse_message():
    assert X.parse_airline_message(NOTICE) == {"flight_number": "GH 211", "date": "2026-12-07", "status": "cancelled"}
    assert X.parse_airline_message("تم إلغاء الرحلة GH 211 من الرياض إلى دبي يوم 7 ديسمبر 2026")["date"] == "2026-12-07"
    assert X.parse_airline_message("Please cancel my trip") is None
    assert X.parse_airline_message("Reset demo") is None


def test_message_must_match_booking(ctx):
    m = X.parse_airline_message(NOTICE)
    assert X.match_airline_message(ctx, m)["result"] == "mismatch"  # nothing booked
    approve_and_confirm(ctx)
    assert X.match_airline_message(ctx, {**m, "flight_number": "GH 999"})["result"] == "mismatch"
    assert X.match_airline_message(ctx, {**m, "status": "delayed"})["result"] == "mismatch"
    assert X.match_airline_message(ctx, m)["result"] == "rescue"
    T.simulate_airline_cancellation(ctx)
    assert X.match_airline_message(ctx, m)["result"] == "already_handled"


def test_page_extras(ctx):
    tid = approve_and_confirm(ctx)
    X.build_backup_plan(ctx, tid)
    T.simulate_airline_cancellation(ctx)
    e = X.page_extras(ctx, ctx.state.read()["flags"], T.trip_view(ctx, tid))
    assert [(o["flight_number"], o["makes_meeting"]) for o in e["rescue_options"]] == [("LS 401", True), ("GH 211", False)]
    assert e["backup_plan"]["trip_id"] == tid
