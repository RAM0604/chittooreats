from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from uuid import UUID
from datetime import datetime
from app.database import get_db
from app.models.user import User
from app.models.customer import Customer, CustomerAddress
from app.models.restaurant import Restaurant, MenuItem
from app.models.order import Order, OrderItem, OrderStatus, PaymentMethod, PaymentStatus
from app.models.payment import Payment
from app.models.delivery_partner import DeliveryPartner
from app.models.rating import Rating, Notification
from app.schemas.order import OrderCreate, OrderStatusUpdate, RatingCreate
from app.services.auth import get_current_user, require_role
from app.services.delivery import haversine_distance, calculate_delivery_charge, generate_order_number
from app.services.notifications import create_notification
from app.routers.realtime import notify_order_update
from app.routers.realtime import notify_restaurant_update
from app.services.invoice import generate_invoice_html
from app.services.email import send_order_confirmation, send_order_status_email
from app.services.firebase import send_push_notification, send_push_to_user
from fastapi.responses import HTMLResponse
from fastapi import BackgroundTasks
import asyncio

router = APIRouter(prefix="/orders", tags=["Orders"])

async def _async_push(user, title: str, body: str, data: dict):
    from app.services.firebase import send_push_to_user as _push
    try:
        _push(user, title, body, data)
    except Exception as e:
        print(f"[Push] Error: {e}")

