from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload
from uuid import UUID
from datetime import datetime, timedelta
from app.database import get_db
from app.models.user import User, UserRole
from app.models.restaurant import Restaurant
from app.models.delivery_partner import DeliveryPartner
from app.models.order import Order, OrderStatus
from app.models.payment import Subscription, Payout
from app.models.admin_config import SubscriptionPlanConfig, SupportTicket, SupportTicketStatus
from app.services.auth import require_role

router = APIRouter(prefix="/admin", tags=["Admin"])


async def get_effective_plans(db: AsyncSession) -> dict:
    """Read subscription plans from DB, falling back to settings.SUBSCRIPTION_PLANS for any missing keys."""
    from app.config import settings
    result = await db.execute(select(SubscriptionPlanConfig))
    db_plans = {p.plan_key: {"price": p.price, "item_limit": p.item_limit, "features": p.features or []} for p in result.scalars().all()}
    merged = {}
    for key, default in settings.SUBSCRIPTION_PLANS.items():
        merged[key] = db_plans.get(key, default)
    for key, p in db_plans.items():
        if key not in merged:
            merged[key] = p
    return merged

@router.get("/dashboard")
async def admin_dashboard(user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today.replace(day=1)

    total_restaurants = await db.execute(select(func.count(Restaurant.id)))
    active_restaurants = await db.execute(select(func.count(Restaurant.id)).where(Restaurant.is_approved == True, Restaurant.is_active == True))
    pending_restaurants = await db.execute(select(func.count(Restaurant.id)).where(Restaurant.is_approved == False))

    total_partners = await db.execute(select(func.count(DeliveryPartner.id)))
    active_partners = await db.execute(select(func.count(DeliveryPartner.id)).where(DeliveryPartner.is_approved == True))
    online_partners = await db.execute(select(func.count(DeliveryPartner.id)).where(DeliveryPartner.is_online == True))
    pending_partners = await db.execute(select(func.count(DeliveryPartner.id)).where(DeliveryPartner.is_approved == False))

    total_customers = await db.execute(select(func.count(User.id)).where(User.role == UserRole.CUSTOMER))

    today_orders = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.grand_total), 0))
        .where(Order.created_at >= today)
    )
    today_count, today_gmv = today_orders.one()

    month_orders = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.grand_total), 0))
        .where(Order.created_at >= month_start)
    )
    month_count, month_gmv = month_orders.one()

    total_orders_result = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.grand_total), 0))
    )
    all_count, all_gmv = total_orders_result.one()

    active_orders = await db.execute(
        select(func.count(Order.id)).where(
            Order.status.in_([OrderStatus.PLACED, OrderStatus.ACCEPTED, OrderStatus.PREPARING,
                            OrderStatus.PARTNER_ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY])
        )
    )

    mrr_result = await db.execute(
        select(func.coalesce(func.sum(Subscription.plan_amount), 0))
        .where(Subscription.status == "active")
    )

    return {
        "restaurants": {
            "total": total_restaurants.scalar(), "active": active_restaurants.scalar(),
            "pending_approval": pending_restaurants.scalar()
        },
        "partners": {
            "total": total_partners.scalar(), "active": active_partners.scalar(),
            "online": online_partners.scalar(), "pending_approval": pending_partners.scalar()
        },
        "customers": {"total": total_customers.scalar()},
        "orders": {
            "today": {"count": today_count, "gmv": float(today_gmv)},
            "month": {"count": month_count, "gmv": float(month_gmv)},
            "all_time": {"count": all_count, "gmv": float(all_gmv)},
            "active": active_orders.scalar()
        },
        "revenue": {"mrr": float(mrr_result.scalar())}
    }

