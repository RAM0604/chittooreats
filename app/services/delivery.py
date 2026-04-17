import math
from app.config import settings

def haversine_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng/2)**2
    c = 2 * math.asin(math.sqrt(a))
    return R * c

def calculate_delivery_charge(distance_km: float) -> float:
    slabs = settings.DELIVERY_CHARGE_SLABS
    if distance_km <= 2:
        return slabs["0-2"]
    elif distance_km <= 4:
        return slabs["2-4"]
    elif distance_km <= 6:
        return slabs["4-6"]
    else:
        extra_km = distance_km - 6
        return slabs["6+"] + (extra_km * slabs["per_km_above_6"])

def generate_order_number(count: int) -> str:
    from datetime import datetime
    year = datetime.utcnow().year
    return f"ORD-{year}-{count:04d}"
