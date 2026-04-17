import asyncio
import json
from datetime import datetime
from typing import Dict, Set
from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from uuid import UUID
from app.database import get_db
from app.models.order import Order, OrderStatus
from app.models.delivery_partner import DeliveryPartner
from app.services.cache import cache_get, cache_set
from app.services.pusher import trigger_safe as pusher_trigger, public_config, authorize_channel, pusher_configured
from app.services.auth import get_current_user
from app.models.user import User

router = APIRouter(prefix="/realtime", tags=["Real-time"])

order_subscribers: Dict[str, Set[asyncio.Queue]] = {}
partner_subscribers: Dict[str, Set[asyncio.Queue]] = {}
partner_locations: Dict[str, dict] = {}


def notify_partner_new_order(partner_id: str, data: dict):
    """Push a new order event to a connected partner's SSE stream."""
    if partner_id in partner_subscribers:
        for queue in partner_subscribers[partner_id]:
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:
                pass
    try:
        asyncio.create_task(pusher_trigger(f"partner-orders-{partner_id}", "new-order", data))
    except RuntimeError:
        pass

def notify_order_update(order_id: str, data: dict):
    if order_id in order_subscribers:
        for queue in order_subscribers[order_id]:
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:
                pass
    try:
        asyncio.create_task(pusher_trigger(f"order-{order_id}", "order-update", data))
        asyncio.create_task(pusher_trigger(f"tracking-{order_id}", "location-update" if data.get("type") == "location_update" else "order-update", data))
    except RuntimeError:
        pass

def notify_restaurant_update(restaurant_id: str, data: dict):
    try:
        asyncio.create_task(pusher_trigger(f"restaurant-{restaurant_id}", "restaurant-update", data))
    except RuntimeError:
        pass

def notify_partner_update(partner_id: str, data: dict):
    try:
        asyncio.create_task(pusher_trigger(f"partner-{partner_id}", "partner-update", data))
    except RuntimeError:
        pass

def update_partner_location(partner_id: str, lat: float, lng: float):
    partner_locations[partner_id] = {
        "lat": lat, "lng": lng,
        "updated_at": datetime.utcnow().isoformat()
    }
    try:
        asyncio.create_task(cache_set(f"partner-location:{partner_id}", partner_locations[partner_id], 30))
    except RuntimeError:
        pass

@router.get("/pusher/config")
async def pusher_frontend_config():
    return public_config()

@router.post("/pusher/auth")
async def pusher_auth(request: Request, user: User = Depends(get_current_user)):
    if not pusher_configured():
        raise HTTPException(status_code=503, detail="Pusher is not configured")
    form = await request.form()
    socket_id = form.get("socket_id")
    channel_name = form.get("channel_name")
    if not socket_id or not channel_name:
        raise HTTPException(status_code=400, detail="socket_id and channel_name are required")
    return authorize_channel(socket_id, channel_name, {"user_id": str(user.id), "user_info": {"name": user.name or user.email or user.phone or "User"}})

@router.get("/stream/order/{order_id}")
async def order_stream(order_id: str, request: Request, token: str = None, db: AsyncSession = Depends(get_db)):
    from app.services.auth import decode_token
    from app.models.user import User, UserRole
    from app.models.customer import Customer
    from fastapi.responses import JSONResponse

    if not token:
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})

    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        return JSONResponse(status_code=401, content={"detail": "Invalid token"})

    user_result = await db.execute(select(User).where(User.id == payload.get("sub")))
    user = user_result.scalar_one_or_none()
    if not user:
        return JSONResponse(status_code=401, content={"detail": "User not found"})

    if user.role == UserRole.CUSTOMER:
        cust_result = await db.execute(select(Customer).where(Customer.user_id == user.id))
        customer = cust_result.scalar_one_or_none()
        if customer:
            order_result = await db.execute(select(Order).where(Order.id == order_id))
            order = order_result.scalar_one_or_none()
            if order and order.customer_id != customer.id:
                return JSONResponse(status_code=403, content={"detail": "Access denied"})

    queue = asyncio.Queue(maxsize=50)
    oid = str(order_id)

    if oid not in order_subscribers:
        order_subscribers[oid] = set()
    order_subscribers[oid].add(queue)

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'order_id': oid})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(data)}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive\n\n"
        finally:
            order_subscribers[oid].discard(queue)
            if not order_subscribers[oid]:
                order_subscribers.pop(oid, None)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )

@router.get("/stream/partner/{partner_id}")
async def partner_stream(partner_id: str, request: Request, token: str = None, db: AsyncSession = Depends(get_db)):
    """SSE stream for a delivery partner to receive real-time order assignments."""
    from app.services.auth import decode_token
    from app.models.user import UserRole
    from fastapi.responses import JSONResponse

    if not token:
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})

    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        return JSONResponse(status_code=401, content={"detail": "Invalid token"})

    user_result = await db.execute(select(User).where(User.id == payload.get("sub")))
    user = user_result.scalar_one_or_none()
    if not user or user.role != UserRole.PARTNER:
        return JSONResponse(status_code=403, content={"detail": "Partner access required"})

    partner_result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = partner_result.scalar_one_or_none()
    if not partner or str(partner.id) != partner_id:
        return JSONResponse(status_code=403, content={"detail": "Access denied"})

    queue = asyncio.Queue(maxsize=50)
    pid = str(partner_id)

    if pid not in partner_subscribers:
        partner_subscribers[pid] = set()
    partner_subscribers[pid].add(queue)

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'partner_id': pid})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(data)}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive\n\n"
        finally:
            partner_subscribers[pid].discard(queue)
            if not partner_subscribers.get(pid):
                partner_subscribers.pop(pid, None)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"}
    )


@router.get("/partner-location/{partner_id}")
async def get_partner_location(partner_id: str):
    loc = partner_locations.get(partner_id)
    if not loc:
        loc = await cache_get(f"partner-location:{partner_id}")
    if loc:
        return loc
    return {"lat": None, "lng": None, "updated_at": None}
