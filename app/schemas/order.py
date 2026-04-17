from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID

class OrderItemCreate(BaseModel):
    menu_item_id: UUID
    quantity: int = 1
    special_instruction: Optional[str] = None

class OrderCreate(BaseModel):
    restaurant_id: UUID
    items: List[OrderItemCreate]
    delivery_address_id: UUID
    payment_method: str = "cod"
    special_instructions: Optional[str] = None

class OrderStatusUpdate(BaseModel):
    status: str
    estimated_prep_time: Optional[int] = None
    cancel_reason: Optional[str] = None

class RatingCreate(BaseModel):
    restaurant_rating: Optional[int] = None
    partner_rating: Optional[int] = None
    review_text: Optional[str] = None
