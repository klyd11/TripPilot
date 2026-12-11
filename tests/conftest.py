import pytest

from trippilot import approvals, tools
from trippilot.bookings import MemoryBookings
from trippilot.data_access import KitData
from trippilot.state import State

OUT_FLIGHT = ("FL-RUH-DXB-2", "2026-12-07")   # GH 211
RET_FLIGHT = ("FL-DXB-RUH-1", "2026-12-11")   # GH 212
HOTEL = ("HT-DXB-1", "2026-12-07", "2026-12-11")  # Creekside Pearl


@pytest.fixture(scope="session")
def kit():
    return KitData()


@pytest.fixture
def ctx(kit, tmp_path):
    return tools.Ctx(data=kit, state=State(tmp_path / "state.json"), bookings=MemoryBookings(), traveler_id="TRV-03")


def hold(ctx):
    return tools.hold_trip(ctx, OUT_FLIGHT[0], OUT_FLIGHT[1], RET_FLIGHT[0], RET_FLIGHT[1], *HOTEL)


def approve_and_confirm(ctx):
    v = hold(ctx)
    approvals.approve(ctx.state, ctx.traveler_id)
    tools.confirm_trip(ctx, v["trip_id"])
    return v["trip_id"]


def outbound_booking(ctx, trip_id):
    return next(b for b in ctx.bookings.list_for(ctx.traveler_id)
                if b["trip_id"] == trip_id and b["type"] == "flight" and b["leg"] == "outbound")
