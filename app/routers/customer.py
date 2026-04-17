from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import List
from uuid import UUID
from app.database import get_db
from app.models.user import User, UserRole
from app.models.customer import Customer, CustomerAddress
from app.models.restaurant import Restaurant, MenuCategory, MenuItem
from app.models.order import Order, OrderStatus
from app.schemas.customer import AddressCreate, AddressUpdate, ProfileUpdate
from app.services.auth import get_current_user, require_role
from app.services.delivery import haversine_distance
from app.services.cache import cache_get, cache_set

router = APIRouter(prefix="/customer", tags=["Customer"])

@router.get("/profile")
async def get_profile(user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Customer).options(selectinload(Customer.addresses)).where(Customer.user_id == user.id)
    )
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer profile not found")

    return {
        "id": str(customer.id),
        "user_id": str(user.id),
        "name": user.name,
        "phone": user.phone,
        "email": user.email,
        "profile_photo": user.profile_photo,
        "addresses": [
            {
                "id": str(a.id), "label": a.label, "address_line": a.address_line,
                "city": a.city, "pincode": a.pincode, "landmark": a.landmark,
                "lat": a.lat, "lng": a.lng, "is_default": a.is_default
            } for a in customer.addresses
        ]
    }

@router.put("/profile")
async def update_profile(data: ProfileUpdate, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    if data.name:
        user.name = data.name
    if data.email:
        user.email = data.email
    await db.commit()
    return {"message": "Profile updated"}

@router.get("/addresses")
async def list_addresses(user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    addr_result = await db.execute(
        select(CustomerAddress).where(CustomerAddress.customer_id == customer.id)
    )
    addresses = addr_result.scalars().all()

    return {
        "addresses": [
            {
                "id": str(a.id), "label": a.label, "address_line": a.address_line,
                "landmark": a.landmark, "city": a.city, "pincode": a.pincode,
                "lat": a.lat, "lng": a.lng, "is_default": a.is_default
            }
            for a in addresses
        ]
    }

@router.post("/addresses")
async def add_address(data: AddressCreate, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    if data.is_default:
        await db.execute(
            CustomerAddress.__table__.update().where(CustomerAddress.customer_id == customer.id).values(is_default=False)
        )

    address = CustomerAddress(customer_id=customer.id, **data.model_dump())
    db.add(address)
    await db.commit()
    await db.refresh(address)

    return {"id": str(address.id), "message": "Address added"}

@router.put("/addresses/{address_id}")
async def update_address(address_id: UUID, data: AddressUpdate, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = result.scalar_one_or_none()

    addr_result = await db.execute(
        select(CustomerAddress).where(CustomerAddress.id == address_id, CustomerAddress.customer_id == customer.id)
    )
    address = addr_result.scalar_one_or_none()
    if not address:
        raise HTTPException(status_code=404, detail="Address not found")

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(address, key, value)
    await db.commit()
    return {"message": "Address updated"}

@router.delete("/addresses/{address_id}")
async def delete_address(address_id: UUID, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = result.scalar_one_or_none()

    addr_result = await db.execute(
        select(CustomerAddress).where(CustomerAddress.id == address_id, CustomerAddress.customer_id == customer.id)
    )
    address = addr_result.scalar_one_or_none()
    if not address:
        raise HTTPException(status_code=404, detail="Address not found")

    await db.delete(address)
    await db.commit()
    return {"message": "Address deleted"}

@router.get("/restaurants")
async def list_restaurants(lat: float = 13.2172, lng: float = 79.1003, db: AsyncSession = Depends(get_db)):
    cache_key = f"restaurants:{round(lat, 3)}:{round(lng, 3)}"
    cached = await cache_get(cache_key)
    if cached:
        return cached
    result = await db.execute(
        select(Restaurant).where(Restaurant.is_approved == True, Restaurant.is_active == True)
    )
    restaurants = result.scalars().all()

    nearby = []
    for r in restaurants:
        distance = haversine_distance(lat, lng, r.lat, r.lng)
        if distance <= r.delivery_radius_km:
            nearby.append({
                "id": str(r.id), "name": r.name, "slug": r.slug,
                "logo": r.logo, "banner": r.banner, "description": r.description,
                "address": r.address, "cuisine_types": r.cuisine_types or [],
                "is_veg": r.is_veg, "rating": r.rating, "total_ratings": r.total_ratings,
                "avg_prep_time": r.avg_prep_time, "distance_km": round(distance, 1),
                "is_open": r.is_open and not r.is_temporarily_closed,
                "open_time": r.open_time, "close_time": r.close_time,
                "delivery_charge": None
            })

    nearby.sort(key=lambda x: x["distance_km"])
    payload = {"restaurants": nearby}
    await cache_set(cache_key, payload, 300)
    return payload

@router.get("/restaurants/{restaurant_id}")
async def get_restaurant(restaurant_id: UUID, db: AsyncSession = Depends(get_db)):
    cache_key = f"restaurant-menu:{restaurant_id}"
    cached = await cache_get(cache_key)
    if cached:
        return cached
    result = await db.execute(
        select(Restaurant)
        .options(selectinload(Restaurant.menu_categories).selectinload(MenuCategory.items))
        .where(Restaurant.id == restaurant_id)
    )
    r = result.scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    categories = []
    for cat in sorted(r.menu_categories, key=lambda c: c.display_order):
        if not cat.is_active:
            continue
        items = []
        for item in sorted(cat.items, key=lambda i: i.display_order):
            items.append({
                "id": str(item.id), "name": item.name, "description": item.description,
                "price": item.price, "photo": item.photo, "is_veg": item.is_veg,
                "is_available": item.is_available
            })
        categories.append({"id": str(cat.id), "name": cat.name, "items": items})

    payload = {
        "id": str(r.id), "name": r.name, "slug": r.slug,
        "logo": r.logo, "banner": r.banner, "description": r.description,
        "address": r.address, "cuisine_types": r.cuisine_types or [],
        "is_veg": r.is_veg, "rating": r.rating, "total_ratings": r.total_ratings,
        "avg_prep_time": r.avg_prep_time,
        "is_open": r.is_open and not r.is_temporarily_closed,
        "open_time": r.open_time, "close_time": r.close_time,
        "categories": categories
    }
    await cache_set(cache_key, payload, 600)
    return payload

@router.get("/search")
async def search_restaurants(q: str = "", cuisine: str = "", veg_only: bool = False, db: AsyncSession = Depends(get_db)):
    cache_key = f"search:{q.lower()}:{cuisine.lower()}:{veg_only}"
    cached = await cache_get(cache_key)
    if cached:
        return cached
    query = select(Restaurant).where(Restaurant.is_approved == True, Restaurant.is_active == True)

    result = await db.execute(query)
    restaurants = result.scalars().all()

    filtered = []
    for r in restaurants:
        if q and q.lower() not in r.name.lower():
            menu_result = await db.execute(
                select(MenuItem).where(MenuItem.restaurant_id == r.id, MenuItem.name.ilike(f"%{q}%"))
            )
            if not menu_result.scalars().first():
                continue

        if cuisine and (not r.cuisine_types or cuisine.lower() not in [c.lower() for c in r.cuisine_types]):
            continue
        if veg_only and not r.is_veg:
            continue

        filtered.append({
            "id": str(r.id), "name": r.name, "slug": r.slug,
            "logo": r.logo, "cuisine_types": r.cuisine_types or [],
            "is_veg": r.is_veg, "rating": r.rating,
            "is_open": r.is_open and not r.is_temporarily_closed
        })

    payload = {"restaurants": filtered}
    await cache_set(cache_key, payload, 900)
    return payload

@router.get("/orders")
async def get_orders(user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = result.scalar_one_or_none()

    orders_result = await db.execute(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.restaurant))
        .where(Order.customer_id == customer.id)
        .order_by(Order.created_at.desc())
    )
    orders = orders_result.scalars().all()

    return {"orders": [
        {
            "id": str(o.id), "order_number": o.order_number,
            "restaurant_name": o.restaurant.name if o.restaurant else "Unknown",
            "status": o.status.value, "food_total": o.food_total,
            "delivery_charge": o.delivery_charge, "grand_total": o.grand_total,
            "payment_method": o.payment_method.value if o.payment_method else None,
            "payment_status": o.payment_status.value if o.payment_status else None,
            "created_at": o.created_at.isoformat() if o.created_at else None,
            "items": [
                {"name": i.item_name, "quantity": i.quantity, "price": i.item_price, "subtotal": i.subtotal}
                for i in o.items
            ]
        } for o in orders
    ]}
