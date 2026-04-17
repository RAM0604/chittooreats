from pydantic import BaseModel
from typing import Optional

class AddressCreate(BaseModel):
    label: str = "Home"
    address_line: str
    city: str = "Chittoor"
    pincode: Optional[str] = None
    landmark: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    is_default: bool = False

class AddressUpdate(BaseModel):
    label: Optional[str] = None
    address_line: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None
    landmark: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    is_default: Optional[bool] = None

class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
