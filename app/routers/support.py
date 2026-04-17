from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models.user import User
from app.models.admin_config import SupportTicket, SupportTicketStatus
from app.services.auth import get_current_user

router = APIRouter(prefix="/support", tags=["Support"])


class TicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=255)
    message: str = Field(min_length=5, max_length=4000)


@router.post("/tickets")
async def create_ticket(
    data: TicketCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ticket = SupportTicket(
        user_id=user.id,
        user_name=user.name,
        user_contact=user.email or user.phone,
        user_role=user.role.value,
        subject=data.subject.strip(),
        message=data.message.strip(),
        status=SupportTicketStatus.OPEN,
    )
    db.add(ticket)
    await db.commit()
    await db.refresh(ticket)
    return {"id": str(ticket.id), "status": ticket.status.value, "message": "Ticket submitted"}


@router.get("/tickets/mine")
async def my_tickets(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(SupportTicket)
        .where(SupportTicket.user_id == user.id)
        .order_by(SupportTicket.created_at.desc())
    )
    rows = result.scalars().all()
    return {"tickets": [
        {
            "id": str(t.id),
            "subject": t.subject,
            "message": t.message,
            "status": t.status.value,
            "admin_response": t.admin_response,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "updated_at": t.updated_at.isoformat() if t.updated_at else None,
        } for t in rows
    ]}
