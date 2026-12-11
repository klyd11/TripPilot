"""Step 1 bug fixes: no double bookings, one-time approvals, idempotent rebooking."""
import threading

import pytest

from conftest import HOTEL, RET_FLIGHT, approve_and_confirm, hold
from trippilot import approvals, tools
from trippilot.service import Service


def _confirmed(ctx):
    return [b for b in ctx.bookings.list_for("TRV-03") if b["status"] == "CONFIRMED"]


def test_confirming_twice_gives_one_booking(ctx):
    trip = approve_and_confirm(ctx)
    again = tools.confirm_trip(ctx, trip)
    assert again["already_booked"] is True and again["booking_reference"] == trip
    assert len(_confirmed(ctx)) == 3
    assert len({b["trip_id"] for b in ctx.bookings.list_for("TRV-03")}) == 1


def test_two_confirmations_at_the_same_moment_give_one_booking(ctx):
    v = hold(ctx)
    approvals.approve(ctx.state, "TRV-03")
    out, start = [], threading.Barrier(2)

    def go():
        start.wait()
        try:
            out.append(tools.confirm_trip(ctx, v["trip_id"]))
        except tools.ToolError as e:
            out.append(e)
    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(_confirmed(ctx)) == 3
    assert sum(1 for r in out if isinstance(r, dict) and not r.get("already_booked")) == 1


def test_conditional_write_refuses_a_stale_status(ctx):
    v = hold(ctx)
    b = ctx.bookings.list_for("TRV-03")[0]
    assert ctx.bookings.transition(b["booking_id"], "HELD", {**b, "status": "CONFIRMED"})
    assert not ctx.bookings.transition(b["booking_id"], "HELD", {**b, "status": "CONFIRMED"})


def test_asking_to_book_again_after_confirmation_creates_nothing(ctx):
    trip = approve_and_confirm(ctx)
    r = tools.hold_trip(ctx, "FL-RUH-DXB-2", "2026-12-07", *RET_FLIGHT, *HOTEL)
    assert r["already_booked"] is True and r["trip_id"] == trip
    assert len(ctx.bookings.list_for("TRV-03")) == 3
    assert approvals.pending(ctx.state, "TRV-03") == []


def test_identical_hold_is_reused(ctx):
    a = hold(ctx)
    b = hold(ctx)
    assert b["trip_id"] == a["trip_id"] and b["reused_existing_hold"]
    assert len(ctx.bookings.list_for("TRV-03")) == 3
    assert len(approvals.pending(ctx.state, "TRV-03")) == 1


def test_changed_request_releases_the_old_hold(ctx):
    a = hold(ctx)
    b = tools.hold_trip(ctx, "FL-RUH-DXB-1", "2026-12-07", *RET_FLIGHT, *HOTEL)
    assert b["trip_id"] != a["trip_id"]
    st = {x["booking_id"]: x["status"] for x in ctx.bookings.list_for("TRV-03") if x["trip_id"] == a["trip_id"]}
    assert set(st.values()) == {"RELEASED"}
    assert [p["target_id"] for p in approvals.pending(ctx.state, "TRV-03")] == [b["trip_id"]]


def test_readonly_turn_creates_no_hold_and_no_approval(ctx):
    ctx.readonly = True
    with pytest.raises(tools.ToolError, match="Nothing is waiting for approval"):
        hold(ctx)
    assert ctx.bookings.list_for("TRV-03") == [] and approvals.pending(ctx.state, "TRV-03") == []


def test_yes_book_it_with_nothing_pending_records_no_approval(kit, tmp_path):
    from trippilot.bookings import MemoryBookings
    from trippilot.state import State
    svc = Service(state=State(tmp_path / "s.json"), bookings=MemoryBookings(), data=kit, bedrock=object())
    svc._launch = lambda kind, content, lang, readonly=False: (svc.__dict__.setdefault("calls", []).append((content, readonly)), "RUN-X")[1]
    svc.chat("Yes, book it", "en")
    content, readonly = svc.calls[0]
    assert readonly is True and "No approval was recorded" in content
    assert svc.state.read()["approvals"] == [] and svc.state.read()["pending"] == []


def _cancelled(ctx):
    approve_and_confirm(ctx)
    return tools.simulate_airline_cancellation(ctx)["booking_id"]


def test_rebooking_without_approval_fails(ctx):
    bid = _cancelled(ctx)
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")


def test_approving_the_rebooking_twice_rebooks_once(ctx):
    bid = _cancelled(ctx)
    tools.propose_rebooking(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    approvals.approve(ctx.state, "TRV-03")
    first = tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    with pytest.raises(approvals.ApprovalError):  # the button pressed twice: nothing is pending any more
        approvals.approve(ctx.state, "TRV-03")
    second = tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    assert second["already_rebooked"] and second["new_booking_id"] == first["new_booking_id"]
    ls = [b for b in ctx.bookings.list_for("TRV-03") if b["type"] == "flight" and b["flight_number"] == "LS 401"]
    assert len(ls) == 1


def test_reset_allows_a_new_booking(ctx):
    approve_and_confirm(ctx)
    tools.reset_demo(ctx)
    trip = approve_and_confirm(ctx)
    assert len(_confirmed(ctx)) == 3 and {b["trip_id"] for b in _confirmed(ctx)} == {trip}
