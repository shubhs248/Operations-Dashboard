"""Cache layer: Redis if available, falls back to thread-safe in-memory TTL cache."""
import json
import logging
import threading
import time

logger = logging.getLogger(__name__)

_redis = None
_redis_configured = False
_fallback_store: dict[str, tuple[float, object]] = {}
_fallback_lock = threading.Lock()

REDIS_DB = 2


def init_cache(redis_url: str = ""):
    """Try to connect to Redis. Falls back cleanly to in-memory cache."""
    global _redis, _redis_configured
    _redis_configured = bool(redis_url)
    if not redis_url:
        logger.info("No REDIS_URL configured, using in-memory cache")
        return

    try:
        import redis as redis_lib
        _redis = redis_lib.Redis.from_url(
            redis_url,
            db=REDIS_DB,
            decode_responses=True,
            socket_timeout=3,
            socket_connect_timeout=3,
            health_check_interval=30,
        )
        _redis.ping()
        logger.info("Connected to Redis (db=%d)", REDIS_DB)
    except Exception as e:
        logger.warning("Redis unavailable (%s), falling back to in-memory cache", e)
        _redis = None


def close_cache():
    """Close Redis connection pool cleanly on shutdown."""
    global _redis
    if _redis is not None:
        try:
            _redis.close()
        except Exception:
            pass
        _redis = None


def is_healthy() -> dict:
    """Return cache backend health status for /readyz probes."""
    if _redis is not None:
        try:
            _redis.ping()
            return {"backend": "redis", "ok": True}
        except Exception as e:
            return {"backend": "redis_degraded_to_memory", "ok": True, "warning": str(e)}
    return {"backend": "memory", "ok": True, "configured_redis": _redis_configured}


def try_lock(name: str, ttl: int = 60) -> bool:
    """Acquire a non-blocking distributed TTL lock (multi-worker / multi-replica safe)."""
    lock_key = f"platformops:lock:{name}"
    if _redis is not None:
        try:
            return bool(_redis.set(lock_key, "1", nx=True, ex=max(1, ttl)))
        except Exception as e:
            logger.warning("Redis lock failed for %s (%s), using in-memory lock", name, e)

    now = time.time()
    with _fallback_lock:
        entry = _fallback_store.get(f"__lock__:{name}")
        if entry and entry[0] > now:
            return False
        _fallback_store[f"__lock__:{name}"] = (now + max(1, ttl), True)
        return True


def release_lock(name: str):
    """Release a lock acquired via try_lock."""
    if _redis is not None:
        try:
            _redis.delete(f"platformops:lock:{name}")
            return
        except Exception:
            pass

    with _fallback_lock:
        _fallback_store.pop(f"__lock__:{name}", None)


def get(key: str):
    if _redis is not None:
        try:
            raw = _redis.get(f"platformops:{key}")
            if raw is not None:
                return json.loads(raw)
        except Exception as e:
            logger.warning("Redis GET failed for %s: %s", key, e)

    with _fallback_lock:
        entry = _fallback_store.get(key)
        if entry and entry[0] > time.time():
            return entry[1]
        _fallback_store.pop(key, None)
    return None


def set(key: str, value, ttl: int = 300):
    stored = False
    if _redis is not None:
        try:
            payload = json.dumps(value, default=str)
            _redis.setex(f"platformops:{key}", ttl, payload)
            stored = True
        except Exception as e:
            logger.warning("Redis SET failed for %s (%s) — using in-memory fallback", key, e)

    if not stored:
        with _fallback_lock:
            _fallback_store[key] = (time.time() + ttl, value)


def delete(key: str):
    if _redis is not None:
        try:
            _redis.delete(f"platformops:{key}")
        except Exception:
            pass

    with _fallback_lock:
        _fallback_store.pop(key, None)


def clear():
    if _redis is not None:
        try:
            for k in _redis.scan_iter("platformops:*"):
                if not str(k).startswith("platformops:alert:"):
                    _redis.delete(k)
        except Exception:
            pass

    with _fallback_lock:
        preserved = {
            k: v for k, v in _fallback_store.items() if k.startswith("alert:")
        }
        _fallback_store.clear()
        _fallback_store.update(preserved)
