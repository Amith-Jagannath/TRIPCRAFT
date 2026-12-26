#!/usr/bin/env python3
"""Pick a flight and hotel and fit a trip into its budget.

Usage: python3 budget.py trip.json   (or pipe the JSON on stdin)
Flight and hotel prices are totals for the whole group and trip, taxes included.
Standard library only. Reads one JSON document, prints one JSON result.
"""
import json
import math
import sys
from datetime import date

BUFFER_SHARE = 0.10
HOTEL_SHARE = 0.40
CAP_STEP = 0.70
MAX_REPLANS = 3
MIN_DAILY_SCALE = 0.50


def number(value, label, minimum=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{label} must be {minimum:g} or more")
    return float(value)


def options(trip, key, price_key):
    items = trip.get(key, [])
    if not isinstance(items, list):
        raise ValueError(f"{key} must be a list")
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"{key}[{i}] must be an object")
        number(item.get(price_key), f"{key}[{i}].{price_key}")
        have, want = item.get("currency"), trip.get("currency")
        if have and str(have).upper() != str(want or "").upper():
            raise ValueError(f"{key}[{i}] is in {have} but the budget is in {want}: convert it first")
        if item.get("rating") is not None:
            number(item["rating"], f"{key}[{i}].rating")
    return items


def pick_hotel(hotels, nights, cap):
    """Best-rated hotel whose whole stay fits the cap, otherwise the cheapest."""
    if not hotels or not nights:
        return None
    fits = [h for h in hotels if h["price_total"] <= cap]
    if fits:
        return max(fits, key=lambda h: (h.get("rating") or 0, -h["price_total"]))
    return min(hotels, key=lambda h: h["price_total"])


def plan(trip):
    if not isinstance(trip, dict):
        raise ValueError("input must be a JSON object")
    budget = number(trip.get("budget"), "budget")
    if budget == 0:
        raise ValueError("budget must be more than 0")
    try:
        start = date.fromisoformat(trip["start_date"])
        end = date.fromisoformat(trip["end_date"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("start_date and end_date must be YYYY-MM-DD") from None
    nights = (end - start).days
    if nights < 0:
        raise ValueError("end_date is before start_date")

    flights = options(trip, "flights", "price_total")
    for i, f in enumerate(flights):
        number(f.get("transfer_cost", 0), f"flights[{i}].transfer_cost")
    hotels = options(trip, "hotels", "price_total")
    daily = trip.get("daily_costs")
    if not isinstance(daily, list) or len(daily) != nights + 1:
        raise ValueError(f"daily_costs must have {nights + 1} numbers, one per date")
    daily = [number(c, f"daily_costs[{i}]") for i, c in enumerate(daily)]

    other = options(trip, "other_costs", "amount")
    other_cost = sum(o["amount"] for o in other)
    not_needed = trip.get("not_needed", [])
    if not isinstance(not_needed, list) or any(n not in ("flights", "hotel") for n in not_needed):
        raise ValueError('not_needed can only list "flights" and "hotel"')
    if "flights" in not_needed:
        flights = []
    if "hotel" in not_needed:
        hotels = []

    missing = []
    if not flights and "flights" not in not_needed:
        missing.append("flights")
    if nights and not hotels and "hotel" not in not_needed:
        missing.append("hotel")

    flight = min(flights, key=lambda f: f["price_total"] + f.get("transfer_cost", 0)) if flights else None
    transfer_cost = flight.get("transfer_cost", 0) if flight else 0.0
    flight_cost = flight["price_total"] if flight else 0.0
    buffer = budget * BUFFER_SHARE
    trace = []

    def total_for(hotel_cost, costs):
        return flight_cost + transfer_cost + hotel_cost + sum(costs) + other_cost + buffer

    for attempt in range(MAX_REPLANS + 1):
        cap = budget * HOTEL_SHARE * CAP_STEP ** attempt
        hotel = pick_hotel(hotels, nights, cap)
        hotel_cost = hotel["price_total"] if hotel else 0.0
        over = total_for(hotel_cost, daily) - budget
        label = "Replan %d" % attempt if attempt else "First plan"
        trace.append(f"{label}: hotel limit {cap:.2f}, picked "
                     f"{hotel.get('name', 'unnamed') if hotel else 'no hotel'}, "
                     + (f"over by {over:.2f}" if over > 0.005 else "within budget"))
        if over <= 0.005 or hotel is None or hotel_cost > cap:
            break  # fits, or no cheaper hotel exists

    scale = 1.0
    if over > 0.005 and sum(daily) > 0:
        scale = max(MIN_DAILY_SCALE, 1 - over / sum(daily))
        daily = [c * scale for c in daily]
        over = total_for(hotel_cost, daily) - budget
        trace.append(f"Trimmed daily costs to {scale:.0%}: "
                     + (f"still over by {over:.2f}" if over > 0.005 else "within budget"))

    if over > 0.005:
        status = "over_budget"
    else:
        status = "incomplete" if missing else "within_budget"
    return {
        "status": status,
        "currency": trip.get("currency"),
        "nights": nights,
        "flight": flight,
        "hotel": hotel,
        "costs": {
            "flights": round(flight_cost, 2),
            "transfers": round(transfer_cost, 2),
            "hotel": round(hotel_cost, 2),
            "daily": round(sum(daily), 2),
            "other": round(other_cost, 2),
            "buffer": round(buffer, 2),
            "total": round(total_for(hotel_cost, daily), 2),
        },
        "budget": budget,
        "over_by": round(max(over, 0), 2),
        "left": round(max(-over, 0), 2) + 0.0,  # + 0.0 turns -0.0 into 0.0
        "daily_costs": [round(c, 2) for c in daily],
        "daily_cost_scale": round(scale, 4),
        "missing": missing,
        "trace": trace,
    }


def main():
    try:
        if len(sys.argv) > 1:
            with open(sys.argv[1], encoding="utf-8") as f:
                trip = json.load(f)
        else:
            trip = json.load(sys.stdin)
        result = plan(trip)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
