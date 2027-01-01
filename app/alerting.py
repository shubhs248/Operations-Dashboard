"""Pod health alerting via email (SMTP) with persistent, multi-worker-safe cooldowns.

Sends one email per incident (tool + health state), tracks active incidents in
Redis/PostgreSQL (with JSON fallback) so container restarts or multi-worker
deployments never re-spam recipients, and sends a RESOLVED notification when
pods recover.
"""
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging
import smtplib

from app import cache, database
from app.config import get_settings
from app.metrics import ALERTS_SENT_TOTAL

logger = logging.getLogger(__name__)


def _recipients_for_tool(tool: str) -> list[str]:
    settings = get_settings()
    owner_map = settings.alert_owner_map
    recipients = owner_map.get(tool.lower(), [])
    if not recipients and settings.alert_default_to:
        recipients = [e.strip() for e in settings.alert_default_to.split(";") if e.strip()]
    return recipients


def _alert_key(tool: str, health: str) -> str:
    return f"{tool.lower()}:{health.lower()}"


def _is_on_cooldown(key: str) -> bool:
    settings = get_settings()
    cooldown_td = timedelta(hours=settings.alert_cooldown_hours)

    cached_ts = cache.get(f"alert:cooldown:{key}")
    if cached_ts:
        try:
            dt = datetime.fromisoformat(cached_ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - dt < cooldown_td:
                return True
        except ValueError:
            pass

    persisted_dt = database.get_alert_sent_at(key)
    if persisted_dt and datetime.now(timezone.utc) - persisted_dt < cooldown_td:
        remaining = int((cooldown_td - (datetime.now(timezone.utc) - persisted_dt)).total_seconds())
        if remaining > 0:
            cache.set(f"alert:cooldown:{key}", persisted_dt.isoformat(), ttl=remaining)
        return True
    return False


def _record_alert_sent(key: str):
    settings = get_settings()
    now = datetime.now(timezone.utc)
    ttl = max(60, settings.alert_cooldown_hours * 3600)
    cache.set(f"alert:cooldown:{key}", now.isoformat(), ttl=ttl)
    database.set_alert_sent_at(key, now)


def _build_email(tool: str, health: str, pods: list[dict]) -> MIMEMultipart:
    settings = get_settings()
    severity = "CRITICAL" if health == "critical" else "WARNING"
    subject = f"[Platform Dashboard] {severity}: {tool.upper()} MCP pod health alert"

    pod_rows = ""
    for p in pods:
        pod_rows += (
            f"  - {p.get('name', 'unknown')}: {p.get('health', health).upper()}, "
            f"restarts={p.get('restarts', 0)}, ready={p.get('ready', False)}, "
            f"age={p.get('age', 'N/A')}\n"
        )

    body = f"""Platform Operations Dashboard — Pod Health Alert

Tool:     {tool.upper()}
Status:   {severity}
Time:     {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}

Affected pods:
{pod_rows}
Dashboard: http://{settings.deploy_host}:{settings.app_port}

---
This alert fires once per incident. Next alert for this tool/state
will be suppressed for {settings.alert_cooldown_hours} hours.
"""

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = settings.alert_from
    msg.attach(MIMEText(body, "plain"))
    return msg


def _build_resolved_email(tool: str, previous_health: str, pods: list[dict]) -> MIMEMultipart:
    settings = get_settings()
    prev_label = "CRITICAL" if previous_health == "critical" else "WARNING"
    subject = f"[Platform Dashboard] RESOLVED ({prev_label}): {tool.upper()} MCP pods healthy"

    pod_rows = ""
    for p in pods:
        pod_rows += (
            f"  - {p.get('name', 'unknown')}: {p.get('health', 'healthy').upper()}, "
            f"ready={p.get('ready', True)}, age={p.get('age', 'N/A')}\n"
        )

    body = f"""Platform Operations Dashboard — Incident Resolved

Tool:             {tool.upper()}
Previous Status:  {prev_label}
Current Status:   HEALTHY
Time:             {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}

Current pods:
{pod_rows}
Dashboard: http://{settings.deploy_host}:{settings.app_port}
"""

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = settings.alert_from
    msg.attach(MIMEText(body, "plain"))
    return msg


def _cc_list() -> list[str]:
    settings = get_settings()
    if not settings.alert_cc:
        return []
    return [e.strip() for e in settings.alert_cc.split(";") if e.strip()]


def _send_email(msg: MIMEMultipart, to_list: list[str]) -> bool:
    settings = get_settings()
    cc = _cc_list()
    msg["To"] = ", ".join(to_list)
    if cc:
        msg["Cc"] = ", ".join(cc)
    all_recipients = to_list + [e for e in cc if e not in to_list]
    try:
        with smtplib.SMTP(settings.alert_smtp_host, settings.alert_smtp_port, timeout=15) as smtp:
            smtp.sendmail(settings.alert_from, all_recipients, msg.as_string())
        logger.info("Alert email sent to=%s cc=%s: %s", to_list, cc, msg["Subject"])
        return True
    except Exception as e:
        logger.error("Failed to send alert email to %s: %s", all_recipients, e)
        return False


def check_and_alert(servers: list[dict]):
    """Evaluate pod health and send alerts for warning/critical tools."""
    settings = get_settings()
    if not settings.alert_enabled:
        return

    if not settings.alert_default_to and not settings.alert_owners:
        return

    if not cache.try_lock("alerting:evaluate", ttl=15):
        return

    try:
        tool_pods: dict[str, list[dict]] = {}
        for s in servers:
            tool = s.get("tool", "unknown")
            tool_pods.setdefault(tool, []).append(s)

        for tool, pods in tool_pods.items():
            critical = [p for p in pods if p.get("health") == "critical"]
            warning = [p for p in pods if p.get("health") == "warning"]

            for health, affected in [("critical", critical), ("warning", warning)]:
                if not affected:
                    continue

                key = _alert_key(tool, health)
                if _is_on_cooldown(key):
                    continue

                recipients = _recipients_for_tool(tool)
                if not recipients:
                    logger.debug("No alert recipients configured for tool=%s", tool)
                    continue

                msg = _build_email(tool, health, affected)
                if _send_email(msg, recipients):
                    _record_alert_sent(key)
                    ALERTS_SENT_TOTAL.labels(tool=tool.lower(), severity=health, kind="firing").inc()
    finally:
        cache.release_lock("alerting:evaluate")


def clear_alert(tool: str, health: str) -> bool:
    """Remove cooldown for a tool+health when resolved; returns True if it was active."""
    key = _alert_key(tool, health)
    had_cache = cache.get(f"alert:cooldown:{key}") is not None
    cache.delete(f"alert:cooldown:{key}")
    had_db = database.clear_alert_sent_at(key)
    return had_cache or had_db


def check_resolved(servers: list[dict]):
    """Clear cooldowns and send RESOLVED notice when tools return to healthy."""
    settings = get_settings()
    tool_pods: dict[str, list[dict]] = {}
    tool_health: dict[str, set[str]] = {}
    for s in servers:
        tool = s.get("tool", "unknown")
        tool_pods.setdefault(tool, []).append(s)
        tool_health.setdefault(tool, set()).add(s.get("health", "healthy"))

    for tool, states in tool_health.items():
        for state in ("critical", "warning"):
            if state not in states:
                was_active = clear_alert(tool, state)
                if was_active and settings.alert_enabled and states == {"healthy"}:
                    recipients = _recipients_for_tool(tool)
                    if recipients:
                        msg = _build_resolved_email(tool, state, tool_pods.get(tool, []))
                        if _send_email(msg, recipients):
                            ALERTS_SENT_TOTAL.labels(tool=tool.lower(), severity=state, kind="resolved").inc()
