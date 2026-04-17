from sqlalchemy import Column, String, Float, Boolean
from app.database import Base

class OTPRecord(Base):
    __tablename__ = "otp_records"

    phone = Column(String(15), primary_key=True)
    otp = Column(String(6), nullable=False)
    expires_at = Column(Float, nullable=False)
    is_verified = Column(Boolean, default=False)
