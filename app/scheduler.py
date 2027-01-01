"""APScheduler background tasks for periodic data collection with Prometheus telemetry and distributed locks."""
import concurrent.futures
import logging
import threading

from apscheduler.schedulers.background import BackgroundScheduler

from app import cache
from app.metrics import OCP_TOKEN_VALID, track_collector

logger = logging.getLogger(__name__)

_scheduler = None


def is_running() -> bool:
    return bool(_scheduler and _scheduler.running)


def _run_guarded(job_name: str, lock_ttl: int, fn):
    """Run a collector job only if this worker wins the distributed lock, recording metrics."""
    if not cache.try_lock(f"scheduler:{job_name}", ttl=lock_ttl):
        logger.debug("Skipping %s — another worker holds the collection lock", job_name)
        return

    try:
        with track_collector(job_name):
            fn()
    except Exception as e:
        logger.error("Collector %s failed: %s", job_name, e)
    finally:
        cache.release_lock(f"scheduler:{job_name}")


def _collect_mcp():
    def _work():
        from app import database
        from app.collectors.mcp_collector import collect_all_mcp_metrics
        collect_all_mcp_metrics()
        data = cache.get("mcp:status")
        if data:
            database.save_snapshot("mcp", {"servers": data, "summary": {"count": len(data)}})
        logger.info("MCP metrics collected")

    _run_guarded("mcp", 120, _work)


def _collect_jira():
    def _work():
        from app import database
        from app.collectors.jira_collector import collect_jira_data
        collect_jira_data()
        data = cache.get("jira:all")
        if data and data.get("issues"):
            database.save_snapshot("jira", {"issues": data["issues"]})
        logger.info("Jira data collected")

    _run_guarded("jira", 180, _work)


def _collect_grafana():
    def _work():
        from app import database
        from app.collectors.grafana_collector import collect_grafana_panels
        collect_grafana_panels()
        data = cache.get("grafana:users")
        if data:
            summary = data.get("summary", {}) if isinstance(data, dict) else {}
            users = data.get("users", []) if isinstance(data, dict) else data
            database.save_snapshot("grafana_users", {"users": users, "summary": summary})
        logger.info("Grafana panels collected")

    _run_guarded("grafana", 180, _work)


def _collect_mcp_stats():
    def _work():
        from app import ocp_token_manager
        from app.config import get_settings
        settings = get_settings()
        token = ocp_token_manager.get_token() or settings.ocp_token
        OCP_TOKEN_VALID.labels(cluster="primary").set(1 if token else 0)
        if token:
            from app.collectors.ocp_mcp_collector import collect_ocp_mcp_stats
            collect_ocp_mcp_stats(days=1, cache_key="mcp_stats_1", persist=True)
            logger.info("MCP stats 1d done — starting 2d+3d")
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futs = {
                    pool.submit(collect_ocp_mcp_stats, days=2, cache_key="mcp_stats_2", persist=False): "2d",
                    pool.submit(collect_ocp_mcp_stats, days=3, cache_key="mcp_stats_3", persist=False): "3d",
                }
                for f in concurrent.futures.as_completed(futs, timeout=600):
                    try:
                        f.result()
                    except Exception as e:
                        logger.error("MCP stats %s failed: %s", futs[f], e)
            logger.info("MCP stats collected from OCP pod logs (1d + 2d + 3d)")
        else:
            from app.collectors.mcp_stats_collector import collect_mcp_stats
            collect_mcp_stats(days=30, cache_key="mcp_stats_30")
            logger.info("MCP stats collected from Grafana ES")

    _run_guarded("mcp_stats", 300, _work)


def _collect_chatops():
    def _work():
        from app.collectors.chatops_collector import get_activity, get_channels, get_mcp, get_summary
        get_summary("production")
        get_activity("production")
        get_channels("production")
        get_mcp("production")
        logger.info("ChatOps data collected and persisted")

    _run_guarded("chatops", 180, _work)


def _collect_ocp_status():
    def _work():
        from app.routers.mcp_router import _collect_ocp_server_status
        _collect_ocp_server_status(days=1)
        logger.info("OCP pod status collected")

    _run_guarded("ocp_status", 180, _work)


def _refresh_ocp_token():
    def _work():
        from app import ocp_token_manager
        refreshed = ocp_token_manager.refresh_if_needed()
        if refreshed:
            logger.info("OCP token refreshed by scheduler")
        chatops_refreshed = ocp_token_manager.refresh_chatops_if_needed()
        if chatops_refreshed:
            logger.info("ChatOps token refreshed by scheduler")
        OCP_TOKEN_VALID.labels(cluster="primary").set(1 if ocp_token_manager.get_token() else 0)
        OCP_TOKEN_VALID.labels(cluster="chatops").set(1 if ocp_token_manager.get_chatops_token() else 0)

    _run_guarded("ocp_token", 120, _work)


def _cleanup_mcp_usage():
    def _work():
        from app import database
        database.cleanup_mcp_usage(keep_days=7)

    _run_guarded("mcp_usage_cleanup", 300, _work)


def start_scheduler(poll_interval: int = 300):
    global _scheduler
    if _scheduler and _scheduler.running:
        return

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(_collect_mcp, "interval", seconds=poll_interval, id="mcp", max_instances=1)
    _scheduler.add_job(_collect_jira, "interval", seconds=poll_interval * 2, id="jira", max_instances=1)
    _scheduler.add_job(_collect_grafana, "interval", seconds=poll_interval * 2, id="grafana", max_instances=1)
    _scheduler.add_job(_collect_mcp_stats, "interval", seconds=poll_interval, id="mcp_stats", max_instances=1)
    _scheduler.add_job(_collect_ocp_status, "interval", seconds=poll_interval, id="ocp_status", max_instances=1)
    _scheduler.add_job(_collect_chatops, "interval", seconds=poll_interval * 2, id="chatops", max_instances=1)
    _scheduler.add_job(_refresh_ocp_token, "interval", seconds=3600, id="ocp_token", max_instances=1)
    _scheduler.add_job(_cleanup_mcp_usage, "cron", hour=3, minute=0, id="mcp_usage_cleanup", max_instances=1)
    _scheduler.start()
    logger.info(
        "Scheduler started (MCP health every %ds, MCP stats every %ds, Jira/Grafana every %ds, token check every 1h)",
        poll_interval,
        poll_interval,
        poll_interval * 2,
    )

    threading.Timer(3.0, _initial_collect).start()


def _initial_collect():
    logger.info("Running initial data collection (parallel)...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_collect_mcp_stats): "mcp_stats",
            pool.submit(_collect_mcp): "mcp",
            pool.submit(_collect_jira): "jira",
            pool.submit(_collect_grafana): "grafana",
            pool.submit(_collect_chatops): "chatops",
        }
        for future in concurrent.futures.as_completed(futures, timeout=600):
            name = futures[future]
            try:
                future.result()
                logger.info("Initial %s collection done", name)
            except Exception as e:
                logger.error("Initial %s collection failed: %s", name, e)

    try:
        _collect_ocp_status()
        logger.info("Initial ocp_status collection done")
    except Exception as e:
        logger.error("Initial ocp_status collection failed: %s", e)


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