@router.get("/restaurants")
async def list_all_restaurants(approved: bool = None, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    query = select(Restaurant).options(selectinload(Restaurant.user))
    if approved is not None:
        query = query.where(Restaurant.is_approved == approved)
    result = await db.execute(query.order_by(Restaurant.created_at.desc()))
    restaurants = result.scalars().all()

    return {"restaurants": [
        {
            "id": str(r.id), "name": r.name, "owner_name": r.user.name if r.user else "Unknown",
            "email": r.user.email if r.user else None, "address": r.address,
            "cuisine_types": r.cuisine_types or [], "is_approved": r.is_approved,
            "is_active": r.is_active, "is_open": r.is_open,
            "rating": r.rating, "total_orders": r.total_orders,
            "fssai": r.fssai, "pan": r.pan, "gstin": r.gstin,
            "created_at": r.created_at.isoformat() if r.created_at else None
        } for r in restaurants
    ]}

@router.post("/restaurants/{restaurant_id}/approve")
async def approve_restaurant(restaurant_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.id == restaurant_id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    r.is_approved = True
    await db.commit()
    return {"message": "Restaurant approved"}

@router.post("/restaurants/{restaurant_id}/suspend")
async def suspend_restaurant(restaurant_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.id == restaurant_id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    r.is_active = False
    await db.commit()
    return {"message": "Restaurant suspended"}

@router.post("/restaurants/{restaurant_id}/activate")
async def activate_restaurant(restaurant_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.id == restaurant_id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    r.is_active = True
    await db.commit()
    return {"message": "Restaurant activated"}

@router.get("/partners")
async def list_all_partners(approved: bool = None, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    query = select(DeliveryPartner).options(selectinload(DeliveryPartner.user))
    if approved is not None:
        query = query.where(DeliveryPartner.is_approved == approved)
    result = await db.execute(query.order_by(DeliveryPartner.created_at.desc()))
    partners = result.scalars().all()

    return {"partners": [
        {
            "id": str(p.id), "name": p.user.name if p.user else "Unknown",
            "phone": p.user.phone if p.user else None,
            "vehicle_type": p.vehicle_type, "vehicle_number": p.vehicle_number,
            "is_approved": p.is_approved, "is_online": p.is_online,
            "rating": p.rating, "total_deliveries": p.total_deliveries,
            "aadhaar": p.aadhaar, "pan": p.pan, "license_number": p.license_number,
            "created_at": p.created_at.isoformat() if p.created_at else None
        } for p in partners
    ]}

@router.post("/partners/{partner_id}/approve")
async def approve_partner(partner_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == partner_id))
    p = result.scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="Partner not found")

    p.is_approved = True
    await db.commit()
    return {"message": "Partner approved"}

@router.post("/partners/{partner_id}/suspend")
async def suspend_partner(partner_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == partner_id))
    p = result.scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="Partner not found")

    p.is_approved = False
    p.is_online = False
    await db.commit()
    return {"message": "Partner suspended"}

@router.post("/partners/{partner_id}/activate")
async def activate_partner(partner_id: UUID, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == partner_id))
    p = result.scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="Partner not found")
    p.is_approved = True
    await db.commit()
    return {"message": "Partner activated"}

