from pydantic import BaseModel, EmailStr
from typing import Optional

class CustomerRegister(BaseModel):
    phone: str
    name: str
    password: str

class CustomerLogin(BaseModel):
    phone: str
    password: str

class RestaurantRegister(BaseModel):
    email: EmailStr
    password: str
    name: str
    restaurant_name: str

class RestaurantLogin(BaseModel):
    email: EmailStr
    password: str

class PartnerRegister(BaseModel):
    phone: str
    name: str
    password: str

class PartnerLogin(BaseModel):
    phone: str
    password: str

class AdminLogin(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str
    role: str
    name: str

class RefreshTokenRequest(BaseModel):
    refresh_token: str
