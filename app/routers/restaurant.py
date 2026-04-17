from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from uuid import UUID
from datetime import datetime, timedelta
import re
from app.database import get_db
from app.models.user import User, UserRole
from app.models.restaurant import Restaurant, MenuCategory, MenuItem
from app.models.order import Order, OrderItem, OrderStatus
from app.models.delivery_partner import DeliveryPartner
from app.models.payment import Subscription
from app.schemas.restaurant import (
    RestaurantCreate, RestaurantUpdate, MenuCategoryCreate, MenuCategoryUpdate,
    MenuItemCreate, MenuItemUpdate
)
from app.services.auth import get_current_user, require_role
from app.services.firebase import send_push_notification, send_push_to_user
from app.services.notifications import create_notification
from app.config import settings
from app.services.cache import cache_delete

router = APIRouter(prefix="/restaurant", tags=["Restaurant"])

def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text

@router.post("/setup")
async def setup_restaurant(data: RestaurantCreate, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Restaurant already set up")

    slug = slugify(data.name)
    slug_check = await db.execute(select(Restaurant).where(Restaurant.slug == slug))
    if slug_check.scalar_one_or_none():
        slug = f"{slug}-{str(user.id)[:8]}"

    restaurant = Restaurant(user_id=user.id, slug=slug, **data.model_dump())
    db.add(restaurant)
    await db.commit()
    await db.refresh(restaurant)

    return {"id": str(restaurant.id), "message": "Restaurant created, pending approval"}

@router.get("/profile")
async def get_restaurant_profile(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Restaurant).options(selectinload(Restaurant.subscriptions))
        .where(Restaurant.user_id == user.id)
    )
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not set up")

    active_sub = None
    for s in r.subscriptions:
        if s.status == "active" and s.end_date > datetime.utcnow():
            active_sub = {
                "plan_name": s.plan_name, "plan_amount": s.plan_amount,
                "item_limit": s.item_limit, "start_date": s.start_date.isoformat(),
                "end_date": s.end_date.isoformat(), "status": s.status
            }
            break

    return {
        "id": str(r.id), "name": r.name, "slug": r.slug,
        "logo": r.logo, "banner": r.banner, "description": r.description,
        "address": r.address, "city": r.city, "pincode": r.pincode,
        "lat": r.lat, "lng": r.lng, "delivery_radius_km": r.delivery_radius_km,
        "cuisine_types": r.cuisine_types or [],
        "open_time": r.open_time, "close_time": r.close_time,
        "is_veg": r.is_veg, "avg_prep_time": r.avg_prep_time,
        "is_approved": r.is_approved, "is_active": r.is_active,
        "is_open": r.is_open, "is_temporarily_closed": r.is_temporarily_closed,
        "rating": r.rating, "total_ratings": r.total_ratings, "total_orders": r.total_orders,
        "pan": r.pan, "gstin": r.gstin, "fssai": r.fssai,
        "subscription": active_sub
    }

