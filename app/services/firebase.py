import json
import os
import firebase_admin
from firebase_admin import auth as firebase_auth, credentials, messaging
from app.config import settings

_firebase_initialized = False

def _init_firebase():
    global _firebase_initialized
    if _firebase_initialized:
        return True
    try:
        if settings.FIREBASE_SERVICE_ACCOUNT_JSON:
            cred_dict = json.loads(settings.FIREBASE_SERVICE_ACCOUNT_JSON)
            cred = credentials.Certificate(cred_dict)
            firebase_admin.initialize_app(cred)
            _firebase_initialized = True
            return True
        elif settings.FIREBASE_PROJECT_ID:
            firebase_admin.initialize_app(options={"projectId": settings.FIREBASE_PROJECT_ID})
            _firebase_initialized = True
            return True
    except ValueError:
        _firebase_initialized = True
        return True
    except Exception as e:
        print(f"Firebase init failed: {e}")
    return False

def verify_firebase_token(id_token: str) -> dict | None:
    if not _init_firebase():
        return None
    try:
        decoded = firebase_auth.verify_id_token(id_token)
        return decoded
    except Exception as e:
        print(f"Firebase token verification failed: {e}")
        return None

def get_phone_from_firebase_token(id_token: str) -> str | None:
    decoded = verify_firebase_token(id_token)
    if decoded:
        return decoded.get("phone_number")
    return None

def get_fcm_tokens(user) -> list:
    if not user or not user.fcm_token:
        return []
    try:
        tokens = json.loads(user.fcm_token)
        if isinstance(tokens, list):
            return [t for t in tokens if t]
        return [user.fcm_token] if user.fcm_token else []
    except (json.JSONDecodeError, TypeError):
        return [user.fcm_token] if user.fcm_token else []

def send_push_to_user(user, title: str, body: str, data: dict = None) -> bool:
    tokens = get_fcm_tokens(user)
    if not tokens:
        return False
    success = False
    for token in tokens:
        if send_push_notification(token, title, body, data):
            success = True
    return success

def _get_base_url():
    domain = os.environ.get("REPLIT_DEV_DOMAIN", "")
    if domain:
        return f"https://{domain}"
    return ""

def send_push_notification(fcm_token: str, title: str, body: str, data: dict = None) -> bool:
    if not _init_firebase():
        print(f"[FCM] Firebase not initialized, skipping push")
        return False
    try:
        safe_data = {k: str(v) for k, v in (data or {}).items()}
        base_url = _get_base_url()
        webpush_cfg = None
        if base_url:
            webpush_cfg = messaging.WebpushConfig(
                notification=messaging.WebpushNotification(
                    title=title,
                    body=body,
                    icon=f"{base_url}/static/images/icon-192x192.png",
                    badge=f"{base_url}/static/images/icon-96x96.png",
                ),
                fcm_options=messaging.WebpushFCMOptions(link=base_url),
            )
        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data=safe_data,
            token=fcm_token,
            webpush=webpush_cfg,
        )
        result = messaging.send(message)
        print(f"[FCM] Push sent successfully: {result}")
        return True
    except Exception as e:
        print(f"[FCM] Push notification failed: {e}")
        return False

def send_push_to_multiple(fcm_tokens: list, title: str, body: str, data: dict = None) -> int:
    if not _init_firebase() or not fcm_tokens:
        return 0
    try:
        safe_data = {k: str(v) for k, v in (data or {}).items()}
        base_url = _get_base_url()
        webpush_cfg = None
        if base_url:
            webpush_cfg = messaging.WebpushConfig(
                notification=messaging.WebpushNotification(
                    title=title,
                    body=body,
                    icon=f"{base_url}/static/images/icon-192x192.png",
                    badge=f"{base_url}/static/images/icon-96x96.png",
                ),
                fcm_options=messaging.WebpushFCMOptions(link=base_url),
            )
        message = messaging.MulticastMessage(
            notification=messaging.Notification(title=title, body=body),
            data=safe_data,
            tokens=fcm_tokens,
            webpush=webpush_cfg,
        )
        response = messaging.send_each_for_multicast(message)
        print(f"[FCM] Multicast push: {response.success_count} success, {response.failure_count} failed")
        return response.success_count
    except Exception as e:
        print(f"[FCM] Multicast push failed: {e}")
        return 0
