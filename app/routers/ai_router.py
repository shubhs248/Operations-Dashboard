"""API router for LLM / AIOps cross-system priority triage."""
from fastapi import APIRouter, Depends, HTTPException, status

from app import cache
from app.ai_triage import (
    AI_CACHE_KEY,
    OpsChatRequest,
    answer_ops_question,
    generate_priority_briefing,
    resolve_provider,
)
from app.config import get_settings
from app.security import verify_admin_key

router = APIRouter()


@router.get("/priorities")
def get_ai_priorities():
    """Return prioritized operational action queue synthesized across monitoring & ticketing."""
    return generate_priority_briefing(force=False)


@router.post("/priorities/refresh")
def refresh_ai_priorities(_admin: bool = Depends(verify_admin_key)):
    """Force re-analysis of cross-system priority items (rate-limited)."""
    if not cache.try_lock("ratelimit:ai_priorities_refresh", ttl=10):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Priority re-analysis is rate-limited to once every 10 seconds.",
        )
    cache.delete(AI_CACHE_KEY)
    return generate_priority_briefing(force=True)


@router.post("/chat")
def post_ai_chat(payload: OpsChatRequest):
    """Answer free-form operational questions grounded in live pods, tickets, and usage telemetry."""
    return answer_ops_question(payload)


@router.get("/status")
def get_ai_status():
    """Report active LLM provider, model, and cache settings."""
    settings = get_settings()
    provider, model = resolve_provider()
    return {
        "provider": provider,
        "model": model,
        "llm_configured": provider in ("gemini", "openai_compatible"),
        "cache_ttl_seconds": settings.llm_cache_ttl_seconds,
    }
