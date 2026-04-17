import httpx
import random
import time
import re
from app.config import settings

OTP_EXPIRY_SECONDS = 600


def _clean_phone(phone: str) -> str:
    cleaned = re.sub(r'[^0-9]', '', phone)
    if cleaned.startswith('91') and len(cleaned) == 12:
        cleaned = cleaned[2:]
    return cleaned


def generate_otp() -> str:
    return str(random.randint(100000, 999999))


async def store_otp_db(db, phone: str, otp: str):
    from app.models.otp import OTPRecord
    from sqlalchemy import delete
    await db.execute(delete(OTPRecord).where(OTPRecord.phone == phone))
    record = OTPRecord(
        phone=phone,
        otp=otp,
        expires_at=time.time() + OTP_EXPIRY_SECONDS,
        is_verified=False
    )
    db.add(record)
    await db.commit()


async def verify_otp_db(db, phone: str, otp: str) -> bool:
    from app.models.otp import OTPRecord
    from sqlalchemy import select
    result = await db.execute(select(OTPRecord).where(OTPRecord.phone == phone))
    record = result.scalar_one_or_none()
    if not record:
        return False
    if time.time() > record.expires_at:
        from sqlalchemy import delete
        await db.execute(delete(OTPRecord).where(OTPRecord.phone == phone))
        await db.commit()
        return False
    if record.otp != otp:
        return False
    record.is_verified = True
    await db.commit()
    return True


async def consume_verified_otp_db(db, phone: str) -> bool:
    from app.models.otp import OTPRecord
    from sqlalchemy import select, delete
    result = await db.execute(select(OTPRecord).where(OTPRecord.phone == phone))
    record = result.scalar_one_or_none()
    if not record or not record.is_verified:
        return False
    if time.time() > record.expires_at:
        await db.execute(delete(OTPRecord).where(OTPRecord.phone == phone))
        await db.commit()
        return False
    await db.execute(delete(OTPRecord).where(OTPRecord.phone == phone))
    await db.commit()
    return True


async def send_otp_via_fast2sms(phone: str, otp: str) -> bool:
    number = _clean_phone(phone)
    api_key = settings.FAST2SMS_API_KEY
    if not api_key:
        print(f"[Fast2SMS] No API key. OTP for {number}: {otp}")
        return True

    url = "https://www.fast2sms.com/dev/bulkV2"
    headers = {
        "authorization": api_key,
        "Content-Type": "application/json"
    }

    otp_payload = {
        "route": "otp",
        "variables_values": otp,
        "numbers": number,
        "flash": 0
    }

    quick_payload = {
        "route": "q",
        "message": f"{otp} is your ChittoorEats OTP. Valid for 10 minutes. Do not share with anyone.",
        "numbers": number,
        "flash": 0
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, headers=headers, json=otp_payload)
            data = response.json()
            print(f"[Fast2SMS OTP route] Response: {data}")
            if data.get("return") is True:
                return True

            if data.get("status_code") == 996:
                print("[Fast2SMS] OTP route needs website verification. Falling back to Q route...")
                response2 = await client.post(url, headers=headers, json=quick_payload)
                data2 = response2.json()
                print(f"[Fast2SMS Q route] Response: {data2}")
                if data2.get("return") is True:
                    return True
                print(f"[Fast2SMS Q route] Failed: {data2}")
                return False

            print(f"[Fast2SMS] Failed: {data}")
            return False
    except Exception as e:
        print(f"[Fast2SMS] Error: {e}")
        return False
