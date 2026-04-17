import io
from datetime import datetime

def generate_invoice_html(order_data: dict) -> str:
    items_html = ""
    for item in order_data.get("items", []):
        items_html += f"""
        <tr>
            <td style="padding:8px;border-bottom:1px solid #eee;">{item['name']}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:center;">{item['quantity']}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:right;">₹{item['price']:.2f}</td>
            <td style="padding:8px;border-bottom:1px solid #eee;text-align:right;">₹{item['subtotal']:.2f}</td>
        </tr>"""

    addr = order_data.get("delivery_address", {})
    addr_str = f"{addr.get('address_line', '')}, {addr.get('city', '')} - {addr.get('pincode', '')}"

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Invoice {order_data.get('order_number', '')}</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #333; }}
.header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 3px solid #E23744; padding-bottom: 16px; margin-bottom: 24px; }}
.logo {{ font-size: 24px; font-weight: 800; color: #E23744; }}
.logo span {{ color: #FC8019; }}
.invoice-details {{ text-align: right; font-size: 13px; color: #666; }}
.section {{ margin-bottom: 24px; }}
.section h3 {{ font-size: 14px; color: #E23744; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 8px; }}
table {{ width: 100%; border-collapse: collapse; }}
th {{ background: #f8f8f8; padding: 10px 8px; text-align: left; font-size: 12px; text-transform: uppercase; color: #666; }}
.totals {{ margin-top: 16px; }}
.totals div {{ display: flex; justify-content: space-between; padding: 6px 0; font-size: 14px; }}
.totals .grand {{ font-size: 18px; font-weight: 800; padding-top: 12px; border-top: 2px solid #333; }}
.footer {{ margin-top: 32px; padding-top: 16px; border-top: 1px solid #eee; text-align: center; font-size: 12px; color: #999; }}
@media print {{ body {{ padding: 0; }} }}
</style></head>
<body>
<div class="header">
    <div class="logo">Chittoor<span>Eats</span></div>
    <div class="invoice-details">
        <div style="font-size:16px;font-weight:700;color:#333;">INVOICE</div>
        <div>#{order_data.get('order_number', '')}</div>
        <div>{datetime.fromisoformat(order_data['created_at']).strftime('%d %b %Y, %I:%M %p') if order_data.get('created_at') else ''}</div>
    </div>
</div>
<div class="section">
    <h3>Restaurant</h3>
    <div style="font-weight:600;">{order_data.get('restaurant', {}).get('name', '')}</div>
    <div style="font-size:13px;color:#666;">{order_data.get('restaurant', {}).get('address', '')}</div>
</div>
<div class="section">
    <h3>Delivery To</h3>
    <div style="font-size:13px;">{addr_str}</div>
</div>
<div class="section">
    <h3>Order Items</h3>
    <table>
        <thead><tr><th>Item</th><th style="text-align:center;">Qty</th><th style="text-align:right;">Price</th><th style="text-align:right;">Total</th></tr></thead>
        <tbody>{items_html}</tbody>
    </table>
    <div class="totals">
        <div><span>Food Total</span><span>₹{order_data.get('food_total', 0):.2f}</span></div>
        <div><span>Delivery Charge</span><span>₹{order_data.get('delivery_charge', 0):.2f}</span></div>
        <div class="grand"><span>Grand Total</span><span>₹{order_data.get('grand_total', 0):.2f}</span></div>
    </div>
</div>
<div class="section">
    <div style="font-size:13px;"><strong>Payment:</strong> {(order_data.get('payment_method') or 'COD').upper()}</div>
    <div style="font-size:13px;"><strong>Status:</strong> {(order_data.get('payment_status') or 'pending').upper()}</div>
</div>
<div class="footer">
    <div>ChittoorEats — Hyperlocal Food Delivery Platform</div>
    <div>Chittoor, Andhra Pradesh, India</div>
    <div style="margin-top:8px;">This is a computer-generated invoice</div>
</div>
</body></html>"""