@router.get("/orders")
async def list_all_orders(status: str = None, limit: int = 50, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    query = select(Order).options(
        selectinload(Order.restaurant), selectinload(Order.items)
    )
    if status:
        query = query.where(Order.status == status)
    query = query.order_by(Order.created_at.desc()).limit(limit)

    result = await db.execute(query)
    orders = result.scalars().all()

    return {"orders": [
        {
            "id": str(o.id), "order_number": o.order_number,
            "restaurant_name": o.restaurant.name if o.restaurant else "Unknown",
            "status": o.status.value, "grand_total": o.grand_total,
            "payment_method": o.payment_method.value if o.payment_method else None,
            "payment_status": o.payment_status.value if o.payment_status else None,
            "created_at": o.created_at.isoformat() if o.created_at else None
        } for o in orders
    ]}

@router.get("/subscription-plans")
async def get_subscription_plans(user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    return {"plans": await get_effective_plans(db)}


class PlanUpdate(BaseModel):
    price: int = Field(ge=0, le=10_000_000)
    item_limit: int = Field(ge=-1)
    features: list[str] = Field(default_factory=list)


@router.put("/subscription-plans/{plan_key}")
async def update_subscription_plan(
    plan_key: str,
    data: PlanUpdate,
    user: User = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    plan_key = plan_key.lower().strip()
    if not plan_key or len(plan_key) > 32:
        raise HTTPException(status_code=400, detail="Invalid plan key")
    result = await db.execute(select(SubscriptionPlanConfig).where(SubscriptionPlanConfig.plan_key == plan_key))
    row = result.scalar_one_or_none()
    if row:
        row.price = data.price
        row.item_limit = data.item_limit
        row.features = data.features
    else:
        row = SubscriptionPlanConfig(
            plan_key=plan_key,
            price=data.price,
            item_limit=data.item_limit,
            features=data.features,
        )
        db.add(row)
    await db.commit()
    return {"message": "Plan updated", "plan": {"price": data.price, "item_limit": data.item_limit, "features": data.features}}


# ─────────────────── Bulk push notifications ───────────────────

class BroadcastPush(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=500)
    target: str = Field(default="all")  # all | customers | restaurants | partners


@router.post("/broadcast-push")
async def broadcast_push(
    data: BroadcastPush,
    user: User = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    from app.services.firebase import send_push_to_multiple, get_fcm_tokens

    target = (data.target or "all").lower()
    role_map = {
        "customers": UserRole.CUSTOMER,
        "restaurants": UserRole.RESTAURANT,
        "partners": UserRole.PARTNER,
    }
    query = select(User).where(User.fcm_token.isnot(None), User.fcm_token != "", User.fcm_token != "[]")
    if target in role_map:
        query = query.where(User.role == role_map[target])
    elif target != "all":
        raise HTTPException(status_code=400, detail="Invalid target")

    result = await db.execute(query)
    users = result.scalars().all()

    all_tokens: list[str] = []
    for u in users:
        all_tokens.extend(get_fcm_tokens(u))
    all_tokens = list({t for t in all_tokens if t})

    if not all_tokens:
        return {"sent": 0, "recipients": 0, "message": "No devices registered for the selected audience"}

    sent = 0
    # FCM multicast caps at 500 tokens per call
    for i in range(0, len(all_tokens), 500):
        sent += send_push_to_multiple(all_tokens[i:i + 500], data.title, data.body, {"type": "broadcast"})
    return {"sent": sent, "recipients": len(users), "tokens": len(all_tokens)}


# ─────────────────── Support tickets ───────────────────

@router.get("/support-tickets")
async def list_support_tickets(
    status: str = None,
    user: User = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    query = select(SupportTicket).order_by(SupportTicket.created_at.desc())
    if status:
        try:
            query = query.where(SupportTicket.status == SupportTicketStatus(status))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")
    result = await db.execute(query.limit(200))
    tickets = result.scalars().all()
    return {"tickets": [
        {
            "id": str(t.id),
            "user_name": t.user_name,
            "user_contact": t.user_contact,
            "user_role": t.user_role,
            "subject": t.subject,
            "message": t.message,
            "status": t.status.value,
            "admin_response": t.admin_response,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        } for t in tickets
    ]}


class TicketUpdate(BaseModel):
    status: str | None = None
    admin_response: str | None = None


@router.patch("/support-tickets/{ticket_id}")
async def update_support_ticket(
    ticket_id: UUID,
    data: TicketUpdate,
    user: User = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(SupportTicket).where(SupportTicket.id == ticket_id))
    t = result.scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if data.status is not None:
        try:
            t.status = SupportTicketStatus(data.status)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid status")
    if data.admin_response is not None:
        t.admin_response = data.admin_response.strip() or None
        if t.status == SupportTicketStatus.OPEN:
            t.status = SupportTicketStatus.IN_PROGRESS
    await db.commit()
    return {"message": "Ticket updated", "status": t.status.value}

@router.get("/analytics/chart-data")
async def admin_chart_data(user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    daily_data = []
    for i in range(13, -1, -1):
        day_start = (datetime.utcnow() - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        day_result = await db.execute(
            select(func.count(Order.id), func.coalesce(func.sum(Order.grand_total), 0))
            .where(Order.created_at >= day_start, Order.created_at < day_end)
        )
        count, gmv = day_result.one()
        daily_data.append({
            "date": day_start.strftime("%d %b"),
            "orders": count, "gmv": float(gmv)
        })

    status_result = await db.execute(
        select(Order.status, func.count(Order.id)).group_by(Order.status)
    )

    partner_result = await db.execute(
        select(
            func.count(DeliveryPartner.id).filter(DeliveryPartner.is_online == True),
            func.count(DeliveryPartner.id).filter(DeliveryPartner.is_online == False),
            func.count(DeliveryPartner.id).filter(DeliveryPartner.is_approved == False)
        )
    )
    online, offline, pending = partner_result.one()

    hourly_data = []
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    for h in range(24):
        hour_start = today.replace(hour=h)
        hour_end = today.replace(hour=h, minute=59, second=59)
        hr_result = await db.execute(
            select(func.count(Order.id))
            .where(Order.created_at >= hour_start, Order.created_at <= hour_end)
        )
        hourly_data.append({"hour": f"{h:02d}:00", "orders": hr_result.scalar() or 0})

    top_rest = await db.execute(
        select(Restaurant.name, Restaurant.total_orders, Restaurant.rating)
        .order_by(Restaurant.total_orders.desc()).limit(10)
    )

    return {
        "daily_gmv": daily_data,
        "order_status": [{"status": s.value, "count": c} for s, c in status_result.all()],
        "partner_utilization": {"online": online, "offline": offline, "pending": pending},
        "peak_hours": hourly_data,
        "top_restaurants": [{"name": n, "orders": o, "rating": r or 0} for n, o, r in top_rest.all()]
    }

@router.post("/jobs/{job_name}")
async def run_admin_job(job_name: str, user: User = Depends(require_role("admin")), db: AsyncSession = Depends(get_db)):
    from app.services.jobs import (
        run_daily_payout_settlement,
        run_subscription_health_check,
        run_partner_health_check,
        run_analytics_snapshot
    )
    jobs = {
        "payout-settlement": run_daily_payout_settlement,
        "subscription-health": run_subscription_health_check,
        "partner-health": run_partner_health_check,
        "analytics-snapshot": run_analytics_snapshot
    }
    if job_name not in jobs:
        raise HTTPException(status_code=404, detail="Unknown job")
    return await jobs[job_name](db)