@router.post("/place")
async def place_order(data: OrderCreate, background_tasks: BackgroundTasks, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    cust_result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = cust_result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    rest_result = await db.execute(select(Restaurant).where(Restaurant.id == data.restaurant_id))
    restaurant = rest_result.scalar_one_or_none()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    if not restaurant.is_approved or not restaurant.is_active:
        raise HTTPException(status_code=400, detail="Restaurant is not available")
    if not restaurant.is_open or restaurant.is_temporarily_closed:
        raise HTTPException(status_code=400, detail="Restaurant is currently closed")

    addr_result = await db.execute(
        select(CustomerAddress).where(CustomerAddress.id == data.delivery_address_id, CustomerAddress.customer_id == customer.id)
    )
    address = addr_result.scalar_one_or_none()
    if not address:
        raise HTTPException(status_code=404, detail="Delivery address not found")

    distance = haversine_distance(restaurant.lat, restaurant.lng, address.lat, address.lng)
    if distance > restaurant.delivery_radius_km:
        raise HTTPException(status_code=400, detail="Address is outside delivery radius")

    delivery_charge = calculate_delivery_charge(distance)

    food_total = 0
    order_items = []
    for item_data in data.items:
        item_result = await db.execute(
            select(MenuItem).where(MenuItem.id == item_data.menu_item_id, MenuItem.restaurant_id == restaurant.id)
        )
        menu_item = item_result.scalar_one_or_none()
        if not menu_item:
            raise HTTPException(status_code=404, detail=f"Menu item not found")
        if not menu_item.is_available:
            raise HTTPException(status_code=400, detail=f"{menu_item.name} is currently unavailable")

        subtotal = menu_item.price * item_data.quantity
        food_total += subtotal
        order_items.append(OrderItem(
            menu_item_id=menu_item.id, item_name=menu_item.name,
            item_price=menu_item.price, item_photo=menu_item.photo,
            is_veg=menu_item.is_veg, quantity=item_data.quantity,
            special_instruction=item_data.special_instruction, subtotal=subtotal
        ))

    total_count = await db.execute(select(func.count(Order.id)))
    count = total_count.scalar() or 0
    order_number = generate_order_number(count + 1)

    grand_total = food_total + delivery_charge
    payment_method_enum = PaymentMethod(data.payment_method) if data.payment_method in [e.value for e in PaymentMethod] else PaymentMethod.COD
    if payment_method_enum != PaymentMethod.COD:
        from app.services.payments import razorpay_configured
        if not razorpay_configured():
            raise HTTPException(status_code=503, detail="Online payments are not configured yet. Please use Cash on Delivery.")

    order = Order(
        order_number=order_number, customer_id=customer.id, restaurant_id=restaurant.id,
        status=OrderStatus.PLACED, payment_method=payment_method_enum,
        payment_status=PaymentStatus.PENDING if payment_method_enum != PaymentMethod.COD else PaymentStatus.SUCCESS,
        food_total=food_total, delivery_charge=delivery_charge, grand_total=grand_total,
        special_instructions=data.special_instructions,
        delivery_address={
            "label": address.label, "address_line": address.address_line,
            "city": address.city, "pincode": address.pincode,
            "landmark": address.landmark, "lat": address.lat, "lng": address.lng
        },
        restaurant_snapshot={"name": restaurant.name, "address": restaurant.address, "phone": restaurant.user_id.__str__()},
        estimated_prep_time=restaurant.avg_prep_time
    )
    db.add(order)
    await db.flush()
    payment = Payment(
        order_id=order.id,
        amount=grand_total,
        status=order.payment_status,
        payment_method=payment_method_enum
    )
    db.add(payment)

    for oi in order_items:
        oi.order_id = order.id
        db.add(oi)

    for item_data in data.items:
        await db.execute(
            MenuItem.__table__.update()
            .where(MenuItem.id == item_data.menu_item_id)
            .values(total_orders=MenuItem.total_orders + item_data.quantity)
        )

    restaurant.total_orders = (restaurant.total_orders or 0) + 1

    order_data = {"order_id": str(order.id), "type": "order_update"}
    await create_notification(db, user.id, "Order Placed! 🎉",
        f"Your order #{order_number} has been placed. We'll notify you once the restaurant confirms.",
        "order", {"order_id": str(order.id)})
    await create_notification(db, restaurant.user_id, "New Order! 🛒",
        f"New order #{order_number} — ₹{int(grand_total)}. Tap to accept.",
        "order", {"order_id": str(order.id)})

    await db.commit()
    await db.refresh(order)

    background_tasks.add_task(
        send_push_to_user, user,
        "Order Placed! 🎉",
        f"Your order #{order_number} has been placed. Waiting for restaurant confirmation.",
        order_data
    )
    rest_user_result = await db.execute(select(User).where(User.id == restaurant.user_id))
    rest_user = rest_user_result.scalar_one_or_none()
    if rest_user:
        background_tasks.add_task(
            send_push_to_user, rest_user,
            "New Order! 🛒",
            f"Order #{order_number} — ₹{int(grand_total)}. Open the app to accept.",
            {"order_id": str(order.id), "type": "new_order"}
        )

    notify_order_update(str(order.id), {
        "type": "status_update", "status": "placed",
        "order_number": order_number, "timestamp": datetime.utcnow().isoformat()
    })
    notify_restaurant_update(str(restaurant.id), {
        "type": "new_order",
        "order_id": str(order.id),
        "order_number": order_number,
        "amount": grand_total,
        "timestamp": datetime.utcnow().isoformat()
    })

    if user.email:
        background_tasks.add_task(
            send_order_confirmation, user.email, order_number,
            [{"name": oi.item_name, "quantity": oi.quantity, "price": oi.item_price} for oi in order_items],
            grand_total
        )

    return {
        "order_id": str(order.id), "order_number": order.order_number,
        "food_total": food_total, "delivery_charge": delivery_charge,
        "grand_total": grand_total, "status": order.status.value,
        "message": "Order placed successfully"
    }

def formatPrice(amount):
    return f"₹{int(amount)}"

@router.get("/{order_id}")
async def get_order(order_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Order).options(
            selectinload(Order.items),
            selectinload(Order.restaurant),
            selectinload(Order.delivery_partner).selectinload(DeliveryPartner.user)
        ).where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    from app.models.user import UserRole
    if user.role == UserRole.CUSTOMER:
        cust = await db.execute(select(Customer).where(Customer.user_id == user.id))
        customer = cust.scalar_one_or_none()
        if not customer or order.customer_id != customer.id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        restaurant = rest.scalar_one_or_none()
        if not restaurant or order.restaurant_id != restaurant.id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user.role == UserRole.PARTNER:
        part = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
        partner = part.scalar_one_or_none()
        if not partner or order.partner_id != partner.id:
            raise HTTPException(status_code=403, detail="Access denied")

    partner_info = None
    if order.delivery_partner:
        partner_info = {
            "id": str(order.delivery_partner.id),
            "name": order.delivery_partner.user.name if order.delivery_partner.user else "Unknown",
            "phone": order.delivery_partner.user.phone if order.delivery_partner.user else None,
            "photo": order.delivery_partner.photo,
            "vehicle_number": order.delivery_partner.vehicle_number,
            "vehicle_type": order.delivery_partner.vehicle_type,
            "current_lat": order.delivery_partner.current_lat,
            "current_lng": order.delivery_partner.current_lng,
            "rating": order.delivery_partner.rating
        }

    return {
        "id": str(order.id), "order_number": order.order_number,
        "restaurant": {"name": order.restaurant.name if order.restaurant else "Unknown", "address": order.restaurant.address if order.restaurant else "", "lat": order.restaurant.lat if order.restaurant else None, "lng": order.restaurant.lng if order.restaurant else None},
        "status": order.status.value, "food_total": order.food_total,
        "delivery_charge": order.delivery_charge, "grand_total": order.grand_total,
        "payment_method": order.payment_method.value if order.payment_method else None,
        "payment_status": order.payment_status.value if order.payment_status else None,
        "special_instructions": order.special_instructions,
        "delivery_address": order.delivery_address,
        "estimated_prep_time": order.estimated_prep_time,
        "estimated_delivery_time": order.estimated_delivery_time,
        "delivery_partner": partner_info,
        "accepted_at": order.accepted_at.isoformat() if order.accepted_at else None,
        "picked_up_at": order.picked_up_at.isoformat() if order.picked_up_at else None,
        "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "items": [
            {"name": i.item_name, "quantity": i.quantity, "price": i.item_price,
             "subtotal": i.subtotal, "is_veg": i.is_veg, "special_instruction": i.special_instruction}
            for i in order.items
        ]
    }

