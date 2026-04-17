"""
Production-grade ETA service for ChittoorEats.

Uses Google Maps Distance Matrix API for road-based travel time.
Falls back to Haversine/speed model when the API is unavailable.
"""
import math
import httpx
from datetime import datetime, timezone
from typing import Optional
from app.config import settings
from app.services.delivery import haversine_distance

# Alias used by partner.py and other callers
def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Returns distance in km between two lat/lng points."""
    return haversine_distance(lat1, lng1, lat2, lng2)

async def _road_duration_secs(olat: float, olng: float, dlat: float, dlng: float) -> Optional[float]:
    """Return road travel time in seconds, or None if Google Maps is unavailable."""
    result = await _gmaps_road_eta(olat, olng, dlat, dlng)
    if result:
        return result["duration_mins"] * 60
    return None

GMAPS_KEY = settings.GOOGLE_MAPS_API_KEY

# City-level average speeds (km/h) for Chittoor urban/peri-urban area
AVG_SPEED_CITY = 22      # dense city roads
AVG_SPEED_OUTSKIRT = 32  # wider roads / outskirts
TORTUOSITY_FACTOR = 1.35  # road distance ≈ 1.35 × straight-line distance


async def _gmaps_road_eta(olat: float, olng: float, dlat: float, dlng: float) -> Optional[dict]:
    """Call Google Maps Distance Matrix API. Returns None on any error."""
    if not GMAPS_KEY:
        return None
    try:
        url = "https://maps.googleapis.com/maps/api/distancematrix/json"
        params = {
            "origins": f"{olat},{olng}",
            "destinations": f"{dlat},{dlng}",
            "mode": "driving",
            "departure_time": "now",
            "traffic_model": "best_guess",
            "key": GMAPS_KEY,
        }
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await client.get(url, params=params)
            data = r.json()
        el = data["rows"][0]["elements"][0]
        if el["status"] != "OK":
            return None
        # Prefer duration_in_traffic when available
        dur_secs = el.get("duration_in_traffic", el["duration"])["value"]
        dist_m = el["distance"]["value"]
        return {
            "duration_mins": round(dur_secs / 60, 1),
            "distance_km": round(dist_m / 1000, 2),
            "via_road": True,
        }
    except Exception:
        return None


def _fallback_eta(olat: float, olng: float, dlat: float, dlng: float) -> dict:
    """Haversine straight-line distance × tortuosity ÷ average speed."""
    dist_straight = haversine_distance(olat, olng, dlat, dlng)
    dist_road = dist_straight * TORTUOSITY_FACTOR
    speed = AVG_SPEED_CITY if dist_road < 5 else AVG_SPEED_OUTSKIRT
    return {
        "duration_mins": round((dist_road / speed) * 60, 1),
        "distance_km": round(dist_road, 2),
        "via_road": False,
    }


async def get_road_eta(olat: float, olng: float, dlat: float, dlng: float) -> dict:
    """Road-based ETA between two coordinates."""
    result = await _gmaps_road_eta(olat, olng, dlat, dlng)
    return result if result else _fallback_eta(olat, olng, dlat, dlng)


async def compute_order_eta(order) -> dict:
    """
    Full ETA computation for an order, varying by its current status.

    Returns a dict with:
        total_mins        – total minutes until delivery (what to show the customer)
        prep_remaining    – minutes of prep left (None if already done)
        partner_leg_mins  – partner travel time for the active leg
        partner_leg_km    – partner travel distance for the active leg
        restaurant_to_customer_mins – road time from restaurant to customer
        restaurant_to_customer_km
        expected_at       – ISO-8601 wall-clock estimate ("7:45 PM")
        label             – human-readable phrase ("Arriving in")
        via_road          – whether Google Maps data was used
    """
    status = order.status
    now = datetime.now(timezone.utc)

    rest_lat = float(order.restaurant.lat or 13.2172)
    rest_lng = float(order.restaurant.lng or 79.1003)

    addr = order.delivery_address or {}
    cust_lat = float(addr.get("lat") or 13.2200)
    cust_lng = float(addr.get("lng") or 79.1050)

    partner = order.delivery_partner
    p_lat = float(partner.current_lat) if partner and partner.current_lat else None
    p_lng = float(partner.current_lng) if partner and partner.current_lng else None

    # Time the restaurant has already spent preparing (if accepted/preparing)
    placed_at = order.created_at
    prep_allotted = int(order.estimated_prep_time or 25)

    def prep_remaining() -> int:
        """Minutes of prep time remaining, minimum 0."""
        if order.status not in ("placed", "accepted", "preparing"):
            return 0
        elapsed_mins = (now - placed_at.replace(tzinfo=timezone.utc)).total_seconds() / 60
        # Typically accepted ~1min after placed, preparing starts at ~2min
        remain = prep_allotted - max(0, elapsed_mins - 2)
        return max(0, int(math.ceil(remain)))

    # Rest→Customer leg (fixed, calculated once)
    r2c = await get_road_eta(rest_lat, rest_lng, cust_lat, cust_lng)

    result = {
        "prep_remaining": None,
        "partner_leg_mins": None,
        "partner_leg_km": None,
        "restaurant_to_customer_mins": round(r2c["duration_mins"], 1),
        "restaurant_to_customer_km": r2c["distance_km"],
        "total_mins": None,
        "expected_at": None,
        "label": "Arriving in",
        "via_road": r2c["via_road"],
    }

    if status in ("placed", "accepted", "preparing"):
        pr = prep_remaining()
        result["prep_remaining"] = pr
        # ETA = prep left + restaurant→customer road time
        total = pr + r2c["duration_mins"]
        result["total_mins"] = max(1, int(math.ceil(total)))
        result["label"] = "Arriving in approx."

    elif status in ("partner_assigned", "partner_reached"):
        pr = 0  # partner is now assigned; prep might still be ongoing
        if p_lat and p_lng:
            p2r = await get_road_eta(p_lat, p_lng, rest_lat, rest_lng)
            result["partner_leg_mins"] = round(p2r["duration_mins"], 1)
            result["partner_leg_km"] = p2r["distance_km"]
            result["via_road"] = p2r["via_road"]
            if status == "partner_reached":
                # Partner at restaurant; ETA = short pickup wait + rest→customer
                total = 2 + r2c["duration_mins"]
            else:
                total = p2r["duration_mins"] + r2c["duration_mins"]
        else:
            total = 3 + r2c["duration_mins"]
        result["total_mins"] = max(1, int(math.ceil(total)))

    elif status in ("picked_up", "on_the_way"):
        if p_lat and p_lng:
            p2c = await get_road_eta(p_lat, p_lng, cust_lat, cust_lng)
            result["partner_leg_mins"] = round(p2c["duration_mins"], 1)
            result["partner_leg_km"] = p2c["distance_km"]
            result["via_road"] = p2c["via_road"]
            total = p2c["duration_mins"]
        else:
            total = r2c["duration_mins"]
        result["total_mins"] = max(1, int(math.ceil(total)))
        result["label"] = "Arriving in"

    elif status == "delivered":
        result["total_mins"] = 0
        result["label"] = "Delivered"
    elif status == "cancelled":
        result["total_mins"] = None
        result["label"] = "Cancelled"

    # Wall-clock expected time
    if result["total_mins"] and result["total_mins"] > 0:
        from datetime import timedelta
        expected = now + timedelta(minutes=result["total_mins"])
        result["expected_at"] = expected.astimezone().strftime("%-I:%M %p")

    return result
