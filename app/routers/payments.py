from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models.order import Order, PaymentStatus
from app.models.payment import Payment
from app.models.user import User
from app.config import settings
from app.services.auth import get_current_user
from app.services.payments import create_razorpay_order, razorpay_configured, verify_payment_signature, verify_webhook_signature

router = APIRouter(prefix="/payments", tags=["Payments"])

@router.get("/config")
async def payment_config():
    return {"razorpay_enabled": razorpay_configured(), "key_id": settings.RAZORPAY_KEY_ID if razorpay_configured() else ""}

@router.post("/create-order")
async def create_payment_order(data: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    order_id = data.get("order_id")
    if not order_id:
        raise HTTPException(status_code=400, detail="order_id is required")
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if not razorpay_configured():
        raise HTTPException(status_code=503, detail="Online payments are not configured yet")
    rp_order = await create_razorpay_order(order.grand_total, order.order_number, {"order_id": str(order.id)})
    order.razorpay_order_id = rp_order.get("id")
    payment = (await db.execute(select(Payment).where(Payment.order_id == order.id))).scalar_one_or_none()
    if not payment:
        payment = Payment(order_id=order.id, amount=order.grand_total, payment_method=order.payment_method, status=PaymentStatus.PENDING)
        db.add(payment)
    payment.razorpay_order_id = rp_order.get("id")
    await db.commit()
    return {"key_id": settings.RAZORPAY_KEY_ID, "razorpay_order_id": rp_order.get("id"), "amount": rp_order.get("amount"), "currency": "INR", "order_id": str(order.id)}

@router.post("/verify")
async def verify_payment(data: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    order_id = data.get("order_id")
    razorpay_order_id = data.get("razorpay_order_id")
    razorpay_payment_id = data.get("razorpay_payment_id")
    razorpay_signature = data.get("razorpay_signature")
    if not all([order_id, razorpay_order_id, razorpay_payment_id, razorpay_signature]):
        raise HTTPException(status_code=400, detail="Missing Razorpay verification fields")
    if not verify_payment_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature):
        raise HTTPException(status_code=400, detail="Invalid payment signature")
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    order.payment_status = PaymentStatus.SUCCESS
    order.razorpay_order_id = razorpay_order_id
    order.razorpay_payment_id = razorpay_payment_id
    payment = (await db.execute(select(Payment).where(Payment.order_id == order.id))).scalar_one_or_none()
    if payment:
        payment.status = PaymentStatus.SUCCESS
        payment.razorpay_order_id = razorpay_order_id
        payment.razorpay_payment_id = razorpay_payment_id
        payment.razorpay_signature = razorpay_signature
    await db.commit()
    return {"message": "Payment verified", "payment_status": "success"}

@router.post("/webhook")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not verify_webhook_signature(body, signature):
        raise HTTPException(status_code=400, detail="Invalid webhook signature")
    payload = await request.json()
    event = payload.get("event")
    entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    razorpay_order_id = entity.get("order_id")
    if event == "payment.captured" and razorpay_order_id:
        payment = (await db.execute(select(Payment).where(Payment.razorpay_order_id == razorpay_order_id))).scalar_one_or_none()
        if payment:
            payment.status = PaymentStatus.SUCCESS
            payment.razorpay_payment_id = entity.get("id")
            order = (await db.execute(select(Order).where(Order.id == payment.order_id))).scalar_one_or_none()
            if order:
                order.payment_status = PaymentStatus.SUCCESS
                order.razorpay_payment_id = entity.get("id")
            await db.commit()
    return {"received": True}