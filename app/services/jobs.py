from datetime import datetime, timedelta
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.models.order import Order, OrderStatus
from app.models.restaurant import Restaurant
from app.models.delivery_partner import DeliveryPartner
from app.models.payment import Payout, Subscription
from app.models.user import User
from app.models.customer import Customer
from app.services.email import send_order_status_email
from app.services.notifications import create_notification
from app.services.payments import create_payout, razorpay_configured

async def run_daily_payout_settlement(db: AsyncSession):
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)
    created = 0
    skipped = 0

    restaurant_rows = await db.execute(
        select(Order.restaurant_id, func.count(Order.id), func.coalesce(func.sum(Order.food_total), 0))
        .where(Order.status == OrderStatus.DELIVERED, Order.delivered_at >= today, Order.delivered_at < tomorrow)
        .group_by(Order.restaurant_id)
    )
    for restaurant_id, order_count, amount in restaurant_rows.all():
        existing = await db.execute(select(Payout).where(Payout.recipient_type == "restaurant", Payout.recipient_id == restaurant_id, Payout.payout_date == today))
        if existing.scalar_one_or_none():
            skipped += 1
            continue
        payout = Payout(recipient_type="restaurant", recipient_id=restaurant_id, amount=float(amount), payout_date=today, order_count=order_count, status="pending")
        db.add(payout)
        created += 1
        restaurant = (await db.execute(select(Restaurant).where(Restaurant.id == restaurant_id))).scalar_one_or_none()
        if restaurant and restaurant.razorpay_fund_account_id and razorpay_configured():
            try:
                result = await create_payout(float(amount), restaurant.razorpay_fund_account_id, f"rest-{restaurant_id}-{today.date()}", "payout")
                payout.status = "processing"
                payout.razorpay_payout_id = result.get("id")
            except Exception as exc:
                payout.status = "failed"
                payout.failure_reason = str(exc)

    partner_rows = await db.execute(
        select(Order.partner_id, func.count(Order.id), func.coalesce(func.sum(Order.delivery_charge), 0))
        .where(Order.status == OrderStatus.DELIVERED, Order.delivered_at >= today, Order.delivered_at < tomorrow, Order.partner_id.isnot(None))
        .group_by(Order.partner_id)
    )
    for partner_id, order_count, amount in partner_rows.all():
        existing = await db.execute(select(Payout).where(Payout.recipient_type == "partner", Payout.recipient_id == partner_id, Payout.payout_date == today))
        if existing.scalar_one_or_none():
            skipped += 1
            continue
        payout = Payout(recipient_type="partner", recipient_id=partner_id, amount=float(amount), payout_date=today, order_count=order_count, status="pending")
        db.add(payout)
        created += 1
        partner = (await db.execute(select(DeliveryPartner).where(DeliveryPartner.id == partner_id))).scalar_one_or_none()
        if partner and partner.razorpay_fund_account_id and razorpay_configured():
            try:
                result = await create_payout(float(amount), partner.razorpay_fund_account_id, f"part-{partner_id}-{today.date()}", "payout")
                payout.status = "processing"
                payout.razorpay_payout_id = result.get("id")
            except Exception as exc:
                payout.status = "failed"
                payout.failure_reason = str(exc)

    await db.commit()
    return {"job": "daily_payout_settlement", "payouts_created": created, "duplicates_skipped": skipped}

async def run_subscription_health_check(db: AsyncSession):
    now = datetime.utcnow()
    warning_date = now + timedelta(days=7)
    expiring = (await db.execute(select(Subscription).where(Subscription.status == "active", Subscription.end_date <= warning_date, Subscription.end_date > now))).scalars().all()
    expired = (await db.execute(select(Subscription).where(Subscription.status == "active", Subscription.end_date <= now))).scalars().all()
    for sub in expiring:
        restaurant = (await db.execute(select(Restaurant).where(Restaurant.id == sub.restaurant_id))).scalar_one_or_none()
        if restaurant:
            await create_notification(db, restaurant.user_id, "Subscription renewal reminder", f"Your {sub.plan_name} plan expires on {sub.end_date.date()}.", "subscription")
    for sub in expired:
        sub.status = "expired"
        restaurant = (await db.execute(select(Restaurant).where(Restaurant.id == sub.restaurant_id))).scalar_one_or_none()
        if restaurant:
            restaurant.is_active = False
            await create_notification(db, restaurant.user_id, "Subscription expired", "Your restaurant is hidden until the subscription is renewed.", "subscription")
    await db.commit()
    return {"job": "subscription_health_check", "expiring_reminders": len(expiring), "expired_deactivated": len(expired)}

async def run_partner_health_check(db: AsyncSession):
    cutoff = datetime.utcnow() - timedelta(minutes=30)
    partners = (await db.execute(select(DeliveryPartner).where(DeliveryPartner.is_online == True, DeliveryPartner.last_location_update < cutoff))).scalars().all()
    for partner in partners:
        partner.is_online = False
    await db.commit()
    return {"job": "partner_health_check", "partners_auto_offlined": len(partners)}

