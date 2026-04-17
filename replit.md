# Workspace

## Overview

ChittoorEats — Hyperlocal Food Delivery Platform for Chittoor, India. Full-stack application with Python FastAPI backend and HTML/CSS/Vanilla JS frontend (no React).

## Stack

- **Backend**: Python FastAPI + SQLAlchemy async + PostgreSQL
- **Frontend**: HTML/CSS/Vanilla JS with Jinja2 templates
- **Auth**: JWT (access + refresh tokens) via python-jose + bcrypt
- **Real-time**: Pusher Channels for production push events with SSE fallback for live order tracking
- **Maps**: Leaflet.js (free, no API key)
- **Charts**: Chart.js 4.4.0 (CDN)
- **Package manager**: pnpm (monorepo), pip (Python dependencies)
- **PWA**: manifest.json, service worker, installable

## Structure

```text
workspace/
├── app/                        # FastAPI application
│   ├── main.py                 # App entry, routes, lifespan, admin seed
│   ├── config.py               # Settings (DB URL, JWT secret, etc.)
│   ├── database.py             # SQLAlchemy async engine + session
│   ├── models/                 # SQLAlchemy models
│   │   ├── user.py             # User (all roles: customer, restaurant, partner, admin)
│   │   ├── customer.py         # Customer profile + addresses
│   │   ├── restaurant.py       # Restaurant, MenuCategory, MenuItem
│   │   ├── delivery_partner.py # DeliveryPartner
│   │   ├── order.py            # Order, OrderItem, OrderStatus, PaymentMethod
│   │   ├── payment.py          # Payment
│   │   └── rating.py           # Rating + Notification models
│   ├── schemas/                # Pydantic schemas
│   │   ├── auth.py             # Auth request/response schemas
│   │   ├── customer.py         # Customer schemas
│   │   ├── order.py            # Order schemas
│   │   └── restaurant.py       # Restaurant schemas
│   ├── services/               # Business logic
│   │   ├── auth.py             # JWT, password hashing, auth dependencies
│   │   ├── delivery.py         # Haversine distance, delivery charges, order numbers
│   │   ├── email.py            # SMTP email notifications (order confirmation, status updates, welcome)
│   │   ├── firebase.py         # Firebase Admin SDK token verification for OTP login
│   │   ├── invoice.py          # HTML invoice generation
│   │   └── notifications.py    # Create notification helper
│   ├── routers/                # API route handlers
│   │   ├── auth.py             # /api/auth/* (login/register for all roles)
│   │   ├── customer.py         # /api/customer/* (profile, addresses, restaurants, search, orders)
│   │   ├── restaurant.py       # /api/restaurant/* (dashboard, menu, subscription, analytics)
│   │   ├── orders.py           # /api/orders/* (place, status, assign, rate, invoice)
│   │   ├── partner.py          # /api/partner/* (location, availability, earnings)
│   │   ├── admin.py            # /api/admin/* (users, restaurants, stats, chart data)
│   │   ├── realtime.py         # /api/realtime/* (SSE streaming, partner location broadcast)
│   │   ├── uploads.py          # /api/uploads/* (image uploads, max 5MB)
│   │   └── notifications.py    # /api/notifications/* (list, unread count, mark read)
│   ├── templates/              # Jinja2 HTML templates
│   │   ├── shared/base.html    # Base template with notification modal, CSS/JS includes
│   │   ├── customer/           # Customer pages (home, login, register, restaurant, cart, track, orders, profile)
│   │   ├── restaurant/         # Restaurant dashboard (login, register, dashboard with charts)
│   │   ├── partner/            # Delivery partner app (login, app with Leaflet map)
│   │   └── admin/              # Admin panel (login, panel with charts + management)
│   └── static/                 # Static assets
│       ├── css/style.css       # Full design system
│       ├── js/api.js           # API client, Cart, NotificationManager, audio alerts
│       ├── uploads/            # User-uploaded images
│       ├── manifest.json       # PWA manifest
│       ├── sw.js               # Service worker
│       └── favicon.svg         # App icon
├── artifacts/
│   └── chittoor-eats/          # Artifact config for FastAPI app
└── lib/                        # Shared monorepo libraries (from template)
```

## Key Features

