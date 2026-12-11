import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import boto3
REGION = "us-west-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
kb = boto3.client("bedrock-agent-runtime", region_name=REGION)
def _p(n): return ssm.get_parameter(Name=n)["Parameter"]["Value"]
FLIGHTS = ddb.Table(_p("/app/workshop/trippilot/flights-table"))
HOTELS = ddb.Table(_p("/app/workshop/trippilot/hotels-table"))
TRAVELERS = ddb.Table(_p("/app/workshop/trippilot/travelers-table"))
BOOKINGS = ddb.Table(_p("/app/workshop/trippilot/bookings-table"))
try:
    KB_ID = _p("/app/workshop/trippilot/knowledge-base-id")
except ssm.exceptions.ParameterNotFound:
    KB_ID = ""
# Indicative USD value of one unit of each currency, for the workshop only (not live rates).
USD_PER = {"USD": 1.0, "AED": 0.2723, "SAR": 0.2667, "QAR": 0.2747, "GBP": 1.27, "EUR": 1.08,
           "SGD": 0.74, "INR": 0.012, "EGP": 0.0205, "TRY": 0.031}
def handler(event, context):
    # The Gateway passes "<target>___<tool>" in the client context; strip the target prefix.
    raw = context.client_context.custom["bedrockAgentCoreToolName"]
    tool = raw.split("___")[-1] if "___" in raw else raw.split("__")[-1]
    return _plain(TOOLS[tool](**event))
