from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_db
from app.models.user import User, UserRole
from app.models.customer import Customer
from app.models.delivery_partner import DeliveryPartner
from app.schemas.auth import (
    CustomerRegister, CustomerLogin, RestaurantRegister, RestaurantLogin,
    PartnerRegister, PartnerLogin, AdminLogin, TokenResponse, RefreshTokenRequest
)
from app.services.auth import (
    hash_password, verify_password, create_access_token,
    create_refresh_token, decode_token
)
from app.config import settings
from app.services.email import send_welcome_email
from app.services.firebase import get_phone_from_firebase_token
from app.services.fast2sms import (
    generate_otp, store_otp_db, verify_otp_db,
    consume_verified_otp_db, send_otp_via_fast2sms
)
import re
import asyncio

router = APIRouter(prefix="/auth", tags=["Authentication"])

@router.get("/firebase-config")
async def get_firebase_config():
    return {
        "apiKey": settings.FIREBASE_API_KEY,
        "authDomain": settings.FIREBASE_AUTH_DOMAIN,
        "projectId": settings.FIREBASE_PROJECT_ID,
        "storageBucket": settings.FIREBASE_STORAGE_BUCKET,
        "appId": settings.FIREBASE_APP_ID,
        "messagingSenderId": settings.FIREBASE_MESSAGING_SENDER_ID,
        "measurementId": settings.FIREBASE_MEASUREMENT_ID,
        "vapidKey": settings.FIREBASE_VAPID_KEY
    }

def validate_phone(phone: str) -> str:
    cleaned = re.sub(r'[^0-9+]', '', phone)
    if not cleaned.startswith('+91'):
        cleaned = '+91' + cleaned.lstrip('+')
    if len(cleaned) != 13:
        raise HTTPException(status_code=400, detail="Invalid phone number. Use Indian format +91XXXXXXXXXX")
    return cleaned

@router.post("/phone-check")
async def phone_check(data: dict, db: AsyncSession = Depends(get_db)):
    """
    Check if a phone number is registered.
    - Registered customer  → issue tokens immediately (no OTP needed)
    - Unknown number       → send OTP for new-user registration, return action=new_user
    """
    phone_raw = data.get("phone", "")
    try:
        phone = validate_phone(phone_raw)
    except HTTPException as e:
        raise e

    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.CUSTOMER))
    user = result.scalar_one_or_none()

    if user:
        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account is suspended. Contact support.")
        access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
        refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})
        return {
            "action": "login",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "user_id": str(user.id),
            "role": user.role.value,
            "name": user.name
        }

    # New user — send OTP for registration
    otp = generate_otp()
    number_only = phone.replace("+91", "")
    await store_otp_db(db, number_only, otp)
    success = await send_otp_via_fast2sms(phone, otp)
    if not success:
        raise HTTPException(status_code=503, detail="Failed to send OTP. Please try again.")

    return {"action": "new_user"}


@router.post("/send-otp")
async def send_otp_endpoint(data: dict, db: AsyncSession = Depends(get_db)):
    phone_raw = data.get("phone", "")
    try:
        phone = validate_phone(phone_raw)
    except HTTPException as e:
        raise e

    otp = generate_otp()
    number_only = phone.replace("+91", "")

    await store_otp_db(db, number_only, otp)

    success = await send_otp_via_fast2sms(phone, otp)
    if not success:
        raise HTTPException(status_code=503, detail="Failed to send OTP. Please try again.")

    return {"message": "OTP sent successfully"}


@router.post("/verify-otp")
async def verify_otp_endpoint(data: dict, db: AsyncSession = Depends(get_db)):
    phone_raw = data.get("phone", "")
    otp = data.get("otp", "")

    try:
        phone = validate_phone(phone_raw)
    except HTTPException as e:
        raise e

    number_only = phone.replace("+91", "")
    if not await verify_otp_db(db, number_only, otp):
        raise HTTPException(status_code=400, detail="Invalid or expired OTP. Please try again.")

    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.CUSTOMER))
    user = result.scalar_one_or_none()

    if user:
        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account is suspended. Contact support.")
        access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
        refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})
        return {
            "action": "login",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "user_id": str(user.id),
            "role": user.role.value,
            "name": user.name
        }

    return {"action": "register"}


