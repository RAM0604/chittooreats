import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
import httpx
from app.config import settings

def pusher_configured() -> bool:
    return bool(settings.PUSHER_APP_ID and settings.PUSHER_KEY and settings.PUSHER_SECRET and settings.PUSHER_CLUSTER)

def public_config():
    return {
        "enabled": pusher_configured(),
        "key": settings.PUSHER_KEY,
        "cluster": settings.PUSHER_CLUSTER,
        "use_private_channels": settings.PUSHER_USE_PRIVATE_CHANNELS
    }

async def trigger(channel: str, event: str, data: dict):
    if not pusher_configured():
        return False
    body = json.dumps({"name": event, "channel": channel, "data": json.dumps(data, default=str)}, separators=(",", ":"))
    body_md5 = hashlib.md5(body.encode()).hexdigest()
    params = {
        "auth_key": settings.PUSHER_KEY,
        "auth_timestamp": str(int(time.time())),
        "auth_version": "1.0",
        "body_md5": body_md5
    }
    path = f"/apps/{settings.PUSHER_APP_ID}/events"
    query = urlencode(sorted(params.items()))
    string_to_sign = f"POST\n{path}\n{query}"
    signature = hmac.new(settings.PUSHER_SECRET.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()
    url = f"https://api-{settings.PUSHER_CLUSTER}.pusher.com{path}?{query}&auth_signature={signature}"
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(url, content=body, headers={"Content-Type": "application/json"})
        response.raise_for_status()
    return True

async def trigger_safe(channel: str, event: str, data: dict):
    try:
        return await trigger(channel, event, data)
    except Exception:
        return False

def authorize_channel(socket_id: str, channel_name: str, channel_data: dict | None = None):
    payload = f"{socket_id}:{channel_name}"
    if channel_data is not None:
        encoded = json.dumps(channel_data, separators=(",", ":"))
        payload = f"{payload}:{encoded}"
    signature = hmac.new(settings.PUSHER_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    result = {"auth": f"{settings.PUSHER_KEY}:{signature}"}
    if channel_data is not None:
        result["channel_data"] = encoded
    return result