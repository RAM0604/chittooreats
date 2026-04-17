from sqlalchemy.ext.asyncio import AsyncSession
from app.models.rating import Notification
from uuid import UUID
from typing import Optional
import json

async def create_notification(
    db: AsyncSession,
    user_id: UUID,
    title: str,
    body: str,
    notif_type: str = "general",
    data: Optional[dict] = None
):
    notif = Notification(
        user_id=user_id,
        title=title,
        body=body,
        type=notif_type,
        data=json.dumps(data) if isinstance(data, (dict, list)) else data
    )
    db.add(notif)
    return notif