@router.put("/{order_id}/status")
async def update_order_status(order_id: UUID, data: OrderStatusUpdate, background_tasks: BackgroundTasks, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from app.models.user import UserRole
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    try:
        new_status = OrderStatus(data.status)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid status")

    if user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        restaurant = rest.scalar_one_or_none()
        if not restaurant or order.restaurant_id != restaurant.id:
            raise HTTPException(status_code=403, detail="Access denied")
        if new_status not in [OrderStatus.ACCEPTED, OrderStatus.PREPARING, OrderStatus.CANCELLED]:
            raise HTTPException(status_code=403, detail="Restaurants can only accept, prepare, or cancel orders")
    elif user.role == UserRole.PARTNER:
        part = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
        partner = part.scalar_one_or_none()
        if not partner or order.partner_id != partner.id:
            raise HTTPException(status_code=403, detail="Access denied")
        if new_status not in [OrderStatus.PARTNER_REACHED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY, OrderStatus.DELIVERED]:
            raise HTTPException(status_code=403, detail="Partners can only reach, pick up, transit, or deliver orders")
    elif user.role == UserRole.CUSTOMER:
        cust = await db.execute(select(Customer).where(Customer.user_id == user.id))
        customer = cust.scalar_one_or_none()
        if not customer or order.customer_id != customer.id:
            raise HTTPException(status_code=403, detail="Access denied")
        if new_status != OrderStatus.CANCELLED:
            raise HTTPException(status_code=403, detail="Customers can only cancel orders")

    order.status = new_status
    now = datetime.utcnow()

    if new_status == OrderStatus.ACCEPTED:
        order.accepted_at = now
        if data.estimated_prep_time:
            order.estimated_prep_time = data.estimated_prep_time
    elif new_status == OrderStatus.PICKED_UP:
        order.picked_up_at = now
    elif new_status == OrderStatus.DELIVERED:
        order.delivered_at = now
        if order.partner_id:
            partner_result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == order.partner_id))
            dp = partner_result.scalar_one_or_none()
            if dp:
                dp.total_deliveries = (dp.total_deliveries or 0) + 1
    elif new_status == OrderStatus.CANCELLED:
        order.cancelled_at = now
        order.cancel_reason = data.cancel_reason

    status_messages = {
        OrderStatus.ACCEPTED: "Your order has been accepted by the restaurant!",
        OrderStatus.PREPARING: "Your food is being prepared!",
        OrderStatus.PARTNER_ASSIGNED: "A delivery partner has been assigned!",
        OrderStatus.PICKED_UP: "Your food has been picked up!",
        OrderStatus.ON_THE_WAY: "Your food is on the way!",
        OrderStatus.DELIVERED: "Your order has been delivered! Enjoy your meal!",
        OrderStatus.CANCELLED: "Your order has been cancelled."
    }
    cust_result = await db.execute(select(Customer).where(Customer.id == order.customer_id))
    cust = cust_result.scalar_one_or_none()
    if cust and new_status in status_messages:
        await create_notification(db, cust.user_id, f"Order #{order.order_number}",
            status_messages[new_status], "order",
            f'{{"order_id": "{str(order.id)}"}}')

    if order.partner_id:
        partner_result2 = await db.execute(
            select(DeliveryPartner).options(selectinload(DeliveryPartner.user)).where(DeliveryPartner.id == order.partner_id)
        )
        dp = partner_result2.scalar_one_or_none()
        if dp and dp.user:
            partner_push_messages = {
                OrderStatus.CANCELLED: f"Order #{order.order_number} has been cancelled.",
                OrderStatus.PREPARING: f"Order #{order.order_number} is being prepared. Get ready for pickup!",
            }
            if new_status in partner_push_messages:
                await create_notification(db, dp.user_id, f"Order #{order.order_number}",
                    partner_push_messages[new_status], "order",
                    f'{{"order_id": "{str(order.id)}"}}')

    await db.commit()

    notify_order_update(str(order.id), {
        "type": "status_update", "status": new_status.value,
        "order_number": order.order_number, "timestamp": now.isoformat()
    })

    if cust:
        cust_user_result = await db.execute(select(User).where(User.id == cust.user_id))
        cust_user = cust_user_result.scalar_one_or_none()
        if cust_user:
            if cust_user.email:
                background_tasks.add_task(send_order_status_email, cust_user.email, order.order_number, new_status.value)
            push_messages = {
                OrderStatus.ACCEPTED: "Your order has been accepted by the restaurant!",
                OrderStatus.PREPARING: "Your food is being prepared!",
                OrderStatus.PARTNER_ASSIGNED: "A delivery partner is on the way to pick up your order!",
                OrderStatus.PICKED_UP: "Your food has been picked up and is on its way!",
                OrderStatus.ON_THE_WAY: "Your delivery partner is heading to you!",
                OrderStatus.DELIVERED: "Your order has been delivered. Enjoy your meal!",
                OrderStatus.CANCELLED: "Your order has been cancelled.",
            }
            if new_status in push_messages:
                background_tasks.add_task(
                    send_push_to_user, cust_user,
                    f"Order #{order.order_number}", push_messages[new_status],
                    {"order_id": str(order.id), "status": new_status.value}
                )

    if order.partner_id:
        try:
            if dp and dp.user:
                partner_push_msgs = {
                    OrderStatus.CANCELLED: f"Order #{order.order_number} has been cancelled.",
                    OrderStatus.PREPARING: f"Order #{order.order_number} is being prepared. Get ready for pickup!",
                }
                if new_status in partner_push_msgs:
                    background_tasks.add_task(
                        send_push_to_user, dp.user,
                        f"Order #{order.order_number}", partner_push_msgs[new_status],
                        {"order_id": str(order.id), "status": new_status.value, "type": "delivery_update"}
                    )
        except NameError:
            pass

    return {"message": f"Order status updated to {new_status.value}"}

