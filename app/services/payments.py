import base64
import hashlib
import hmac
import httpx
from app.config import settings

def razorpay_configured() -> bool:
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)

def razorpay_headers():
    token = base64.b64encode(f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode()).decode()
    return {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

async def create_razorpay_order(amount_rupees: float, receipt: str, notes: dict | None = None):
    if not razorpay_configured():
        raise RuntimeError("Razorpay credentials are not configured")
    payload = {
        "amount": int(round(amount_rupees * 100)),
        "currency": "INR",
        "receipt": receipt[:40],
        "payment_capture": 1,
        "notes": notes or {}
    }
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post("https://api.razorpay.com/v1/orders", json=payload, headers=razorpay_headers())
        response.raise_for_status()
        return response.json()

def verify_payment_signature(order_id: str, payment_id: str, signature: str) -> bool:
    message = f"{order_id}|{payment_id}"
    expected = hmac.new(settings.RAZORPAY_KEY_SECRET.encode(), message.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

def verify_webhook_signature(body: bytes, signature: str) -> bool:
    if not settings.RAZORPAY_WEBHOOK_SECRET:
        return False
    expected = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

async def create_payout(amount_rupees: float, fund_account_id: str, reference_id: str, purpose: str = "payout"):
    if not razorpay_configured():
        raise RuntimeError("Razorpay credentials are not configured")
    payload = {
        "account_number": "",
        "fund_account_id": fund_account_id,
        "amount": int(round(amount_rupees * 100)),
        "currency": "INR",
        "mode": "IMPS",
        "purpose": purpose,
        "queue_if_low_balance": True,
        "reference_id": reference_id[:40],
        "narration": "ChittoorEats"
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post("https://api.razorpay.com/v1/payouts", json=payload, headers=razorpay_headers())
        response.raise_for_status()
        return response.json()