from pydantic import BaseModel
from typing import Optional, List
from uuid import UUID

class RestaurantCreate(BaseModel):
    name: str
    address: str
    city: str = "Chittoor"
    pincode: str
    lat: float
    lng: float
    delivery_radius_km: float = 5.0
    cuisine_types: Optional[List[str]] = None
    open_time: Optional[str] = None
    close_time: Optional[str] = None
    is_veg: bool = False
    description: Optional[str] = None

class RestaurantUpdate(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    delivery_radius_km: Optional[float] = None
    cuisine_types: Optional[List[str]] = None
    open_time: Optional[str] = None
    close_time: Optional[str] = None
    days_open: Optional[dict] = None
    is_veg: Optional[bool] = None
    avg_prep_time: Optional[int] = None
    description: Optional[str] = None
    is_open: Optional[bool] = None
    is_temporarily_closed: Optional[bool] = None
    pan: Optional[str] = None
    gstin: Optional[str] = None
    fssai: Optional[str] = None
    bank_account: Optional[str] = None
    ifsc: Optional[str] = None
    upi_id: Optional[str] = None

class MenuCategoryCreate(BaseModel):
    name: str
    display_order: int = 0

class MenuCategoryUpdate(BaseModel):
    name: Optional[str] = None
    display_order: Optional[int] = None
    is_active: Optional[bool] = None

class MenuItemCreate(BaseModel):
    category_id: Optional[UUID] = None
    name: str
    description: Optional[str] = None
    price: float
    is_veg: bool = True

class MenuItemUpdate(BaseModel):
    category_id: Optional[UUID] = None
    name: Optional[str] = None
    description: Optional[str] = None
    price: Optional[float] = None
    is_veg: Optional[bool] = None
    is_available: Optional[bool] = None
    display_order: Optional[int] = None