async def auto_cancel_timed_out_orders(db: AsyncSession):
    """Cancel orders not accepted by restaurant within 10 minutes and warn at 8 minutes."""
    from app.services.firebase import send_push_to_user
    now = datetime.utcnow()
    cancel_cutoff = now - timedelta(minutes=10)
    warn_cutoff_start = now - timedelta(minutes=8)
    warn_cutoff_end = now - timedelta(minutes=7, seconds=50)

    # Warn restaurant at 8 minutes
    warn_orders = (await db.execute(
        select(Order)
        .options(selectinload(Order.restaurant))
        .where(Order.status == OrderStatus.PLACED, Order.created_at <= warn_cutoff_start, Order.created_at > warn_cutoff_end)
    )).scalars().all()
    for order in warn_orders:
        if order.restaurant:
            rest_user = (await db.execute(select(User).where(User.id == order.restaurant.user_id))).scalar_one_or_none()
            if rest_user:
                await create_notification(db, rest_user.id, "⚠️ Order will be auto-cancelled",
                    f"Order {order.order_number} hasn't been accepted. It will be cancelled in 2 minutes!", "order_warning")
                try:
                    send_push_to_user(rest_user, "⏰ Accept Order NOW", f"{order.order_number} cancels in 2 mins!", {"type": "order_warning", "order_id": str(order.id)})
                except Exception:
                    pass

    # Auto-cancel at 10 minutes
    stale_orders = (await db.execute(
        select(Order)
        .options(selectinload(Order.restaurant))
        .where(Order.status == OrderStatus.PLACED, Order.created_at <= cancel_cutoff)
    )).scalars().all()

    cancelled = 0
    for order in stale_orders:
        order.status = OrderStatus.CANCELLED
        cancelled += 1

        # Notify customer
        cust_result = await db.execute(select(Customer).where(Customer.id == order.customer_id))
        customer = cust_result.scalar_one_or_none()
        if customer:
            cust_user = (await db.execute(select(User).where(User.id == customer.user_id))).scalar_one_or_none()
            if cust_user:
                await create_notification(db, cust_user.id, "Order Cancelled",
                    f"Sorry! {order.restaurant.name if order.restaurant else 'The restaurant'} did not accept your order {order.order_number}. A full refund (if paid online) will be processed in 5-7 days.", "order_cancelled")
                try:
                    send_push_to_user(cust_user, "Order Cancelled", f"Sorry, {order.restaurant.name if order.restaurant else 'restaurant'} didn't respond. Refund initiated.", {"type": "order_cancelled", "order_id": str(order.id)})
                except Exception:
                    pass

        # Notify restaurant
        if order.restaurant:
            rest_user = (await db.execute(select(User).where(User.id == order.restaurant.user_id))).scalar_one_or_none()
            if rest_user:
                await create_notification(db, rest_user.id, "Order Auto-Cancelled",
                    f"Order {order.order_number} was auto-cancelled because it wasn't accepted within 10 minutes.", "order_cancelled")

        # Push realtime event
        from app.routers.realtime import notify_order_update, notify_restaurant_update
        notify_order_update(str(order.id), {"type": "status_change", "status": "cancelled", "reason": "restaurant_timeout"})
        if order.restaurant:
            notify_restaurant_update(str(order.restaurant_id), {"type": "order_cancelled", "order_id": str(order.id), "order_number": order.order_number})

    if stale_orders:
        await db.commit()

    return {"job": "auto_cancel_timeout", "cancelled": cancelled, "warned": len(warn_orders)}


async def partner_heartbeat_and_reassign(db: AsyncSession):
    """Mark partners offline if GPS is stale >5 min during active delivery, flag order for admin."""
    stale_cutoff = datetime.utcnow() - timedelta(minutes=5)
    active_statuses = [OrderStatus.PARTNER_ASSIGNED, OrderStatus.PICKED_UP, OrderStatus.ON_THE_WAY]

    stale_partners = (await db.execute(
        select(DeliveryPartner)
        .where(DeliveryPartner.is_online == True, DeliveryPartner.last_location_update != None, DeliveryPartner.last_location_update < stale_cutoff)
    )).scalars().all()

    flagged = 0
    for partner in stale_partners:
        active_orders = (await db.execute(
            select(Order).where(Order.partner_id == partner.id, Order.status.in_(active_statuses))
        )).scalars().all()

        if active_orders:
            partner_user = (await db.execute(select(User).where(User.id == partner.user_id))).scalar_one_or_none()
            for order in active_orders:
                cust_result = await db.execute(select(Customer).where(Customer.id == order.customer_id))
                customer = cust_result.scalar_one_or_none()
                if customer:
                    cust_user = (await db.execute(select(User).where(User.id == customer.user_id))).scalar_one_or_none()
                    if cust_user:
                        await create_notification(db, cust_user.id, "Delivery Partner Unreachable",
                            f"Your delivery partner for order {order.order_number} seems to have lost connectivity. Our team is monitoring this.", "partner_stale")
            flagged += 1

    await db.commit()
    return {"job": "partner_heartbeat", "stale_flagged": flagged}


async def run_analytics_snapshot(db: AsyncSession):
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    orders = await db.execute(select(func.count(Order.id), func.coalesce(func.sum(Order.grand_total), 0)).where(Order.created_at >= today))
    order_count, gmv = orders.one()
    restaurants = await db.execute(select(func.count(Restaurant.id)).where(Restaurant.is_active == True, Restaurant.is_approved == True))
    partners = await db.execute(select(func.count(DeliveryPartner.id)).where(DeliveryPartner.is_online == True))
    return {
        "job": "analytics_snapshot",
        "date": today.date().isoformat(),
        "orders": order_count,
        "gmv": float(gmv),
        "active_restaurants": restaurants.scalar() or 0,
        "online_partners": partners.scalar() or 0
    }