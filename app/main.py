import concurrent.futures
from contextlib import asynccontextmanager
import logging
import os
import time

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from app.cache import clear as clear_cache, close_cache, init_cache, is_healthy as cache_health
from app.config import get_settings
from app.database import close_db, init_db, is_healthy as db_health
from app.logging_config import configure_logging
from app.metrics import (
    DEMO_MODE_GAUGE,
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS_TOTAL,
    OCP_TOKEN_VALID,
    render_prometheus_metrics,
)
from app.scheduler import is_running as scheduler_running, start_scheduler, stop_scheduler
from app.security import enforce_refresh_rate_limit, verify_admin_key

_boot_settings = get_settings()
configure_logging(_boot_settings.log_format, _boot_settings.log_level)
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
_ready = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _ready
    settings = get_settings()
    os.makedirs("data", exist_ok=True)
    init_cache(settings.redis_url)
    clear_cache()
    logger.info("Cleared stale data cache on startup (preserved alert cooldowns)")
    init_db(
        settings.database_url,
        min_conn=settings.db_pool_min,
        max_conn=settings.db_pool_max,
    )

    if settings.demo_mode:
        from app.demo_data import seed_demo_cache
        seed_demo_cache()
        _ready = True
        logger.info("DEMO MODE enabled — seeded mock data, live collectors disabled")
        logger.info("Platform Operations Dashboard started on %s:%d", settings.app_host, settings.app_port)
        yield
        _ready = False
        close_db()
        close_cache()
        logger.info("Dashboard shutting down")
        return

    DEMO_MODE_GAUGE.set(0)
    from app import ocp_token_manager
    ocp_token_manager.init(
        api_url=settings.ocp_api_url,
        static_token=settings.ocp_token,
        sa_user=settings.ocp_sa_user,
        sa_password=settings.ocp_sa_password,
        refresh_hours=settings.ocp_token_refresh_hours,
    )
    ocp_token_manager.init_chatops(
        api_url=settings.ocp_chatops_api_url,
        static_token=settings.ocp_chatops_token,
        sa_user=settings.ocp_chatops_sa_user or settings.ocp_sa_user,
        sa_password=settings.ocp_chatops_sa_password or settings.ocp_sa_password,
        refresh_hours=settings.ocp_token_refresh_hours,
    )
    OCP_TOKEN_VALID.labels(cluster="primary").set(1 if ocp_token_manager.get_token() else 0)
    OCP_TOKEN_VALID.labels(cluster="chatops").set(1 if ocp_token_manager.get_chatops_token() else 0)

    start_scheduler(poll_interval=settings.mcp_poll_interval_seconds)
    _ready = True
    logger.info("Platform Operations Dashboard started on %s:%d", settings.app_host, settings.app_port)
    yield
    _ready = False
    stop_scheduler()
    close_db()
    close_cache()
    logger.info("Dashboard shutting down")


app = FastAPI(
    title="Platform Operations Dashboard",
    version="1.3.0",
    lifespan=lifespan,
)
app.add_middleware(GZipMiddleware, minimum_size=500)

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

from app.routers import ai_router, chatops_router, dashboard_router, grafana_router, jira_router, mcp_router, mcp_stats_router  # noqa: E402

app.include_router(dashboard_router.router)
app.include_router(ai_router.router, prefix="/api/ai", tags=["AI Triage"])
app.include_router(mcp_router.router, prefix="/api/mcp", tags=["MCP"])
app.include_router(mcp_stats_router.router, prefix="/api/mcp-stats", tags=["MCP Stats"])
app.include_router(jira_router.router, prefix="/api/jira", tags=["Jira"])
app.include_router(grafana_router.router, prefix="/api/grafana", tags=["Grafana"])
app.include_router(chatops_router.router, prefix="/api/chatops", tags=["ChatOps"])

_NO_STORE_PATHS = {"/healthz", "/readyz", "/metrics", "/api/refresh", "/api/ai/priorities/refresh", "/api/ai/chat"}


