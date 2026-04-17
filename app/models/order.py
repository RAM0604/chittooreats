import uuid
from datetime import datetime
from sqlalchemy import Column, String, Boolean, DateTime, Float, Integer, ForeignKey, Text, JSON, Enum as SAEnum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import Base
import enum

class OrderStatus(str, enum.Enum):
    PLACED = "placed"
    ACCEPTED = "accepted"
    PREPARING = "preparing"
    PARTNER_ASSIGNED = "partner_assigned"
    PARTNER_REACHED = "partner_reached"
    PICKED_UP = "picked_up"
    ON_THE_WAY = "on_the_way"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"

class PaymentStatus(str, enum.Enum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    REFUNDED = "refunded"

class PaymentMethod(str, enum.Enum):
    UPI = "upi"
    CARD = "card"
    NETBANKING = "netbanking"
    COD = "cod"

class Order(Base):
    __tablename__ = "orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_number = Column(String(20), unique=True, nullable=False, index=True)
    customer_id = Column(UUID(as_uuid=True), ForeignKey("customers.id"), nullable=False, index=True)
    restaurant_id = Column(UUID(as_uuid=True), ForeignKey("restaurants.id"), nullable=False, index=True)
    partner_id = Column(UUID(as_uuid=True), ForeignKey("delivery_partners.id"), nullable=True, index=True)
    status = Column(SAEnum(OrderStatus), default=OrderStatus.PLACED, index=True)
    payment_method = Column(SAEnum(PaymentMethod), nullable=True)
    payment_status = Column(SAEnum(PaymentStatus), default=PaymentStatus.PENDING)
    food_total = Column(Float, nullable=False)
    delivery_charge = Column(Float, nullable=False, default=0)
    grand_total = Column(Float, nullable=False)
    special_instructions = Column(Text, nullable=True)
    delivery_address = Column(JSON, nullable=False)
    restaurant_snapshot = Column(JSON, nullable=True)
    estimated_prep_time = Column(Integer, nullable=True)
    estimated_delivery_time = Column(Integer, nullable=True)
    accepted_at = Column(DateTime, nullable=True)
    picked_up_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    cancel_reason = Column(Text, nullable=True)
    razorpay_order_id = Column(String(100), nullable=True)
    razorpay_payment_id = Column(String(100), nullable=True)
    invoice_url = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    customer = relationship("Customer", back_populates="orders")
    restaurant = relationship("Restaurant", back_populates="orders")
    delivery_partner = relationship("DeliveryPartner", back_populates="orders")
    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    payment = relationship("Payment", back_populates="order", uselist=False)
    rating = relationship("Rating", back_populates="order", uselist=False)

class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id = Column(UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    menu_item_id = Column(UUID(as_uuid=True), ForeignKey("menu_items.id"), nullable=True)
    item_name = Column(String(255), nullable=False)
    item_price = Column(Float, nullable=False)
    item_photo = Column(Text, nullable=True)
    is_veg = Column(Boolean, default=True)
    quantity = Column(Integer, nullable=False, default=1)
    special_instruction = Column(Text, nullable=True)
    subtotal = Column(Float, nullable=False)

    order = relationship("Order", back_populates="items")
