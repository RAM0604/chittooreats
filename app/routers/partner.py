from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from uuid import UUID
from datetime import datetime, timedelta
from app.database import get_db
from app.models.user import User
from app.models.delivery_partner import DeliveryPartner
from app.models.order import Order, OrderStatus
from app.schemas.partner import PartnerProfileUpdate, LocationUpdate, ToggleOnline
from app.services.auth import require_role

router = APIRouter(prefix="/partner", tags=["Delivery Partner"])

@router.get("/profile")
async def get_partner_profile(user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner profile not found")

    return {
        "id": str(partner.id), "name": user.name, "phone": user.phone,
        "photo": partner.photo, "vehicle_type": partner.vehicle_type,
        "vehicle_number": partner.vehicle_number, "vehicle_model": partner.vehicle_model,
        "is_approved": partner.is_approved, "is_online": partner.is_online,
        "rating": partner.rating, "total_ratings": partner.total_ratings,
        "total_deliveries": partner.total_deliveries,
        "current_lat": partner.current_lat, "current_lng": partner.current_lng
    }

@router.put("/profile")
async def update_partner_profile(data: PartnerProfileUpdate, user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(partner, key, value)
    await db.commit()
    return {"message": "Profile updated"}

@router.post("/toggle-online")
async def toggle_online(data: ToggleOnline, user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")
    if not partner.is_approved:
        raise HTTPException(status_code=400, detail="Your account is not yet approved")

    partner.is_online = data.is_online
    await db.commit()
    return {"message": f"You are now {'online' if data.is_online else 'offline'}", "is_online": data.is_online}

@router.post("/location")
async def update_location(data: LocationUpdate, user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    partner.current_lat = data.lat
    partner.current_lng = data.lng
    partner.last_location_update = datetime.utcnow()
    await db.commit()

    from app.routers.realtime import update_partner_location, notify_order_update
    update_partner_location(str(partner.id), data.lat, data.lng)

    active_orders_result = await db.execute(
        select(Order).where(
            Order.partner_id == partner.id,
            Order.status.in_([OrderStatus.PARTNER_ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY])
        )
    )
    for order in active_orders_result.scalars().all():
        notify_order_update(str(order.id), {
            "type": "location_update",
            "partner_id": str(partner.id),
            "lat": data.lat, "lng": data.lng,
            "timestamp": datetime.utcnow().isoformat()
        })
        from app.routers.realtime import notify_partner_update
        notify_partner_update(str(partner.id), {"type": "gps_heartbeat", "lat": data.lat, "lng": data.lng, "timestamp": datetime.utcnow().isoformat()})

    return {"message": "Location updated"}

@router.get("/active-orders")
async def get_active_orders(user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    orders_result = await db.execute(
        select(Order).options(selectinload(Order.items), selectinload(Order.restaurant))
        .where(
            Order.partner_id == partner.id,
            Order.status.in_([OrderStatus.PARTNER_ASSIGNED, OrderStatus.PARTNER_REACHED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY])
        ).order_by(Order.created_at.desc())
    )
    orders = orders_result.scalars().all()

    return {"orders": [
        {
            "id": str(o.id), "order_number": o.order_number,
            "status": o.status.value,
            "restaurant": {"name": o.restaurant.name, "address": o.restaurant.address, "lat": o.restaurant.lat, "lng": o.restaurant.lng} if o.restaurant else None,
            "delivery_address": o.delivery_address,
            "food_total": o.food_total, "delivery_charge": o.delivery_charge, "grand_total": o.grand_total,
            "payment_method": o.payment_method.value if o.payment_method else None,
            "items": [{"name": i.item_name, "quantity": i.quantity} for i in o.items],
            "created_at": o.created_at.isoformat() if o.created_at else None
        } for o in orders
    ]}

@router.get("/orders/{order_id}/eta")
async def partner_order_eta(order_id: UUID, user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    """Returns distance + ETA from partner's current GPS to next waypoint (restaurant or customer)."""
    partner_result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = partner_result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    order_result = await db.execute(
        select(Order).options(selectinload(Order.restaurant))
        .where(Order.id == order_id, Order.partner_id == partner.id)
    )
    order = order_result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if not partner.current_lat or not partner.current_lng:
        return {"distance_km": None, "eta_mins": None, "destination": None, "via_road": False}

    from app.services.eta import _road_duration_secs, haversine
    import math

    # Determine destination based on order status
    if order.status.value in ("partner_assigned", "partner_reached"):
        if not order.restaurant or not order.restaurant.lat:
            return {"distance_km": None, "eta_mins": None, "destination": "restaurant", "via_road": False}
        dest_lat, dest_lng = order.restaurant.lat, order.restaurant.lng
        dest_name = order.restaurant.name
        destination = "restaurant"
    else:
        addr = order.delivery_address or {}
        dest_lat = addr.get("lat") if isinstance(addr, dict) else None
        dest_lng = addr.get("lng") if isinstance(addr, dict) else None
        if not dest_lat:
            return {"distance_km": None, "eta_mins": None, "destination": "customer", "via_road": False}
        dest_name = addr.get("address_line", "Customer") if isinstance(addr, dict) else "Customer"
        destination = "customer"

    haversine_km = haversine(partner.current_lat, partner.current_lng, dest_lat, dest_lng)
    via_road = False
    try:
        road_secs = await _road_duration_secs(partner.current_lat, partner.current_lng, dest_lat, dest_lng)
        if road_secs and road_secs > 0:
            eta_mins = max(1, math.ceil(road_secs / 60))
            via_road = True
        else:
            raise ValueError("no road data")
    except Exception:
        speed_kmh = 22.0
        eta_mins = max(1, math.ceil((haversine_km * 1.35 / speed_kmh) * 60))

    return {
        "distance_km": round(haversine_km, 2),
        "eta_mins": eta_mins,
        "destination": destination,
        "dest_name": dest_name,
        "dest_lat": dest_lat,
        "dest_lng": dest_lng,
        "via_road": via_road
    }


@router.get("/earnings")
async def get_earnings(user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)

    today_result = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.delivery_charge), 0))
        .where(Order.partner_id == partner.id, Order.delivered_at >= today, Order.status == OrderStatus.DELIVERED)
    )
    today_count, today_earnings = today_result.one()

    week_result = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.delivery_charge), 0))
        .where(Order.partner_id == partner.id, Order.delivered_at >= week_ago, Order.status == OrderStatus.DELIVERED)
    )
    week_count, week_earnings = week_result.one()

    month_result = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.delivery_charge), 0))
        .where(Order.partner_id == partner.id, Order.delivered_at >= month_ago, Order.status == OrderStatus.DELIVERED)
    )
    month_count, month_earnings = month_result.one()

    return {
        "today": {"deliveries": today_count, "earnings": float(today_earnings)},
        "week": {"deliveries": week_count, "earnings": float(week_earnings)},
        "month": {"deliveries": month_count, "earnings": float(month_earnings)},
        "total_deliveries": partner.total_deliveries,
        "rating": partner.rating
    }

@router.get("/history")
async def get_delivery_history(user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = result.scalar_one_or_none()

    orders_result = await db.execute(
        select(Order).options(selectinload(Order.restaurant))
        .where(Order.partner_id == partner.id, Order.status == OrderStatus.DELIVERED)
        .order_by(Order.delivered_at.desc()).limit(50)
    )
    orders = orders_result.scalars().all()

    return {"deliveries": [
        {
            "id": str(o.id), "order_number": o.order_number,
            "restaurant_name": o.restaurant.name if o.restaurant else "Unknown",
            "delivery_charge": o.delivery_charge,
            "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None
        } for o in orders
    ]}
