import uuid
from datetime import datetime
from sqlalchemy import Column, String, Boolean, DateTime, Float, Text, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import Base

class Customer(Base):
    __tablename__ = "customers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), unique=True, nullable=False)
    default_address_id = Column(UUID(as_uuid=True), ForeignKey("customer_addresses.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="customer")
    addresses = relationship("CustomerAddress", back_populates="customer", foreign_keys="CustomerAddress.customer_id")
    orders = relationship("Order", back_populates="customer")
    ratings = relationship("Rating", back_populates="customer")

class CustomerAddress(Base):
    __tablename__ = "customer_addresses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False)
    label = Column(String(50), nullable=False, default="Home")
    address_line = Column(Text, nullable=False)
    city = Column(String(100), nullable=False, default="Chittoor")
    pincode = Column(String(10), nullable=False)
    landmark = Column(String(255), nullable=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    customer = relationship("Customer", back_populates="addresses", foreign_keys=[customer_id])
