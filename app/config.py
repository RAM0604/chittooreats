import os
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    DATABASE_URL: str = os.environ.get("DATABASE_URL", "")
    REDIS_URL: str = os.environ.get("REDIS_URL", "")
    SECRET_KEY: str = os.environ.get("SECRET_KEY", "chittoor-eats-secret-key-change-in-production")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    RATE_LIMIT_PER_MINUTE: int = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "120"))
    OTP_RATE_LIMIT_PER_HOUR: int = int(os.environ.get("OTP_RATE_LIMIT_PER_HOUR", "5"))

    FAST2SMS_API_KEY: str = os.environ.get("FAST2SMS_API_KEY", "")

    RAZORPAY_KEY_ID: str = os.environ.get("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET: str = os.environ.get("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET: str = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")

    PUSHER_APP_ID: str = os.environ.get("PUSHER_APP_ID", "")
    PUSHER_KEY: str = os.environ.get("PUSHER_KEY", "")
    PUSHER_SECRET: str = os.environ.get("PUSHER_SECRET", "")
    PUSHER_CLUSTER: str = os.environ.get("PUSHER_CLUSTER", "ap2")
    PUSHER_USE_PRIVATE_CHANNELS: bool = os.environ.get("PUSHER_USE_PRIVATE_CHANNELS", "false").lower() == "true"

    GOOGLE_MAPS_API_KEY: str = os.environ.get("GOOGLE_MAPS_API_KEY", "")

    SMTP_HOST: str = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USER: str = os.environ.get("SMTP_EMAIL", "")
    SMTP_PASSWORD: str = os.environ.get("SMTP_PASSWORD", "")

    FIREBASE_API_KEY: str = os.environ.get("FIREBASE_API_KEY", "")
    FIREBASE_AUTH_DOMAIN: str = os.environ.get("FIREBASE_AUTH_DOMAIN", "")
    FIREBASE_PROJECT_ID: str = os.environ.get("FIREBASE_PROJECT_ID", "")
    FIREBASE_STORAGE_BUCKET: str = os.environ.get("FIREBASE_STORAGE_BUCKET", "")
    FIREBASE_APP_ID: str = os.environ.get("FIREBASE_APP_ID", "")
    FIREBASE_MESSAGING_SENDER_ID: str = os.environ.get("FIREBASE_MESSAGING_SENDER_ID", "")
    FIREBASE_MEASUREMENT_ID: str = os.environ.get("FIREBASE_MEASUREMENT_ID", "")
    FIREBASE_SERVICE_ACCOUNT_JSON: str = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON", "")
    FIREBASE_VAPID_KEY: str = os.environ.get("FIREBASE_VAPID_KEY", "")

    DELIVERY_CHARGE_SLABS: dict = {
        "0-2": 20,
        "2-4": 35,
        "4-6": 50,
        "6+": 65,
        "per_km_above_6": 5
    }

    SUBSCRIPTION_PLANS: dict = {
        "basic": {"price": 2999, "item_limit": 30, "features": ["Listing", "Orders"]},
        "growth": {"price": 4499, "item_limit": 60, "features": ["Listing", "Orders", "Analytics"]},
        "premium": {"price": 5999, "item_limit": -1, "features": ["Listing", "Orders", "Analytics", "Featured", "Priority"]}
    }

    class Config:
        env_file = ".env"

settings = Settings()