async def auto_assign_partner(order: Order, db: AsyncSession):
    rest_result = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
    restaurant = rest_result.scalar_one_or_none()
    if not restaurant or not restaurant.lat or not restaurant.lng:
        return None

    partners_result = await db.execute(
        select(DeliveryPartner).options(selectinload(DeliveryPartner.user)).where(DeliveryPartner.is_approved == True, DeliveryPartner.is_online == True)
    )
    partners = partners_result.scalars().all()

    best_partner = None
    best_score = -1

    for partner in partners:
        if not partner.current_lat or not partner.current_lng:
            continue
        distance = haversine_distance(restaurant.lat, restaurant.lng, partner.current_lat, partner.current_lng)
        if distance > 10:
            continue

        active_orders = await db.execute(
            select(func.count(Order.id)).where(
                Order.partner_id == partner.id,
                Order.status.in_([OrderStatus.PARTNER_ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY])
            )
        )
        active_count = active_orders.scalar() or 0

        score = (1 / (distance + 0.1)) * 10 + (partner.rating or 0) - (active_count * 2)
        if score > best_score:
            best_score = score
            best_partner = partner

    if not best_partner:
        return None

    order.partner_id = best_partner.id
    order.status = OrderStatus.PARTNER_ASSIGNED
    await db.commit()

    cust_result = await db.execute(select(Customer).where(Customer.id == order.customer_id))
    cust = cust_result.scalar_one_or_none()
    partner_name = best_partner.user.name if best_partner.user else "A delivery partner"
    if cust:
        await create_notification(db, cust.user_id, f"Order #{order.order_number}",
            f"{partner_name} has been assigned to deliver your order!",
            "order", {"order_id": str(order.id)})
        cust_user_result = await db.execute(select(User).where(User.id == cust.user_id))
        cust_user = cust_user_result.scalar_one_or_none()
        if cust_user:
            import asyncio as _asyncio
            _asyncio.ensure_future(
                _async_push(cust_user, f"Order #{order.order_number}",
                    f"{partner_name} is on the way to pick up your order!",
                    {"order_id": str(order.id), "status": "partner_assigned", "type": "order_update"})
            )

    restaurant_name = order.restaurant.name if order.restaurant else "Restaurant"
    if best_partner.user:
        await create_notification(db, best_partner.user_id, "New Delivery Order!",
            f"You've been assigned Order #{order.order_number} from {restaurant_name}. Head to the restaurant for pickup!",
            "order", {"order_id": str(order.id)})
        import asyncio as _asyncio
        _asyncio.ensure_future(
            _async_push(best_partner.user, "New Delivery Order! 🛵",
                f"Order #{order.order_number} from {restaurant_name} — Head to the restaurant!",
                {"order_id": str(order.id), "status": "partner_assigned", "type": "new_delivery"})
        )

    await db.commit()

    notify_order_update(str(order.id), {
        "type": "status_update", "status": "partner_assigned",
        "order_number": order.order_number,
        "timestamp": datetime.utcnow().isoformat()
    })

    # Push to partner SSE stream for instant in-app alert
    from app.routers.realtime import notify_partner_new_order
    notify_partner_new_order(str(best_partner.id), {
        "type": "new_delivery",
        "order_id": str(order.id),
        "order_number": order.order_number,
        "restaurant_name": restaurant_name,
        "restaurant_lat": restaurant.lat,
        "restaurant_lng": restaurant.lng,
        "restaurant_address": restaurant.address,
        "delivery_charge": float(order.delivery_charge or 0),
        "payment_method": order.payment_method.value if order.payment_method else "online",
        "grand_total": float(order.grand_total or 0),
        "timestamp": datetime.utcnow().isoformat()
    })

    return best_partner