def _plain(v):
    """DynamoDB returns Decimal; turn it back into plain JSON numbers."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v
def _ddb(v):
    """Plain values to DynamoDB-safe values (floats become Decimal)."""
    return json.loads(json.dumps(_plain(v)), parse_float=Decimal)
def _scan(table):
    items, kw = [], {}
    while True:
        page = table.scan(**kw)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return items
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
def _day(s):
    return date.fromisoformat(str(s)[:10])
def _usd(amount, currency):
    return float(amount) * USD_PER.get(str(currency).upper(), 1.0)
def convert_currency(amount, from_currency, to_currency):
    f, t = str(from_currency).upper(), str(to_currency).upper()
    if f not in USD_PER or t not in USD_PER:
        return {"error": f"unsupported currency; supported: {', '.join(sorted(USD_PER))}"}
    return {"amount": round(float(amount) * USD_PER[f] / USD_PER[t], 2), "currency": t,
            "indicative": True}
def search_flights(origin, destination, date, cabin="economy", passengers=1):
    d, cabin, pax = _day(date), str(cabin).lower(), int(passengers)
    out = []
    for f in _scan(FLIGHTS):
        if f["origin"] != str(origin).upper() or f["destination"] != str(destination).upper():
            continue
        if str(d.isoweekday()) not in str(f.get("days", "1234567")):
            continue
        c = f.get("cabins", {}).get(cabin)
        if not c:
            continue
        out.append({"flight_id": f["flight_id"], "airline": f["airline"], "flight_number": f["flight_number"],
                    "date": d.isoformat(), "depart": f["depart_time"], "arrive": f["arrive_time"],
                    "arrive_next_day": int(f.get("arrive_day_offset", 0)) > 0,
                    "duration_min": f["duration_min"], "stops": f.get("stops", 0), "cabin": cabin,
                    "fare_per_person": c["fare"], "total": float(c["fare"]) * pax, "currency": f["currency"],
                    "refundable": bool(c.get("refundable", False)), "change_fee": c.get("change_fee", 0),
                    "baggage_kg": f.get("baggage_kg", {}).get(cabin),
                    "available": int(c.get("seats", 0)) >= pax})
    out.sort(key=lambda x: (not x["available"], _usd(x["total"], x["currency"])))
    return {"origin": str(origin).upper(), "destination": str(destination).upper(), "date": d.isoformat(),
            "options": out[:6]}
def search_hotels(city_code, check_in, check_out, guests=1, max_nightly_rate=0, currency=""):
    ci, co = _day(check_in), _day(check_out)
    nights = (co - ci).days
    if nights <= 0:
        return {"error": "check_out must be after check_in"}
    out = []
    for h in _scan(HOTELS):
        if h["city_code"] != str(city_code).upper():
            continue
        rate = float(h["nightly_rate"])
        if float(max_nightly_rate or 0) > 0:
            cap_cur = str(currency or h["currency"]).upper()
            if _usd(rate, h["currency"]) > _usd(max_nightly_rate, cap_cur):
                continue
        fcd = int(h.get("free_cancel_days", 0))
        out.append({"hotel_id": h["hotel_id"], "name": h["name"], "city": h.get("city"),
                    "area": h.get("area"), "stars": h.get("stars"), "nightly_rate": rate,
                    "nights": nights, "total": round(rate * nights, 2), "currency": h["currency"],
                    "refundable": fcd > 0,
                    "free_cancellation_until": (ci - timedelta(days=fcd)).isoformat() if fcd else None,
                    "breakfast_included": bool(h.get("breakfast_included", False)),
                    "amenities": h.get("amenities", []), "available": int(h.get("rooms_available", 0)) > 0})
    out.sort(key=lambda x: (not x["available"], _usd(x["total"], x["currency"])))
    return {"city_code": str(city_code).upper(), "check_in": ci.isoformat(), "check_out": co.isoformat(),
            "guests": int(guests), "options": out[:6]}
def get_traveler_profile(traveler_id):
    item = TRAVELERS.get_item(Key={"traveler_id": str(traveler_id)}).get("Item")
    return item or {"error": f"traveler {traveler_id} not found"}
def _to(amount, currency, target):
    return round(_usd(amount, currency) / USD_PER.get(str(target).upper(), 1.0), 2)
def hold_booking(traveler_id, flight_id="", flight_date="", cabin="economy", hotel_id="", check_in="",
                 check_out=""):
    traveler = TRAVELERS.get_item(Key={"traveler_id": str(traveler_id)}).get("Item")
    if not traveler:
        return {"error": f"traveler {traveler_id} not found"}
    if not flight_id and not hotel_id:
        return {"error": "give a flight_id, a hotel_id, or both"}
    pay_cur = traveler.get("preferred_currency", "USD")
    items, flags, total = [], [], 0.0
    if flight_id:
        f = FLIGHTS.get_item(Key={"flight_id": flight_id}).get("Item")
        if not f:
            return {"error": f"flight {flight_id} not found"}
        d, cabin = _day(flight_date), str(cabin).lower()
        if str(d.isoweekday()) not in str(f.get("days", "1234567")):
            return {"error": f"{flight_id} does not operate on {d.isoformat()}"}
        c = f.get("cabins", {}).get(cabin)
        if not c or int(c.get("seats", 0)) < 1:
            return {"error": f"no {cabin} seats on {flight_id}"}
        policy = traveler.get("cabin_policy", "economy")
        if cabin != "economy" and not (policy == "business_over_6h" and int(f["duration_min"]) > 360):
            flags.append(f"{cabin} on {flight_id} is outside the travel policy and needs manager approval")
        total += _to(c["fare"], f["currency"], pay_cur)
        items.append({"type": "flight", "flight_id": flight_id, "date": d.isoformat(), "cabin": cabin,
                      "price": float(c["fare"]), "currency": f["currency"],
                      "refundable": bool(c.get("refundable", False)), "change_fee": c.get("change_fee", 0)})
    if hotel_id:
        h = HOTELS.get_item(Key={"hotel_id": hotel_id}).get("Item")
        if not h:
            return {"error": f"hotel {hotel_id} not found"}
        ci, co = _day(check_in), _day(check_out)
        nights = (co - ci).days
        if nights <= 0:
            return {"error": "check_out must be after check_in"}
        if int(h.get("rooms_available", 0)) < 1:
            return {"error": f"no rooms available at {hotel_id}"}
        cap = float(traveler.get("hotel_cap_per_night", 0))
        nightly = _to(h["nightly_rate"], h["currency"], pay_cur)
        if cap and nightly > cap:
            flags.append(f"{hotel_id} at {nightly} {pay_cur} a night is above the {cap} {pay_cur} cap")
        fcd = int(h.get("free_cancel_days", 0))
        total += round(nightly * nights, 2)
        items.append({"type": "hotel", "hotel_id": hotel_id, "check_in": ci.isoformat(),
                      "check_out": co.isoformat(), "nights": nights,
                      "price": round(float(h["nightly_rate"]) * nights, 2), "currency": h["currency"],
                      "free_cancellation_until": (ci - timedelta(days=fcd)).isoformat() if fcd else None})
    now = datetime.now(timezone.utc)
    booking = {"booking_id": "BK-" + uuid.uuid4().hex[:8].upper(), "traveler_id": str(traveler_id),
               "status": "HELD", "items": items, "total": round(total, 2), "currency": pay_cur,
               "policy_flags": flags, "created_at": now.isoformat(timespec="seconds"),
               "hold_expires_at": (now + timedelta(hours=24)).isoformat(timespec="seconds")}
    BOOKINGS.put_item(Item=_ddb(booking))
    return booking
def get_booking(booking_id):
    item = BOOKINGS.get_item(Key={"booking_id": str(booking_id)}).get("Item")
    return item or {"error": f"booking {booking_id} not found"}
def _set_status(booking_id, status):
    BOOKINGS.update_item(Key={"booking_id": booking_id}, UpdateExpression="SET #s=:s",
                         ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":s": status})
def confirm_booking(booking_id):
    b = BOOKINGS.get_item(Key={"booking_id": str(booking_id)}).get("Item")
    if not b:
        return {"error": f"booking {booking_id} not found"}
    if b["status"] != "HELD":
        return {"error": f"booking {booking_id} is {b['status']}, not HELD"}
    if datetime.fromisoformat(b["hold_expires_at"]) < datetime.now(timezone.utc):
        _set_status(b["booking_id"], "EXPIRED")
        return {"error": f"the hold on {booking_id} expired; search and hold again"}
    _set_status(b["booking_id"], "CONFIRMED")
    return {"booking_id": b["booking_id"], "status": "CONFIRMED", "total": b["total"],
            "currency": b["currency"], "policy_flags": b.get("policy_flags", [])}
def cancel_booking(booking_id):
    b = BOOKINGS.get_item(Key={"booking_id": str(booking_id)}).get("Item")
    if not b:
        return {"error": f"booking {booking_id} not found"}
    if b["status"] in ("CANCELLED", "EXPIRED"):
        return {"error": f"booking {booking_id} is already {b['status']}"}
    refunds, today = [], date.today()
    for it in b.get("items", []):
        if b["status"] == "HELD":
            refunds.append({"type": it["type"], "refund": "nothing was charged; the hold is released"})
        elif it["type"] == "flight":
            refunds.append({"type": "flight", "refund": float(it["price"]) if it.get("refundable") else 0,
                            "currency": it["currency"]})
        else:
            until = it.get("free_cancellation_until")
            free = bool(until) and today <= date.fromisoformat(until)
            refunds.append({"type": "hotel", "refund": float(it["price"]) if free else 0,
                            "currency": it["currency"]})
    _set_status(b["booking_id"], "CANCELLED")
    return {"booking_id": b["booking_id"], "status": "CANCELLED", "refunds": refunds}
def search_travel_policies(query):
    if not KB_ID:
        return {"error": "the TripPilot knowledge base is not provisioned in this account; answer from general knowledge and say so"}
    res = kb.retrieve(knowledgeBaseId=KB_ID, retrievalQuery={"text": str(query)},
                      retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 4}})
    return {"passages": [{"text": r["content"]["text"][:900],
                          "source": r.get("location", {}).get("s3Location", {}).get("uri", "")}
                         for r in res.get("retrievalResults", [])]}
TOOLS = {"search_flights": search_flights, "search_hotels": search_hotels,
         "get_traveler_profile": get_traveler_profile, "convert_currency": convert_currency,
         "hold_booking": hold_booking, "confirm_booking": confirm_booking,
         "cancel_booking": cancel_booking, "get_booking": get_booking,
         "search_travel_policies": search_travel_policies}
