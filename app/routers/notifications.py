import json
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, func, desc
from uuid import UUID
from app.database import get_db
from app.models.user import User
from app.models.rating import Notification
from app.services.auth import get_current_user

router = APIRouter(prefix="/notifications", tags=["Notifications"])

@router.post("/register-fcm")
async def register_fcm_token(data: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    token = data.get("fcm_token")
    if not token:
        raise HTTPException(status_code=400, detail="FCM token is required")
    existing_tokens = []
    if user.fcm_token:
        try:
            existing_tokens = json.loads(user.fcm_token)
            if not isinstance(existing_tokens, list):
                existing_tokens = [user.fcm_token]
        except (json.JSONDecodeError, TypeError):
            existing_tokens = [user.fcm_token] if user.fcm_token else []
    if token not in existing_tokens:
        existing_tokens.append(token)
    existing_tokens = existing_tokens[-5:]
    user.fcm_token = json.dumps(existing_tokens)
    await db.commit()
    return {"message": "Push notification token registered"}

@router.get("")
async def get_notifications(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(desc(Notification.created_at))
        .limit(50)
    )
    notifications = result.scalars().all()

    unread_result = await db.execute(
        select(func.count(Notification.id))
        .where(Notification.user_id == user.id, Notification.is_read == 0)
    )
    unread_count = unread_result.scalar() or 0

    return {
        "notifications": [
            {
                "id": str(n.id), "title": n.title, "body": n.body,
                "type": n.type, "data": n.data,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat() if n.created_at else None
            }
            for n in notifications
        ],
        "unread_count": unread_count
    }

@router.get("/unread-count")
async def get_unread_count(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(func.count(Notification.id))
        .where(Notification.user_id == user.id, Notification.is_read == 0)
    )
    return {"count": result.scalar() or 0}

@router.post("/mark-read")
async def mark_all_read(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.is_read == 0)
        .values(is_read=1)
    )
    await db.commit()
    return {"message": "All notifications marked as read"}

@router.get("/push-status")
async def get_push_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    import json
    has_token = False
    if user.fcm_token:
        try:
            tokens = json.loads(user.fcm_token)
            has_token = isinstance(tokens, list) and len(tokens) > 0
        except Exception:
            has_token = bool(user.fcm_token)
    return {"has_token": has_token, "permission_required": not has_token}

@router.post("/test-push")
async def send_test_push(user: User = Depends(get_current_user)):
    from app.services.firebase import send_push_to_user
    if not user.fcm_token or user.fcm_token in ("", "[]"):
        raise HTTPException(status_code=400, detail="No FCM token saved. Enable push notifications first.")
    ok = send_push_to_user(
        user,
        "🔔 Test Notification",
        "ChittoorEats push notifications are working!",
        {"type": "test"}
    )
    if ok:
        return {"message": "Test push sent successfully"}
    raise HTTPException(status_code=503, detail="Push failed — check Firebase setup")

@router.post("/{notification_id}/read")
async def mark_one_read(notification_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Notification).where(Notification.id == notification_id, Notification.user_id == user.id)
    )
    notif = result.scalar_one_or_none()
    if not notif:
        raise HTTPException(status_code=404, detail="Notification not found")
    notif.is_read = 1
    await db.commit()
    return {"message": "Marked as read"}