@router.get("/{order_id}/nearby-partners")
async def get_nearby_partners(order_id: UUID, user: User = Depends(require_role("admin", "restaurant")), db: AsyncSession = Depends(get_db)):
    from app.models.user import UserRole
    result = await db.execute(select(Order).options(selectinload(Order.restaurant)).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        own_restaurant = rest.scalar_one_or_none()
        if not own_restaurant or order.restaurant_id != own_restaurant.id:
            raise HTTPException(status_code=403, detail="Access denied")

    restaurant = order.restaurant
    if not restaurant or not restaurant.lat:
        return {"partners": [], "all_partners": []}

    partners_result = await db.execute(
        select(DeliveryPartner).options(selectinload(DeliveryPartner.user)).where(
            DeliveryPartner.is_approved == True
        )
    )
    partners = partners_result.scalars().all()
    nearby = []
    all_partners = []
    for p in partners:
        active_result = await db.execute(
            select(func.count(Order.id)).where(
                Order.partner_id == p.id,
                Order.status.in_([OrderStatus.PARTNER_ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY])
            )
        )
        active_count = active_result.scalar() or 0

        has_location = p.current_lat and p.current_lng
        dist = haversine_distance(restaurant.lat, restaurant.lng, p.current_lat, p.current_lng) if has_location else None
        speed_kmh = 25
        eta_min = max(1, round((dist / speed_kmh) * 60)) if dist is not None else None

        partner_data = {
            "id": str(p.id),
            "name": p.user.name if p.user else "Partner",
            "phone": p.user.phone if p.user else None,
            "photo": p.photo,
            "vehicle_type": p.vehicle_type or "Bike",
            "vehicle_number": p.vehicle_number,
            "rating": p.rating or 0,
            "distance_km": round(dist, 1) if dist is not None else None,
            "eta_minutes": eta_min,
            "active_orders": active_count,
            "lat": p.current_lat,
            "lng": p.current_lng,
            "is_online": p.is_online
        }
        all_partners.append(partner_data)

        if p.is_online and has_location and dist is not None and dist <= 10:
            nearby.append(partner_data)

    nearby.sort(key=lambda x: x["eta_minutes"] or 999)
    all_partners.sort(key=lambda x: (0 if x["is_online"] else 1, x["eta_minutes"] or 999))
    return {"partners": nearby, "all_partners": all_partners, "restaurant_lat": restaurant.lat, "restaurant_lng": restaurant.lng}

@router.post("/{order_id}/assign-partner")
async def assign_partner(order_id: UUID, user: User = Depends(require_role("admin", "restaurant")), db: AsyncSession = Depends(get_db)):
    from app.models.user import UserRole
    result = await db.execute(select(Order).options(selectinload(Order.restaurant)).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        own_restaurant = rest.scalar_one_or_none()
        if not own_restaurant or order.restaurant_id != own_restaurant.id:
            raise HTTPException(status_code=403, detail="Access denied")

    if order.status not in (OrderStatus.PREPARING,):
        raise HTTPException(status_code=400, detail=f"Cannot assign partner when order is '{order.status.value}'. Order must be in 'preparing' status.")

    assigned = await auto_assign_partner(order, db)
    if not assigned:
        return {"message": "No available delivery partners nearby", "assigned": False}

    return {
        "message": "Delivery partner assigned",
        "assigned": True,
        "partner": {
            "id": str(assigned.id),
            "name": assigned.user.name if hasattr(assigned, 'user') and assigned.user else "Partner"
        }
    }

@router.post("/{order_id}/assign-specific-partner")
async def assign_specific_partner(order_id: UUID, request: Request, user: User = Depends(require_role("admin", "restaurant")), db: AsyncSession = Depends(get_db)):
    from app.models.user import UserRole
    data = await request.json()
    partner_id_str = data.get("partner_id")
    if not partner_id_str:
        raise HTTPException(status_code=400, detail="partner_id is required")
    try:
        partner_id = UUID(partner_id_str) if isinstance(partner_id_str, str) else partner_id_str
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid partner_id format")

    result = await db.execute(select(Order).options(selectinload(Order.restaurant), selectinload(Order.customer)).where(Order.id == order_id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        own_restaurant = rest.scalar_one_or_none()
        if not own_restaurant or order.restaurant_id != own_restaurant.id:
            raise HTTPException(status_code=403, detail="Access denied")

    if order.status not in (OrderStatus.PREPARING,):
        raise HTTPException(status_code=400, detail=f"Cannot assign partner when order is '{order.status.value}'. Order must be in 'preparing' status.")

    partner_result = await db.execute(
        select(DeliveryPartner).options(selectinload(DeliveryPartner.user)).where(DeliveryPartner.id == partner_id)
    )
    partner = partner_result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Delivery partner not found")

    order.partner_id = partner.id
    order.status = OrderStatus.PARTNER_ASSIGNED

    if order.customer:
        await create_notification(db, order.customer.user_id, f"Order #{order.order_number}",
            f"{partner.user.name if partner.user else 'A partner'} has been assigned to deliver your order!",
            "order", f'{{"order_id": "{str(order.id)}"}}')

    restaurant_name = order.restaurant.name if order.restaurant else "Restaurant"
    if partner.user:
        await create_notification(db, partner.user_id, "New Delivery Order!",
            f"You've been assigned Order #{order.order_number} from {restaurant_name}. Head to the restaurant for pickup!",
            "order", f'{{"order_id": "{str(order.id)}"}}')
        try:
            send_push_to_user(
                partner.user,
                "New Delivery Order!",
                f"Order #{order.order_number} from {restaurant_name} - Head to the restaurant for pickup!",
                {"order_id": str(order.id), "status": "partner_assigned", "type": "new_delivery"}
            )
        except Exception:
            pass

    await db.commit()

    notify_order_update(str(order.id), {
        "status": "partner_assigned",
        "partner": {
            "id": str(partner.id),
            "name": partner.user.name if partner.user else "Partner"
        }
    })

    # Push to partner SSE stream
    rest = order.restaurant
    from app.routers.realtime import notify_partner_new_order
    notify_partner_new_order(str(partner.id), {
        "type": "new_delivery",
        "order_id": str(order.id),
        "order_number": order.order_number,
        "restaurant_name": rest.name if rest else "Restaurant",
        "restaurant_lat": rest.lat if rest else None,
        "restaurant_lng": rest.lng if rest else None,
        "restaurant_address": rest.address if rest else "",
        "delivery_charge": float(order.delivery_charge or 0),
        "payment_method": order.payment_method.value if order.payment_method else "online",
        "grand_total": float(order.grand_total or 0),
        "timestamp": datetime.utcnow().isoformat()
    })

    return {
        "message": "Delivery partner assigned",
        "assigned": True,
        "partner": {
            "id": str(partner.id),
            "name": partner.user.name if partner.user else "Partner"
        }
    }

@router.post("/{order_id}/rate")
async def rate_order(order_id: UUID, data: RatingCreate, user: User = Depends(require_role("customer")), db: AsyncSession = Depends(get_db)):
    cust_result = await db.execute(select(Customer).where(Customer.user_id == user.id))
    customer = cust_result.scalar_one_or_none()

    result = await db.execute(select(Order).where(Order.id == order_id, Order.customer_id == customer.id))
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != OrderStatus.DELIVERED:
        raise HTTPException(status_code=400, detail="Can only rate delivered orders")

    existing = await db.execute(select(Rating).where(Rating.order_id == order_id))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Already rated")

    rating = Rating(
        order_id=order.id, customer_id=customer.id,
        restaurant_id=order.restaurant_id, partner_id=order.partner_id,
        restaurant_rating=data.restaurant_rating, partner_rating=data.partner_rating,
        review_text=data.review_text
    )
    db.add(rating)

    if data.restaurant_rating:
        rest = await db.execute(select(Restaurant).where(Restaurant.id == order.restaurant_id))
        restaurant = rest.scalar_one()
        total = restaurant.total_ratings + 1
        restaurant.rating = ((restaurant.rating * restaurant.total_ratings) + data.restaurant_rating) / total
        restaurant.total_ratings = total

    if data.partner_rating and order.partner_id:
        part = await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == order.partner_id))
        partner = part.scalar_one()
        total = partner.total_ratings + 1
        partner.rating = ((partner.rating * partner.total_ratings) + data.partner_rating) / total
        partner.total_ratings = total

    await db.commit()
    return {"message": "Rating submitted"}

@router.get("/{order_id}/invoice")
async def get_invoice(order_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Order).options(
            selectinload(Order.items),
            selectinload(Order.restaurant)
        ).where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    from app.models.user import UserRole
    if user.role == UserRole.CUSTOMER:
        cust = await db.execute(select(Customer).where(Customer.user_id == user.id))
        customer = cust.scalar_one_or_none()
        if not customer or order.customer_id != customer.id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user.role == UserRole.RESTAURANT:
        rest = await db.execute(select(Restaurant).where(Restaurant.user_id == user.id))
        restaurant_owner = rest.scalar_one_or_none()
        if not restaurant_owner or order.restaurant_id != restaurant_owner.id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user.role == UserRole.PARTNER:
        part = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
        partner_owner = part.scalar_one_or_none()
        if not partner_owner or order.partner_id != partner_owner.id:
            raise HTTPException(status_code=403, detail="Access denied")
    elif user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Access denied")

    order_data = {
        "order_number": order.order_number,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "restaurant": {"name": order.restaurant.name, "address": order.restaurant.address} if order.restaurant else {},
        "delivery_address": order.delivery_address or {},
        "items": [
            {"name": i.item_name, "quantity": i.quantity, "price": i.item_price, "subtotal": i.subtotal}
            for i in order.items
        ],
        "food_total": order.food_total,
        "delivery_charge": order.delivery_charge,
        "grand_total": order.grand_total,
        "payment_method": order.payment_method.value if order.payment_method else "cod",
        "payment_status": order.payment_status.value if order.payment_status else "pending"
    }

    html = generate_invoice_html(order_data)
    return HTMLResponse(content=html)


@router.get("/{order_id}/eta")
async def get_order_eta(order_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """
    Real-time ETA for an order.  Uses Google Maps Distance Matrix (road-based)
    with automatic fallback to Haversine/speed model.
    """
    from app.services.eta import compute_order_eta

    result = await db.execute(
        select(Order).options(
            selectinload(Order.restaurant),
            selectinload(Order.delivery_partner),
        ).where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    from app.models.user import UserRole
    if user.role == UserRole.CUSTOMER:
        cust = await db.execute(select(Customer).where(Customer.user_id == user.id))
        customer = cust.scalar_one_or_none()
        if not customer or order.customer_id != customer.id:
            raise HTTPException(status_code=403, detail="Access denied")

    # Attach delivery_address dict to order for the ETA service
    order._delivery_address_dict = order.delivery_address or {}

    class _OrderWrapper:
        def __init__(self, o):
            self.__dict__.update(o.__dict__)
            self.delivery_address = o.delivery_address or {}
            self.restaurant = o.restaurant
            self.delivery_partner = o.delivery_partner
            self.status = o.status.value if hasattr(o.status, 'value') else o.status
            self.estimated_prep_time = o.estimated_prep_time
            self.created_at = o.created_at

    eta = await compute_order_eta(_OrderWrapper(order))
    return eta


@router.get("/{order_id}/contact")
async def get_order_contact(order_id: UUID, user: User = Depends(require_role("partner")), db: AsyncSession = Depends(get_db)):
    """Returns the customer phone number for the delivery partner to call."""
    from app.models.delivery_partner import DeliveryPartner
    partner_result = await db.execute(select(DeliveryPartner).where(DeliveryPartner.user_id == user.id))
    partner = partner_result.scalar_one_or_none()
    if not partner:
        raise HTTPException(status_code=404, detail="Partner not found")

    order_result = await db.execute(
        select(Order).options(selectinload(Order.customer))
        .where(Order.id == order_id, Order.partner_id == partner.id)
    )
    order = order_result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found or not assigned to you")

    if not order.customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    cust_user = (await db.execute(select(User).where(User.id == order.customer.user_id))).scalar_one_or_none()
    if not cust_user:
        raise HTTPException(status_code=404, detail="Customer contact not available")

    return {"phone": cust_user.phone, "name": cust_user.name}