@app.middleware("http")
async def telemetry_and_cache_headers(request: Request, call_next):
    start = time.perf_counter()
    response: Response = await call_next(request)
    elapsed = time.perf_counter() - start

    path = request.url.path
    if not path.startswith("/static/"):
        route_obj = request.scope.get("route")
        route_label = getattr(route_obj, "path", "unmatched")
        HTTP_REQUESTS_TOTAL.labels(
            method=request.method,
            route=route_label,
            status_code=str(response.status_code),
        ).inc()
        HTTP_REQUEST_DURATION.labels(
            method=request.method,
            route=route_label,
        ).observe(elapsed)

    if path in _NO_STORE_PATHS or path.endswith("/diagnostics") or path.endswith("/discover"):
        response.headers["Cache-Control"] = "no-store"
    elif path.startswith("/api/") and request.method == "GET":
        response.headers["Cache-Control"] = "public, max-age=60"
    elif path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400, immutable"
    return response


@app.get("/healthz", tags=["Observability"])
async def healthz():
    """Kubernetes liveness probe: confirms the HTTP server and event loop are responsive."""
    return {"status": "ok"}


@app.get("/readyz", tags=["Observability"])
def readyz():
    """Kubernetes readiness probe: verifies storage, cache, and background workers."""
    settings = get_settings()
    db_state = db_health()
    cache_state = cache_health()
    sched_ok = True if settings.demo_mode else scheduler_running()
    overall_ok = bool(_ready and db_state.get("ok") and cache_state.get("ok") and sched_ok)

    payload = {
        "status": "ready" if overall_ok else "not_ready",
        "demo_mode": settings.demo_mode,
        "database": db_state,
        "cache": cache_state,
        "scheduler_running": sched_ok,
    }
    return JSONResponse(status_code=200 if overall_ok else 503, content=payload)


@app.get("/metrics", tags=["Observability"], include_in_schema=True)
def prometheus_metrics():
    """Prometheus / OpenMetrics scrape endpoint."""
    body, content_type = render_prometheus_metrics()
    return Response(content=body, media_type=content_type)


@app.get("/api/meta")
def meta():
    return {"demo_mode": get_settings().demo_mode, "version": "1.3.0"}


@app.post("/api/refresh")
def force_refresh(_admin: bool = Depends(verify_admin_key)):
    enforce_refresh_rate_limit()
    cache_delete_ai = True
    settings = get_settings()
    if settings.demo_mode:
        from app.demo_data import seed_demo_cache
        seed_demo_cache()
        from app.ai_triage import generate_priority_briefing
        generate_priority_briefing(force=True)
        return {"success": True, "errors": [], "demo": True}

    from app import ocp_token_manager
    from app.collectors.chatops_collector import get_summary as chatops_refresh_summary
    from app.collectors.grafana_collector import collect_grafana_panels
    from app.collectors.jira_collector import collect_jira_data
    from app.collectors.mcp_collector import collect_all_mcp_metrics

    def _refresh_mcp_stats():
        token = ocp_token_manager.get_token() or settings.ocp_token
        if token:
            from app.collectors.ocp_mcp_collector import collect_ocp_mcp_stats
            collect_ocp_mcp_stats(days=1, cache_key="mcp_stats_1")
            collect_ocp_mcp_stats(days=2, cache_key="mcp_stats_2")
            collect_ocp_mcp_stats(days=3, cache_key="mcp_stats_3")

    def _refresh_ocp_status():
        from app.routers.mcp_router import _collect_ocp_server_status
        _collect_ocp_server_status(days=1)

    collectors = {
        "mcp": collect_all_mcp_metrics,
        "jira": collect_jira_data,
        "grafana": collect_grafana_panels,
        "chatops": lambda: chatops_refresh_summary("production"),
        "mcp_stats": _refresh_mcp_stats,
        "ocp_status": _refresh_ocp_status,
    }

    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(fn): name for name, fn in collectors.items()}
        for future in concurrent.futures.as_completed(futures, timeout=600):
            name = futures[future]
            try:
                future.result()
            except Exception as e:
                errors.append(f"{name}: {e}")

    if cache_delete_ai:
        try:
            from app.ai_triage import generate_priority_briefing
            generate_priority_briefing(force=True)
        except Exception as e:
            logger.warning("AI priority refresh after collection failed: %s", e)

    return {"success": len(errors) == 0, "errors": errors}


def main():
    import uvicorn
    settings = get_settings()
    workers = int(os.environ.get("WEB_WORKERS", 1))
    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        workers=1 if settings.debug else workers,
        reload=settings.debug,
        log_level="info",
        timeout_keep_alive=30,
    )


if __name__ == "__main__":
    main()
