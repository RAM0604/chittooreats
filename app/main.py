import os
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager
from app.database import init_db
from app.routers import auth, customer, restaurant, orders, partner, admin, realtime, uploads, notifications, payments
from app.config import settings
from app.services.cache import rate_limit_hit

async def _background_scheduler():
    """Runs periodic background jobs every 60 seconds."""
    import asyncio
    from app.database import async_session
    from app.services.jobs import auto_cancel_timed_out_orders, run_partner_health_check, partner_heartbeat_and_reassign
    while True:
        await asyncio.sleep(60)
        try:
            async with async_session() as db:
                await auto_cancel_timed_out_orders(db)
        except Exception as e:
            print(f"[Scheduler] auto_cancel error: {e}")
        try:
            async with async_session() as db:
                await run_partner_health_check(db)
        except Exception as e:
            print(f"[Scheduler] partner_health error: {e}")
        try:
            async with async_session() as db:
                await partner_heartbeat_and_reassign(db)
        except Exception as e:
            print(f"[Scheduler] partner_heartbeat error: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await seed_admin()
    import asyncio
    task = asyncio.create_task(_background_scheduler())
    yield
    task.cancel()

app = FastAPI(
    title="ChittoorEats API",
    description="Hyperlocal Food Delivery Platform for Chittoor",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

app.include_router(auth.router, prefix="/api")
app.include_router(customer.router, prefix="/api")
app.include_router(restaurant.router, prefix="/api")
app.include_router(orders.router, prefix="/api")
app.include_router(partner.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(realtime.router, prefix="/api")
app.include_router(uploads.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(payments.router, prefix="/api")
from app.routers import support as support_router
app.include_router(support_router.router, prefix="/api")

@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        client_ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "unknown").split(",")[0].strip()
        key = f"rate:{client_ip}:{request.url.path}"
        is_limited, _, retry_after = await rate_limit_hit(key, settings.RATE_LIMIT_PER_MINUTE, 60)
        if is_limited:
            return JSONResponse(status_code=429, content={"detail": "Too many requests. Please try again shortly."}, headers={"Retry-After": str(retry_after)})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), geolocation=(self), payment=(self)"
    return response

@app.get("/sw.js")
async def service_worker():
    return FileResponse("app/static/sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

@app.get("/firebase-messaging-sw.js")
async def firebase_messaging_sw():
    return FileResponse("app/static/firebase-messaging-sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/firebase-cloud-messaging-push-scope", "Cache-Control": "no-cache"})

@app.get("/api/health")
async def health_check():
    return {"status": "ok", "app": "ChittoorEats", "version": "1.0.0"}

@app.get("/")
async def home(request: Request):
    return templates.TemplateResponse(request=request, name="customer/home.html")

@app.get("/restaurant/{slug}")
async def restaurant_page(request: Request, slug: str):
    return templates.TemplateResponse(request=request, name="customer/restaurant.html", context={"slug": slug})

@app.get("/cart")
async def cart_page(request: Request):
    return templates.TemplateResponse(request=request, name="customer/cart.html")

@app.get("/track/{order_id}")
async def track_page(request: Request, order_id: str):
    return templates.TemplateResponse(request=request, name="customer/track.html", context={"order_id": order_id})

@app.get("/my-orders")
async def my_orders_page(request: Request):
    return templates.TemplateResponse(request=request, name="customer/orders.html")

@app.get("/profile")
async def profile_page(request: Request):
    return templates.TemplateResponse(request=request, name="customer/profile.html")

@app.get("/login")
async def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="customer/login.html")

@app.get("/register")
async def register_page(request: Request):
    return templates.TemplateResponse(request=request, name="customer/register.html")

@app.get("/partners")
async def partners_landing(request: Request):
    return templates.TemplateResponse(request=request, name="customer/partners.html")

@app.get("/dashboard")
async def restaurant_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="restaurant/dashboard.html")

@app.get("/dashboard/login")
async def restaurant_login(request: Request):
    return templates.TemplateResponse(request=request, name="restaurant/login.html")

@app.get("/dashboard/register")
async def restaurant_register(request: Request):
    return templates.TemplateResponse(request=request, name="restaurant/register.html")

@app.get("/delivery")
async def delivery_app(request: Request):
    return templates.TemplateResponse(request=request, name="partner/app.html")

@app.get("/delivery/login")
async def delivery_login(request: Request):
    return templates.TemplateResponse(request=request, name="partner/login.html")

@app.get("/admin-panel")
async def admin_panel(request: Request):
    return templates.TemplateResponse(request=request, name="admin/panel.html")

@app.get("/admin-panel/login")
async def admin_login_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin/login.html")

async def seed_admin():
    from app.database import async_session
    from app.models.user import User, UserRole
    from app.services.auth import hash_password
    from sqlalchemy import select

    admin_email = os.environ.get("ADMIN_EMAIL", "admin@chittooreats.com")
    admin_password = os.environ.get("ADMIN_PASSWORD", "admin123")

    async with async_session() as db:
        result = await db.execute(select(User).where(User.role == UserRole.ADMIN))
        if not result.scalar_one_or_none():
            admin_user = User(
                email=admin_email,
                name="Admin",
                role=UserRole.ADMIN,
                password_hash=hash_password(admin_password),
                is_verified=True,
                is_active=True
            )
            db.add(admin_user)
            await db.commit()
