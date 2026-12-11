"""Tool logic tests. They read the real kit tables and never call the model."""
import pytest

from conftest import HOTEL, OUT_FLIGHT, RET_FLIGHT, approve_and_confirm, hold, outbound_booking
from trippilot import approvals, tools
from trippilot.state import CLOCK_CANCEL, CLOCK_START
from trippilot.timeutil import flight_times, parse_date


# 1
def test_creekside_is_the_only_hotel_that_fits(ctx):
    r = tools.search_hotels(ctx, "DXB", "2026-12-07", "2026-12-11", free_cancellation_required=True)
    assert r["fits_count"] == 1 and r["recommended_hotel_id"] == "HT-DXB-1"
    by = {h["name"]: h for h in r["hotels"]}
    assert "Non-refundable" in by["Marina Lantern Hotel"]["reasons"][0]
    assert "Above the SAR 900 cap" in by["Saffron Dunes Business Suites"]["reasons"][0]
    assert "manager approval" in by["Saffron Dunes Business Suites"]["reasons"][0]
    assert by["Terminal Gate Rest Hotel"]["reasons"][0] == "Fully booked."
    assert r["summary"] == "Checked 4 DXB hotels: 1 fits"


# 2
def test_converted_prices_are_compared_with_the_sar_cap(ctx):
    by = {h["hotel_id"]: h for h in tools.search_hotels(ctx, "DXB", "2026-12-07", "2026-12-11")["hotels"]}
    assert by["HT-DXB-2"]["nightly_in_preferred"] == pytest.approx(1000.68, abs=0.01) and not by["HT-DXB-2"]["within_cap"]
    assert by["HT-DXB-4"]["nightly_in_preferred"] == pytest.approx(704.56, abs=0.01) and by["HT-DXB-4"]["within_cap"]
    assert by["HT-DXB-1"]["nightly_in_preferred"] == pytest.approx(530.97, abs=0.01) and by["HT-DXB-1"]["within_cap"]
    assert all(h["converted_is_indicative"] for h in by.values())


def test_convert_currency_is_labelled_indicative(ctx):
    r = tools.convert_currency(ctx, 520, "AED", "SAR")
    assert r["indicative"] and r["converted"] == pytest.approx(530.97, abs=0.01)


# 3
def test_free_cancellation_date_for_check_in_7_dec_is_5_dec():
    assert tools.free_cancel_deadline("2026-12-07", 2) == "2026-12-05"
    assert tools.free_cancel_deadline("2026-12-07", 0) is None


# 4
def test_ls401_makes_the_meeting_and_gh211_does_not(ctx):
    ls = tools.check_arrival(ctx, "FL-RUH-DXB-1", "2026-12-08")
    assert ls["makes_meeting"] and ls["minutes_before_meeting"] == 255 and ls["time_before_meeting"] == "4 h 15 min"
    gh = tools.check_arrival(ctx, "FL-RUH-DXB-2", "2026-12-08")
    assert not gh["makes_meeting"] and gh["minutes_before_meeting"] < 0
    assert tools.check_arrival(ctx, "FL-RUH-DXB-2", "2026-12-07")["makes_meeting"]


def test_flight_times_respect_time_zones(kit):
    f = kit.flight("FL-RUH-DXB-1")
    dep, arr = flight_times(f, parse_date("2026-12-08"))
    assert int((arr - dep).total_seconds() / 60) == f["duration_min"]


# 5
def test_departed_flights_are_not_offered(ctx):
    ctx.state.set_now(CLOCK_CANCEL)  # 7 Dec 15:00 Riyadh
    r = tools.search_flights(ctx, "RUH", "DXB", "2026-12-07")
    assert [f["flight_number"] for f in r["flights"]] == ["GH 211"]
    assert r["excluded"]["already_departed"] == 1
    with pytest.raises(tools.ToolError):
        tools.hold_trip(ctx, "FL-RUH-DXB-1", "2026-12-07", *RET_FLIGHT, *HOTEL)


# 6
def test_confirming_without_approval_fails(ctx):
    v = hold(ctx)
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.confirm_trip(ctx, v["trip_id"])
    assert all(b["status"] == "HELD" for b in ctx.bookings.list_for("TRV-03"))


def test_an_approval_works_once(ctx):
    v = hold(ctx)
    approvals.approve(ctx.state, "TRV-03")
    tools.confirm_trip(ctx, v["trip_id"])
    b = ctx.bookings.list_for("TRV-03")
    for x in b:  # put it back on hold, then try to reuse the used approval
        x["status"] = "HELD"
        ctx.bookings.put(x)
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.confirm_trip(ctx, v["trip_id"])


def test_an_approval_for_a_different_total_fails(ctx):
    v = hold(ctx)
    approvals.propose(ctx.state, "TRV-03", "confirm_trip", v["trip_id"], "SAR:1.00", {}, {})
    approvals.approve(ctx.state, "TRV-03")
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.confirm_trip(ctx, v["trip_id"])


def test_hold_total_matches_the_brief(ctx):
    v = hold(ctx)
    assert v["totals"]["by_currency"] == {"SAR": 1050.0, "AED": 2900.0}
    assert v["hotel_free_cancel_until"] == "2026-12-05"
    assert v["hold_expires_at"].startswith("2026-12-02T10:00")
    assert v["meeting_check"]["makes_meeting"]


def test_exactly_one_pending_action_is_needed_to_approve(ctx):
    with pytest.raises(approvals.ApprovalError):
        approvals.approve(ctx.state, "TRV-03")


