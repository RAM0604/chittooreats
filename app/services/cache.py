import json
import time
from typing import Any
from app.config import settings

try:
    import redis.asyncio as redis
except ImportError:
    redis = None

_redis_client = None
_memory_store: dict[str, tuple[float, Any]] = {}

async def get_redis():
    global _redis_client
    if not settings.REDIS_URL or redis is None:
        return None
    if _redis_client is None:
        _redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client

async def cache_get(key: str):
    client = await get_redis()
    if client:
        value = await client.get(key)
        return json.loads(value) if value else None
    item = _memory_store.get(key)
    if not item:
        return None
    expires_at, value = item
    if expires_at and expires_at < time.time():
        _memory_store.pop(key, None)
        return None
    return value

async def cache_set(key: str, value: Any, ttl_seconds: int = 300):
    client = await get_redis()
    if client:
        await client.setex(key, ttl_seconds, json.dumps(value, default=str))
        return
    _memory_store[key] = (time.time() + ttl_seconds if ttl_seconds else 0, value)

async def cache_delete(pattern: str):
    client = await get_redis()
    if client:
        keys = await client.keys(pattern)
        if keys:
            await client.delete(*keys)
        return
    for key in list(_memory_store):
        if pattern.endswith("*") and key.startswith(pattern[:-1]):
            _memory_store.pop(key, None)
        elif key == pattern:
            _memory_store.pop(key, None)

async def rate_limit_hit(key: str, limit: int, window_seconds: int):
    client = await get_redis()
    if client:
        count = await client.incr(key)
        if count == 1:
            await client.expire(key, window_seconds)
        ttl = await client.ttl(key)
        return count > limit, count, max(ttl, 0)
    now = time.time()
    item = _memory_store.get(key)
    if not item or item[0] < now:
        _memory_store[key] = (now + window_seconds, 1)
        return False, 1, window_seconds
    expires_at, count = item
    count += 1
    _memory_store[key] = (expires_at, count)
    return count > limit, count, int(expires_at - now)