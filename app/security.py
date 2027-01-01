"""API key verification and rate-limiting guards for administrative/expensive endpoints."""
import hmac
import threading
import time
from fastapi import Header, HTTPException, status

from app import cache
from app.config import get_settings

_local_rate_lock = threading.Lock()
_last_refresh_ts: float = 0.0


def verify_admin_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> bool:
    """Validate X-API-Key (or Bearer token) when ADMIN_API_KEY is configured.

    Returns True if authenticated with a configured key, False if no key is configured.
    Raises 401 if ADMIN_API_KEY is configured and caller key is missing/invalid.
    """
    expected = get_settings().admin_api_key
    if not expected:
        return False

    provided = x_api_key or ""
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid X-API-Key header required for this endpoint.",
        )
    return True


def enforce_refresh_rate_limit():
    """Prevent rapid-fire POST /api/refresh calls from overloading upstream APIs."""
    global _last_refresh_ts
    cooldown = max(0, get_settings().refresh_cooldown_seconds)
    if cooldown == 0:
        return

    if not cache.try_lock("ratelimit:api_refresh", ttl=cooldown):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Refresh is rate-limited to once every {cooldown} seconds.",
        )

    with _local_rate_lock:
        _last_refresh_ts = time.time()