def test_explicit_approval_phrases():
    for ok in ("Yes, book it", "yes book it", "نعم، احجز", "نعم، احجزها", "Yes, rebook it"):
        assert approvals.is_explicit_approval(ok), ok
    for no in ("yes", "what is the price?", "maybe book it later please think about it more", "نعم"):
        assert not approvals.is_explicit_approval(no), no


def test_approval_words_must_match_the_action():
    fits = approvals.approval_fits
    assert fits("Yes, book it", "confirm_trip") and fits("نعم، احجزها", "confirm_trip")
    assert fits("Yes, rebook me", "rebook") and fits("نعم، أعد حجزي", "rebook") and fits("Yes, go ahead", "rebook")
    assert fits("Yes, refund it", "cancel_booking") and fits("نعم، ألغِ الحجز", "cancel_trip") and fits("نعم، تابع", "cancel_booking")
    assert not fits("Yes, cancel it", "confirm_trip") and not fits("نعم، ألغِ الحجز", "confirm_trip")
    assert not fits("Yes, book it", "cancel_trip") and not fits("نعم، استرد المبلغ", "rebook")


# 7
def _rescue(ctx):
    trip = approve_and_confirm(ctx)
    cancelled = tools.simulate_airline_cancellation(ctx)
    return trip, cancelled["booking_id"]


def test_rescue_options_recommend_ls401_and_refund_is_1050(ctx):
    trip, bid = _rescue(ctx)
    r = tools.get_rescue_options(ctx, bid)
    assert r["recommended_flight_id"] == "FL-RUH-DXB-1" and r["recommended_date"] == "2026-12-08"
    assert {(o["flight_number"], o["date"]): o["makes_meeting"] for o in r["options"]} == {
        ("GH 211", "2026-12-08"): False, ("LS 401", "2026-12-08"): True}
    assert r["refund_option"]["amount"] == 1050.0 and r["refund_option"]["currency"] == "SAR"
    assert r["hotel"]["unrecoverable"] == {"amount": 520.0, "currency": "AED", "nights": 1}
    assert r["hotel"]["refund_if_cancelled_now"]["amount"] == 0
    assert r["draft_message_to_hotel"]["sent"] is False


def test_free_rebooking_costs_zero_and_needs_approval(ctx):
    trip, bid = _rescue(ctx)
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    tools.propose_rebooking(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    approvals.approve(ctx.state, "TRV-03")
    r = tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    assert r["before_after"]["extra_flight_cost"] == {"amount": 0.0, "currency": "SAR"}
    assert r["before_after"]["after"]["time_before_meeting"] == "4 h 15 min"
    assert r["before_after"]["hotel_unrecoverable"]["amount"] == 520.0
    assert r["trip"]["status"] == "Rescued" and r["trip"]["totals"]["by_currency"]["SAR"] == 1050.0
    assert any("LS 401" in i["text"] for d in r["day_plan"]["days"] for i in d["items"])


def test_rebooking_to_a_different_flight_than_approved_fails(ctx):
    trip, bid = _rescue(ctx)
    tools.propose_rebooking(ctx, bid, "FL-RUH-DXB-1", "2026-12-08")
    approvals.approve(ctx.state, "TRV-03")
    with pytest.raises(tools.ToolError, match="No valid approval"):
        tools.rebook_after_airline_cancellation(ctx, bid, "FL-RUH-DXB-2", "2026-12-08")


def test_refund_choice_returns_1050_after_approval(ctx):
    trip, bid = _rescue(ctx)
    tools.propose_refund(ctx, bid)
    approvals.approve(ctx.state, "TRV-03")
    r = tools.cancel_booking(ctx, bid)
    assert r["refund"]["amount"] == 1050.0 and r["refund"]["currency"] == "SAR"


# 8
def test_hotel_refund_on_7_dec_is_zero(ctx):
    h = next(b for b in hold_bookings(ctx) if b["type"] == "hotel")
    assert tools.hotel_refund(h, "2026-12-07") == 0
    assert tools.hotel_refund(h, "2026-12-05") == pytest.approx(2080)


def hold_bookings(ctx):
    hold(ctx)
    return ctx.bookings.list_for("TRV-03")


# privacy
def test_other_travelers_bookings_are_invisible(ctx, kit):
    trip = approve_and_confirm(ctx)
    bid = outbound_booking(ctx, trip)["booking_id"]
    other = tools.Ctx(data=kit, state=ctx.state, bookings=ctx.bookings, traveler_id="TRV-01")
    with pytest.raises(tools.ToolError, match="not found"):
        tools.get_booking(other, bid)
    assert tools.get_my_trip(other)["trip"] is None


def test_simulated_cancellation_needs_a_confirmed_trip(ctx):
    hold(ctx)
    with pytest.raises(tools.ToolError):
        tools.simulate_airline_cancellation(ctx)


# 9
def test_reset_restores_the_start_state(ctx):
    _rescue(ctx)
    assert ctx.state.now() == CLOCK_CANCEL
    out = tools.reset_demo(ctx)
    assert out["removed_bookings"] == 3  # two flights and one hotel

    s = ctx.state.read()
    assert ctx.state.now() == CLOCK_START
    assert not s["pending"] and not s["approvals"] and not s["events"] and not s["cancelled_flights"] and not s["flags"]
    assert ctx.bookings.list_for("TRV-03") == []
    assert tools.search_flights(ctx, "RUH", "DXB", "2026-12-07")["summary"].endswith("(LS 401 06:50, GH 211 18:40)")


def test_day_plan_uses_only_booking_and_event_data(ctx):
    trip = approve_and_confirm(ctx)
    plan = tools.build_day_plan(ctx, trip)
    assert [d["date"] for d in plan["days"]] == ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    text = str(plan)
    assert "Customer meeting (sample data)" in text and "invitation only" in text
