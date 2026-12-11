"""DynamoState: state kept in the bookings table with conditional writes (fake table, no AWS)."""
import copy
import threading

from botocore.exceptions import ClientError

from trippilot import approvals, tools
from trippilot.bookings import MemoryBookings
from trippilot.state import CLOCK_CANCEL, CLOCK_START, DynamoState
from conftest import approve_and_confirm


class FakeTable:
    def __init__(self):
        self.items, self.lock = {}, threading.Lock()

    def get_item(self, Key, ConsistentRead=False):
        with self.lock:
            it = self.items.get(Key["booking_id"])
            return {"Item": copy.deepcopy(it)} if it else {}

    def put_item(self, Item, ConditionExpression=None, ExpressionAttributeValues=None):
        with self.lock:
            cur = self.items.get(Item["booking_id"])
            ok = (cur is None) if ConditionExpression == "attribute_not_exists(booking_id)" else (
                cur is not None and cur.get("version") == ExpressionAttributeValues[":v"])
            if ConditionExpression and not ok:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
            self.items[Item["booking_id"]] = copy.deepcopy(Item)


def _ctx(kit, table):
    return tools.Ctx(data=kit, state=DynamoState("TRV-03", table=table), bookings=MemoryBookings(), traveler_id="TRV-03")


def test_state_round_trip_and_reset_bumps_generation(kit):
    t = FakeTable()
    s = DynamoState("TRV-03", table=t)
    assert s.now() == CLOCK_START
    s.set_now(CLOCK_CANCEL)
    assert DynamoState("TRV-03", table=t).now() == CLOCK_CANCEL
    s.reset()
    assert s.now() == CLOCK_START and s.read()["generation"] == 1
    assert t.items["STATE#trippilot-gitex#TRV-03"]["demo_app"] == "trippilot-gitex-state"


def test_full_booking_flow_with_dynamo_state(kit):
    ctx = _ctx(kit, FakeTable())
    trip = approve_and_confirm(ctx)
    assert tools.confirm_trip(ctx, trip)["already_booked"]
    assert len([b for b in ctx.bookings.list_for("TRV-03") if b["status"] == "CONFIRMED"]) == 3


def test_concurrent_approvals_record_only_one(kit):
    ctx = _ctx(kit, FakeTable())
    approvals.propose(ctx.state, "TRV-03", "confirm_trip", "TRIP-X", "SAR:1.00", {}, {})
    out, gate = [], threading.Barrier(2)

    def go():
        gate.wait()
        try:
            out.append(approvals.approve(DynamoState("TRV-03", table=ctx.state._table), "TRV-03"))
        except approvals.ApprovalError as e:
            out.append(e)
    ts = [threading.Thread(target=go) for _ in range(2)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert sum(1 for r in out if isinstance(r, dict)) == 1
    assert len(ctx.state.read()["approvals"]) == 1
