import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import asyncio
import logging

logger = logging.getLogger(__name__)

async def send_email(to_email: str, subject: str, html_body: str):
    from app.config import settings
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.warning("SMTP not configured, skipping email to %s", to_email)
        return False

    def _send():
        try:
            msg = MIMEMultipart("alternative")
            msg["From"] = f"ChittoorEats <{settings.SMTP_USER}>"
            msg["To"] = to_email
            msg["Subject"] = subject
            msg.attach(MIMEText(html_body, "html"))

            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT) as server:
                server.starttls()
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)
            return True
        except Exception as e:
            logger.error("Email send failed: %s", str(e))
            return False

    return await asyncio.to_thread(_send)


async def send_order_confirmation(to_email: str, order_number: str, items: list, grand_total: float):
    items_html = "".join(
        f'<tr><td style="padding:8px;border-bottom:1px solid #f0f0f0;">{i["name"]}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #f0f0f0;text-align:center;">{i["quantity"]}</td>'
        f'<td style="padding:8px;border-bottom:1px solid #f0f0f0;text-align:right;">₹{i["price"]}</td></tr>'
        for i in items
    )
    html = f"""
    <div style="font-family:'Inter',sans-serif;max-width:500px;margin:0 auto;background:#fff;">
        <div style="background:linear-gradient(135deg,#FC8019,#E23744);padding:24px;text-align:center;border-radius:12px 12px 0 0;">
            <h1 style="color:white;margin:0;font-size:22px;">ChittoorEats</h1>
            <p style="color:rgba(255,255,255,0.9);margin:8px 0 0;font-size:14px;">Order Confirmed!</p>
        </div>
        <div style="padding:24px;">
            <div style="background:#f8f9fa;border-radius:10px;padding:16px;margin-bottom:16px;">
                <div style="font-size:13px;color:#666;">Order Number</div>
                <div style="font-size:20px;font-weight:800;color:#1a1a2e;">{order_number}</div>
            </div>
            <table style="width:100%;border-collapse:collapse;margin-bottom:16px;">
                <tr style="background:#f8f9fa;"><th style="padding:8px;text-align:left;font-size:13px;">Item</th><th style="padding:8px;text-align:center;font-size:13px;">Qty</th><th style="padding:8px;text-align:right;font-size:13px;">Price</th></tr>
                {items_html}
            </table>
            <div style="display:flex;justify-content:space-between;padding:12px;background:#FFF3E0;border-radius:8px;font-weight:700;">
                <span>Total</span><span style="color:#FC8019;">₹{grand_total:.0f}</span>
            </div>
            <p style="font-size:13px;color:#666;margin-top:16px;text-align:center;">Thank you for ordering with ChittoorEats!</p>
        </div>
    </div>
    """
    return await send_email(to_email, f"Order Confirmed - {order_number}", html)


async def send_order_status_email(to_email: str, order_number: str, status: str):
    status_messages = {
        "accepted": ("Order Accepted", "Your order has been accepted by the restaurant!", "#27ae60"),
        "preparing": ("Food Being Prepared", "The restaurant is preparing your food!", "#FC8019"),
        "partner_assigned": ("Delivery Partner Assigned", "A delivery partner has been assigned to your order!", "#2D7BF6"),
        "picked_up": ("Order Picked Up", "Your food has been picked up and is on the way!", "#FC8019"),
        "on_the_way": ("On the Way!", "Your delivery partner is heading to you!", "#E23744"),
        "delivered": ("Delivered!", "Your order has been delivered. Enjoy your meal!", "#27ae60"),
        "cancelled": ("Order Cancelled", "Your order has been cancelled.", "#e74c3c"),
    }
    title, message, color = status_messages.get(status, (status.title(), f"Your order status is: {status}", "#666"))
    html = f"""
    <div style="font-family:'Inter',sans-serif;max-width:500px;margin:0 auto;">
        <div style="background:linear-gradient(135deg,#FC8019,#E23744);padding:20px;text-align:center;border-radius:12px 12px 0 0;">
            <h1 style="color:white;margin:0;font-size:20px;">ChittoorEats</h1>
        </div>
        <div style="padding:24px;text-align:center;">
            <div style="width:60px;height:60px;border-radius:50%;background:{color};display:inline-flex;align-items:center;justify-content:center;margin-bottom:12px;">
                <span style="font-size:28px;color:white;">{'✓' if status == 'delivered' else '📦'}</span>
            </div>
            <h2 style="color:#1a1a2e;margin:0 0 8px;">{title}</h2>
            <p style="color:#666;font-size:14px;">{message}</p>
            <div style="background:#f8f9fa;border-radius:8px;padding:12px;margin-top:16px;">
                <span style="font-size:12px;color:#999;">Order</span><br>
                <span style="font-weight:700;font-size:16px;">{order_number}</span>
            </div>
        </div>
    </div>
    """
    return await send_email(to_email, f"{title} - {order_number}", html)


async def send_welcome_email(to_email: str, name: str):
    html = f"""
    <div style="font-family:'Inter',sans-serif;max-width:500px;margin:0 auto;">
        <div style="background:linear-gradient(135deg,#FC8019,#E23744);padding:32px;text-align:center;border-radius:12px 12px 0 0;">
            <h1 style="color:white;margin:0;font-size:24px;">Welcome to ChittoorEats!</h1>
        </div>
        <div style="padding:24px;text-align:center;">
            <h2 style="color:#1a1a2e;margin:0 0 8px;">Hey {name}! 👋</h2>
            <p style="color:#666;font-size:14px;line-height:1.6;">
                You're all set to order delicious food from the best restaurants in Chittoor.
                Explore restaurants, add items to your cart, and get food delivered to your doorstep!
            </p>
            <div style="margin-top:20px;">
                <a href="/" style="display:inline-block;background:#FC8019;color:white;padding:12px 32px;border-radius:8px;text-decoration:none;font-weight:700;">Start Ordering</a>
            </div>
        </div>
    </div>
    """
    return await send_email(to_email, f"Welcome to ChittoorEats, {name}!", html)