- **Four user roles**: Customer, Restaurant Owner, Delivery Partner, Admin
- **JWT Auth**: Password-based for all roles (bcrypt hashing)
- **Order Management**: Full lifecycle (placed → accepted → preparing → partner_assigned → partner_reached → picked_up → on_the_way → delivered)
- **Real-time Tracking**: SSE-based live order updates + Leaflet.js map with animated partner marker
- **Partner GPS Broadcasting**: Partners broadcast location, customers see live on map (CartoDB Positron clean tiles)
- **Delivery Partner Assignment**: Haversine scoring (distance + active orders + rating), 8km radius; auto-assign or manual assign
- **Partners Visibility**: Restaurant dashboard shows Nearby (within 10km, online) AND All Partners (online/offline) with tabs during "preparing" status; each partner has an "Assign" button for manual assignment
- **Partner Navigation Options**: "Google Maps" and "App Navigation" buttons contextually shown per order status
- **Customer Profile Page**: Full profile with addresses, map-based address picker, edit profile, quick links
- **Delivery Charge Slabs**: 0-2km=₹20, 2-4km=₹35, 4-6km=₹50, 6+km=₹65+₹5/km
- **Image Uploads**: Restaurant logos, menu item photos, partner photos (max 5MB, images only)
- **Notifications**: In-app bell with unread count, auto-created on key order events
- **Analytics Charts**: Chart.js dashboards for restaurants (revenue, peak hours, top items) and admin (GMV, MRR, trends)
- **Subscription Plans**: Basic (₹2999), Growth (₹4499), Premium (₹5999) for restaurants
- **HTML Invoices**: Downloadable invoices with order details, taxes, delivery charges
- **Audio Alerts**: Web Audio API sounds for new orders and notifications
- **Role-based Authorization**: Strict ownership checks
- **SMTP Email Notifications**: Order confirmation, status updates, welcome emails via Gmail SMTP (BackgroundTasks)
- **Firebase Phone OTP Login**: Customer + partner OTP login with server-side Firebase Admin SDK token verification
- **Firebase Push Notifications (FCM)**: Server-side push via service account; FCM service worker for background notifications; auto FCM token registration
- **PWA**: Installable, service worker caching
- **Redis-ready caching/rate limiting**: Restaurant lists, menus, search results, partner GPS cache, and API rate limiting use Redis when `REDIS_URL` is configured, with in-memory development fallback.
- **Pusher-ready real-time events**: Order, restaurant, partner, and tracking channels trigger via Pusher when credentials are configured, while current SSE streams remain as fallback.
- **Razorpay-ready payments**: Payment order creation, signature verification, webhook handling, and payment records are implemented under `/api/payments/*`.
- **Automation jobs**: Admin-triggerable settlement, subscription health, partner health, and analytics snapshot jobs are available under `/api/admin/jobs/{job_name}` for scheduled-task wiring.
- **Animated UI/UX refresh**: Shared ChittoorEats logo mark, richer cards, gradients, visual motion, and food-delivery hero strip added across the HTML/CSS/Vanilla JS app.

## Environment Configuration

- Firebase web config is supplied through `/api/auth/firebase-config` from environment variables including API key, auth domain, project ID, storage bucket, app ID, sender ID, measurement ID, and VAPID key.
- SMTP host, port, and sender email are configured through environment variables. Email delivery also requires `SMTP_PASSWORD`.
- Server-side Firebase Admin operations such as push sending require `FIREBASE_SERVICE_ACCOUNT_JSON` when available.
- Redis caching/rate limiting uses `REDIS_URL` when present; otherwise the app safely uses in-memory development fallback.
- Pusher uses `PUSHER_APP_ID`, `PUSHER_KEY`, `PUSHER_SECRET`, and `PUSHER_CLUSTER`.
- Razorpay uses `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and optional `RAZORPAY_WEBHOOK_SECRET`.

## Running

```bash
cd /home/runner/workspace && uv run python -m uvicorn app.main:app --host 0.0.0.0 --port 24279 --reload
```

The Replit workflow is configured as "Start application" using the same command. Python dependencies are managed through `pyproject.toml`/`uv.lock`; Firebase Admin is required by OTP login and push notification services.

## Admin Credentials

- Email: admin@chittooreats.com (configurable via ADMIN_EMAIL env var)
- Password: admin123 (configurable via ADMIN_PASSWORD env var)

## Important Notes

- **OrderStatus enum values**: placed, accepted, preparing, partner_assigned, partner_reached, picked_up, on_the_way, delivered, cancelled (NO "ready" status)
- **Restaurant allowed status updates**: accepted, preparing, cancelled only
- **Partner allowed status updates**: partner_reached, picked_up, on_the_way, delivered
- **Notification is_read**: Integer column (0/1), NOT boolean — compare with 0/1 not True/False
- **DATABASE_URL**: asyncpg requires stripping sslmode from URL query params (handled in database.py)
- **All currency**: INR (₹); phone numbers: Indian format (+91XXXXXXXXXX)

## API Endpoints

- Health: GET /api/health
- Auth: POST /api/auth/{customer,restaurant,partner,admin}/{login,register}, GET /api/auth/firebase-config, POST /api/auth/{customer,partner}/otp-login
- Customer: GET /api/customer/{restaurants,search,profile,addresses,orders}
- Restaurant: GET/POST/PUT /api/restaurant/{profile,menu,categories,items,orders,subscription,analytics}
- Orders: POST /api/orders/place, GET /api/orders/{id}, PUT /api/orders/{id}/status, GET /api/orders/{id}/nearby-partners, POST /api/orders/{id}/assign-partner, POST /api/orders/{id}/assign-specific-partner, GET /api/orders/{id}/invoice
- Partner: POST/PUT /api/partner/{location,toggle-online,orders}
- Admin: GET /api/admin/{dashboard,users,restaurants,orders,chart-data}
- Notifications: GET /api/notifications, GET /api/notifications/unread-count, POST /api/notifications/mark-read
- Uploads: POST /api/uploads/upload
- Realtime: GET /api/realtime/stream/order/{id} (SSE fallback), GET /api/realtime/pusher/config, POST /api/realtime/pusher/auth, GET /api/realtime/partner-location/{partner_id}
- Payments: GET /api/payments/config, POST /api/payments/create-order, POST /api/payments/verify, POST /api/payments/webhook
- Jobs: POST /api/admin/jobs/{payout-settlement|subscription-health|partner-health|analytics-snapshot}

## Database

PostgreSQL via SQLAlchemy async. Connection uses DATABASE_URL env var with sslmode stripped for asyncpg compatibility.
