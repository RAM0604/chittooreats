from pydantic import BaseModel
from typing import Optional

class PartnerProfileUpdate(BaseModel):
    aadhaar: Optional[str] = None
    pan: Optional[str] = None
    license_number: Optional[str] = None
    vehicle_type: Optional[str] = None
    vehicle_number: Optional[str] = None
    vehicle_model: Optional[str] = None
    bank_account: Optional[str] = None
    ifsc: Optional[str] = None
    upi_id: Optional[str] = None

class LocationUpdate(BaseModel):
    lat: float
    lng: float

class ToggleOnline(BaseModel):
    is_online: bool
