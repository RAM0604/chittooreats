from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.config import settings

from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

DATABASE_URL = settings.DATABASE_URL
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)

parsed = urlparse(DATABASE_URL)
params = parse_qs(parsed.query)
params.pop("sslmode", None)
clean_query = urlencode(params, doseq=True)
DATABASE_URL = urlunparse(parsed._replace(query=clean_query))

ssl_param = parse_qs(urlparse(settings.DATABASE_URL).query).get("sslmode", [None])[0]
connect_args = {}
if ssl_param == "disable":
    connect_args["ssl"] = False

engine = create_async_engine(DATABASE_URL, echo=False, pool_size=20, max_overflow=10, connect_args=connect_args)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()

async def init_db():
    from app.models.user import User
    from app.models.customer import Customer, CustomerAddress
    from app.models.restaurant import Restaurant, MenuCategory, MenuItem
    from app.models.delivery_partner import DeliveryPartner
    from app.models.order import Order, OrderItem
    from app.models.payment import Payment, Payout, Subscription
    from app.models.rating import Rating, Notification
    from app.models.otp import OTPRecord
    from app.models.admin_config import SubscriptionPlanConfig, SupportTicket

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