@router.put("/profile")
async def update_restaurant_profile(data: RestaurantUpdate, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(r, key, value)
    await db.commit()
    return {"message": "Restaurant updated"}

@router.post("/menu/categories")
async def create_category(data: MenuCategoryCreate, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    cat = MenuCategory(restaurant_id=r.id, **data.model_dump())
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return {"id": str(cat.id), "message": "Category created"}

@router.put("/menu/categories/{category_id}")
async def update_category(category_id: UUID, data: MenuCategoryUpdate, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()

    cat_result = await db.execute(
        select(MenuCategory).where(MenuCategory.id == category_id, MenuCategory.restaurant_id == r.id)
    )
    cat = cat_result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(cat, key, value)
    await db.commit()
    return {"message": "Category updated"}

@router.delete("/menu/categories/{category_id}")
async def delete_category(category_id: UUID, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()

    cat_result = await db.execute(
        select(MenuCategory).where(MenuCategory.id == category_id, MenuCategory.restaurant_id == r.id)
    )
    cat = cat_result.scalar_one_or_none()
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")

    await db.delete(cat)
    await db.commit()
    return {"message": "Category deleted"}

@router.post("/menu/items")
async def create_menu_item(data: MenuItemCreate, background_tasks: BackgroundTasks, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    item = MenuItem(restaurant_id=r.id, **data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    await cache_delete("restaurants:*")
    await cache_delete(f"restaurant-menu:{r.id}")
    await cache_delete("search:*")

    all_customers_result = await db.execute(
        select(User).where(User.role == UserRole.CUSTOMER, User.is_active == True)
    )
    all_customers = all_customers_result.scalars().all()
    veg_label = "🟢 Veg" if item.is_veg else "🔴 Non-Veg"
    push_data = {"restaurant_id": str(r.id), "type": "new_item"}
    for cu in all_customers:
        await create_notification(
            db, cu.id,
            f"New item at {r.name}!",
            f"{item.name} ({veg_label}) - ₹{item.price} now available!",
            "promo",
            {"restaurant_id": str(r.id)}
        )
        if cu.fcm_token and cu.fcm_token not in ("", "[]"):
            background_tasks.add_task(
                send_push_to_user, cu,
                f"🍽️ New at {r.name}!",
                f"{item.name} ({veg_label}) - ₹{item.price} now available. Order now!",
                push_data
            )
    await db.commit()

    return {"id": str(item.id), "message": "Item created"}

@router.put("/menu/items/{item_id}")
async def update_menu_item(item_id: UUID, data: MenuItemUpdate, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()

    item_result = await db.execute(
        select(MenuItem).where(MenuItem.id == item_id, MenuItem.restaurant_id == r.id)
    )
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(item, key, value)
    await db.commit()
    await cache_delete("restaurants:*")
    await cache_delete(f"restaurant-menu:{r.id}")
    await cache_delete("search:*")
    return {"message": "Item updated"}

@router.delete("/menu/items/{item_id}")
async def delete_menu_item(item_id: UUID, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()

    item_result = await db.execute(
        select(MenuItem).where(MenuItem.id == item_id, MenuItem.restaurant_id == r.id)
    )
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    await db.delete(item)
    await db.commit()
    await cache_delete("restaurants:*")
    await cache_delete(f"restaurant-menu:{r.id}")
    await cache_delete("search:*")
    return {"message": "Item deleted"}

@router.get("/menu")
async def get_menu(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    cats_result = await db.execute(
        select(MenuCategory).options(selectinload(MenuCategory.items))
        .where(MenuCategory.restaurant_id == r.id).order_by(MenuCategory.display_order)
    )
    categories = cats_result.scalars().all()

    return {"categories": [
        {
            "id": str(c.id), "name": c.name, "display_order": c.display_order, "is_active": c.is_active,
            "items": [
                {
                    "id": str(i.id), "name": i.name, "description": i.description,
                    "price": i.price, "photo": i.photo, "is_veg": i.is_veg,
                    "is_available": i.is_available, "display_order": i.display_order
                } for i in sorted(c.items, key=lambda x: x.display_order)
            ]
        } for c in categories
    ]}

@router.get("/orders")
async def get_restaurant_orders(status: str = None, user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    query = select(Order).options(selectinload(Order.items), selectinload(Order.delivery_partner).selectinload(DeliveryPartner.user)).where(Order.restaurant_id == r.id)
    if status:
        query = query.where(Order.status == status)
    query = query.order_by(Order.created_at.desc())

    orders_result = await db.execute(query)
    orders = orders_result.scalars().all()

    return {"orders": [
        {
            "id": str(o.id), "order_number": o.order_number,
            "status": o.status.value, "food_total": o.food_total,
            "delivery_charge": o.delivery_charge, "grand_total": o.grand_total,
            "payment_method": o.payment_method.value if o.payment_method else None,
            "special_instructions": o.special_instructions,
            "delivery_address": o.delivery_address,
            "estimated_prep_time": o.estimated_prep_time,
            "created_at": o.created_at.isoformat() if o.created_at else None,
            "items": [
                {"name": i.item_name, "quantity": i.quantity, "price": i.item_price,
                 "subtotal": i.subtotal, "special_instruction": i.special_instruction,
                 "is_veg": i.is_veg}
                for i in o.items
            ],
            "delivery_partner": {
                "name": o.delivery_partner.user.name if o.delivery_partner and o.delivery_partner.user else None,
                "phone": o.delivery_partner.user.phone if o.delivery_partner and o.delivery_partner.user else None,
                "vehicle_type": o.delivery_partner.vehicle_type if o.delivery_partner else None,
                "vehicle_number": o.delivery_partner.vehicle_number if o.delivery_partner else None,
            } if o.delivery_partner else None
        } for o in orders
    ]}

@router.get("/subscription-plans")
async def get_subscription_plans(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    from app.routers.admin import get_effective_plans
    plans = await get_effective_plans(db)
    return {"plans": [
        {
            "name": name.capitalize(),
            "key": name,
            "price": plan["price"],
            "item_limit": plan["item_limit"],
            "features": plan["features"]
        }
        for name, plan in plans.items()
    ]}

@router.get("/subscription")
async def get_current_subscription(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    sub_result = await db.execute(
        select(Subscription).where(
            Subscription.restaurant_id == r.id,
            Subscription.status == "active"
        ).order_by(Subscription.end_date.desc())
    )
    active_sub = sub_result.scalar_one_or_none()

    all_subs_result = await db.execute(
        select(Subscription).where(Subscription.restaurant_id == r.id)
        .order_by(Subscription.created_at.desc()).limit(10)
    )
    all_subs = all_subs_result.scalars().all()

    return {
        "current": {
            "plan_name": active_sub.plan_name, "plan_amount": active_sub.plan_amount,
            "item_limit": active_sub.item_limit, "status": active_sub.status,
            "start_date": active_sub.start_date.isoformat() if active_sub.start_date else None,
            "end_date": active_sub.end_date.isoformat() if active_sub.end_date else None
        } if active_sub else None,
        "history": [
            {
                "plan_name": s.plan_name, "plan_amount": s.plan_amount,
                "status": s.status,
                "start_date": s.start_date.isoformat() if s.start_date else None,
                "end_date": s.end_date.isoformat() if s.end_date else None
            } for s in all_subs
        ]
    }

@router.post("/subscription/subscribe")
async def subscribe_plan(plan_key: str = "basic", user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    from app.routers.admin import get_effective_plans
    plans = await get_effective_plans(db)
    if plan_key not in plans:
        raise HTTPException(status_code=400, detail="Invalid plan")

    plan = plans[plan_key]
    from datetime import timedelta
    start_date = datetime.utcnow()
    end_date = start_date + timedelta(days=30)

    sub = Subscription(
        restaurant_id=r.id, plan_name=plan_key.capitalize(),
        plan_amount=plan["price"], item_limit=plan["item_limit"],
        start_date=start_date, end_date=end_date, status="active"
    )
    db.add(sub)
    await db.commit()

    return {"message": f"Subscribed to {plan_key.capitalize()} plan", "end_date": end_date.isoformat()}

@router.get("/analytics/chart-data")
async def get_chart_data(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    daily_data = []
    for i in range(6, -1, -1):
        day_start = (datetime.utcnow() - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        day_result = await db.execute(
            select(func.count(Order.id), func.coalesce(func.sum(Order.food_total), 0))
            .where(Order.restaurant_id == r.id, Order.created_at >= day_start,
                   Order.created_at < day_end, Order.status == OrderStatus.DELIVERED)
        )
        count, revenue = day_result.one()
        daily_data.append({
            "date": day_start.strftime("%d %b"),
            "orders": count, "revenue": float(revenue)
        })

    hourly_data = []
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    for h in range(24):
        hour_start = today.replace(hour=h)
        hour_end = today.replace(hour=h, minute=59, second=59)
        hr_result = await db.execute(
            select(func.count(Order.id))
            .where(Order.restaurant_id == r.id, Order.created_at >= hour_start,
                   Order.created_at <= hour_end)
        )
        hourly_data.append({"hour": f"{h:02d}:00", "orders": hr_result.scalar() or 0})

    top_items = await db.execute(
        select(MenuItem.name, MenuItem.total_orders)
        .where(MenuItem.restaurant_id == r.id)
        .order_by(MenuItem.total_orders.desc()).limit(8)
    )

    status_result = await db.execute(
        select(Order.status, func.count(Order.id))
        .where(Order.restaurant_id == r.id)
        .group_by(Order.status)
    )

    return {
        "daily_revenue": daily_data,
        "peak_hours": hourly_data,
        "top_items": [{"name": name, "orders": count} for name, count in top_items.all()],
        "order_status_distribution": [{"status": s.value, "count": c} for s, c in status_result.all()]
    }

@router.get("/analytics")
async def get_analytics(user: User = Depends(require_role("restaurant")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)

    today_orders = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.food_total), 0))
        .where(Order.restaurant_id == r.id, Order.created_at >= today, Order.status == OrderStatus.DELIVERED)
    )
    today_count, today_revenue = today_orders.one()

    week_orders = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.food_total), 0))
        .where(Order.restaurant_id == r.id, Order.created_at >= week_ago, Order.status == OrderStatus.DELIVERED)
    )
    week_count, week_revenue = week_orders.one()

    month_orders = await db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.food_total), 0))
        .where(Order.restaurant_id == r.id, Order.created_at >= month_ago, Order.status == OrderStatus.DELIVERED)
    )
    month_count, month_revenue = month_orders.one()

    top_items = await db.execute(
        select(MenuItem.name, MenuItem.total_orders)
        .where(MenuItem.restaurant_id == r.id)
        .order_by(MenuItem.total_orders.desc()).limit(10)
    )

    return {
        "today": {"orders": today_count, "revenue": float(today_revenue)},
        "week": {"orders": week_count, "revenue": float(week_revenue)},
        "month": {"orders": month_count, "revenue": float(month_revenue)},
        "rating": r.rating, "total_ratings": r.total_ratings, "total_orders": r.total_orders,
        "top_items": [{"name": name, "orders": count} for name, count in top_items.all()]
    }