@router.post("/register-otp", response_model=TokenResponse)
async def register_via_otp(data: dict, db: AsyncSession = Depends(get_db)):
    phone_raw = data.get("phone", "")
    name = data.get("name", "").strip()

    if not name or len(name) < 2:
        raise HTTPException(status_code=400, detail="Please provide your name")

    try:
        phone = validate_phone(phone_raw)
    except HTTPException as e:
        raise e

    number_only = phone.replace("+91", "")

    if not await consume_verified_otp_db(db, number_only):
        raise HTTPException(status_code=400, detail="OTP session expired. Please start over.")

    existing = await db.execute(select(User).where(User.phone == phone))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Phone number already registered. Please login.")

    user = User(
        phone=phone,
        name=name,
        role=UserRole.CUSTOMER,
        password_hash=hash_password(phone[-4:] + "otp"),
        is_verified=True
    )
    db.add(user)
    await db.flush()

    customer = Customer(user_id=user.id)
    db.add(customer)
    await db.commit()
    await db.refresh(user)

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        user_id=str(user.id),
        role=user.role.value,
        name=user.name
    )


@router.post("/customer/register", response_model=TokenResponse)
async def register_customer(data: CustomerRegister, db: AsyncSession = Depends(get_db)):
    phone = validate_phone(data.phone)
    existing = await db.execute(select(User).where(User.phone == phone))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Phone number already registered")

    user = User(phone=phone, name=data.name, role=UserRole.CUSTOMER, password_hash=hash_password(data.password), is_verified=True)
    db.add(user)
    await db.flush()

    customer = Customer(user_id=user.id)
    db.add(customer)
    await db.commit()
    await db.refresh(user)

    if user.email:
        asyncio.create_task(send_welcome_email(user.email, user.name))

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/customer/otp-login")
async def otp_login_customer(data: dict, db: AsyncSession = Depends(get_db)):
    firebase_token = data.get("firebase_token")
    if not firebase_token:
        raise HTTPException(status_code=400, detail="Firebase token is required")

    verified_phone = get_phone_from_firebase_token(firebase_token)
    if not verified_phone:
        raise HTTPException(status_code=401, detail="Invalid or expired OTP token")

    phone = validate_phone(data.get("phone", ""))
    if verified_phone != phone:
        raise HTTPException(status_code=401, detail="Phone number mismatch")

    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.CUSTOMER))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="No account found with this phone number. Please register first.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is suspended")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/partner/otp-login")
async def otp_login_partner(data: dict, db: AsyncSession = Depends(get_db)):
    firebase_token = data.get("firebase_token")
    if not firebase_token:
        raise HTTPException(status_code=400, detail="Firebase token is required")

    verified_phone = get_phone_from_firebase_token(firebase_token)
    if not verified_phone:
        raise HTTPException(status_code=401, detail="Invalid or expired OTP token")

    phone = validate_phone(data.get("phone", ""))
    if verified_phone != phone:
        raise HTTPException(status_code=401, detail="Phone number mismatch")

    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.PARTNER))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="No partner account found. Please register first.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is suspended")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/customer/login", response_model=TokenResponse)
async def login_customer(data: CustomerLogin, db: AsyncSession = Depends(get_db)):
    phone = validate_phone(data.phone)
    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.CUSTOMER))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid phone number or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is suspended")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/restaurant/register", response_model=TokenResponse)
async def register_restaurant(data: RestaurantRegister, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == data.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        email=data.email, name=data.name, role=UserRole.RESTAURANT,
        password_hash=hash_password(data.password), is_verified=True
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/restaurant/login", response_model=TokenResponse)
async def login_restaurant(data: RestaurantLogin, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email, User.role == UserRole.RESTAURANT))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is suspended")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/partner/register", response_model=TokenResponse)
async def register_partner(data: PartnerRegister, db: AsyncSession = Depends(get_db)):
    phone = validate_phone(data.phone)
    existing = await db.execute(select(User).where(User.phone == phone))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Phone number already registered")

    user = User(phone=phone, name=data.name, role=UserRole.PARTNER, password_hash=hash_password(data.password), is_verified=True)
    db.add(user)
    await db.flush()

    partner = DeliveryPartner(user_id=user.id)
    db.add(partner)
    await db.commit()
    await db.refresh(user)

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/partner/login", response_model=TokenResponse)
async def login_partner(data: PartnerLogin, db: AsyncSession = Depends(get_db)):
    phone = validate_phone(data.phone)
    result = await db.execute(select(User).where(User.phone == phone, User.role == UserRole.PARTNER))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid phone number or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is suspended")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/admin/login", response_model=TokenResponse)
async def login_admin(data: AdminLogin, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == data.email, User.role == UserRole.ADMIN))
    user = result.scalar_one_or_none()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )

@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(data: RefreshTokenRequest, db: AsyncSession = Depends(get_db)):
    payload = decode_token(data.refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    user_id = payload.get("sub")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    access_token = create_access_token({"sub": str(user.id), "role": user.role.value})
    new_refresh_token = create_refresh_token({"sub": str(user.id), "role": user.role.value})

    return TokenResponse(
        access_token=access_token, refresh_token=new_refresh_token,
        user_id=str(user.id), role=user.role.value, name=user.name
    )
