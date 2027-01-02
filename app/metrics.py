"""Prometheus metrics registry and instrumentation helpers."""
import time
from contextlib import contextmanager

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

REGISTRY = CollectorRegistry(auto_describe=True)

APP_UP = Gauge(
    "platform_ops_up",
    "Whether the Platform Operations Dashboard service is running.",
    registry=REGISTRY,
)
DEMO_MODE_GAUGE = Gauge(
    "platform_ops_demo_mode",
    "1 when running with synthetic demo data, 0 when connected to live systems.",
    registry=REGISTRY,
)

HTTP_REQUESTS_TOTAL = Counter(
    "platform_ops_http_requests_total",
    "Total HTTP requests served by method, route template, and status code.",
    ["method", "route", "status_code"],
    registry=REGISTRY,
)
HTTP_REQUEST_DURATION = Histogram(
    "platform_ops_http_request_duration_seconds",
    "HTTP request latency in seconds.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=REGISTRY,
)

MCP_PODS_BY_HEALTH = Gauge(
    "platform_ops_mcp_pods",
    "Number of MCP pods per tool and health state.",
    ["tool", "health"],
    registry=REGISTRY,
)
MCP_POD_RESTARTS = Gauge(
    "platform_ops_mcp_pod_restarts_total",
    "Container restart count per MCP pod.",
    ["tool", "namespace", "pod"],
    registry=REGISTRY,
)
MCP_POD_CPU_MILLICORES = Gauge(
    "platform_ops_mcp_pod_cpu_millicores",
    "Live CPU usage in millicores per MCP pod.",
    ["tool", "namespace", "pod"],
    registry=REGISTRY,
)
MCP_POD_MEMORY_MIB = Gauge(
    "platform_ops_mcp_pod_memory_mib",
    "Live memory usage in MiB per MCP pod.",
    ["tool", "namespace", "pod"],
    registry=REGISTRY,
)
MCP_TOOL_CALLS_24H = Gauge(
    "platform_ops_mcp_tool_calls_24h",
    "Total MCP tool calls recorded over the trailing 24h window.",
    ["tool"],
    registry=REGISTRY,
)

COLLECTOR_RUNS_TOTAL = Counter(
    "platform_ops_collector_runs_total",
    "Total background collector executions by collector name and outcome.",
    ["collector", "status"],
    registry=REGISTRY,
)
COLLECTOR_DURATION = Histogram(
    "platform_ops_collector_duration_seconds",
    "Duration of background collector runs in seconds.",
    ["collector"],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0, 60.0, 120.0, 300.0),
    registry=REGISTRY,
)
COLLECTOR_LAST_SUCCESS = Gauge(
    "platform_ops_collector_last_success_timestamp_seconds",
    "Unix timestamp of the last successful run for each collector.",
    ["collector"],
    registry=REGISTRY,
)

ALERTS_SENT_TOTAL = Counter(
    "platform_ops_alerts_sent_total",
    "Total alert emails dispatched by tool, severity, and notification kind.",
    ["tool", "severity", "kind"],
    registry=REGISTRY,
)

OCP_TOKEN_VALID = Gauge(
    "platform_ops_ocp_token_configured",
    "1 if a valid/non-empty bearer token is present for the target OCP cluster.",
    ["cluster"],
    registry=REGISTRY,
)

LLM_REQUESTS_TOTAL = Counter(
    "platform_ops_llm_requests_total",
    "Total AI priority triage syntheses by provider, model, and outcome.",
    ["provider", "model", "status"],
    registry=REGISTRY,
)
LLM_LATENCY_SECONDS = Histogram(
    "platform_ops_llm_latency_seconds",
    "Latency of AI priority triage generation in seconds.",
    ["provider", "model"],
    buckets=(0.01, 0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 25.0),
    registry=REGISTRY,
)
PRIORITY_ITEMS_GAUGE = Gauge(
    "platform_ops_priority_items",
    "Current count of prioritized operational items by severity (P0-P3).",
    ["priority"],
    registry=REGISTRY,
)

APP_UP.set(1)


@contextmanager
def track_collector(name: str):
    """Context manager to record duration and success/error status of a collector."""
    start = time.perf_counter()
    try:
        yield
        COLLECTOR_RUNS_TOTAL.labels(collector=name, status="success").inc()
        COLLECTOR_LAST_SUCCESS.labels(collector=name).set(time.time())
    except Exception:
        COLLECTOR_RUNS_TOTAL.labels(collector=name, status="error").inc()
        raise
    finally:
        COLLECTOR_DURATION.labels(collector=name).observe(time.perf_counter() - start)


def update_fleet_metrics(servers: list[dict]):
    """Refresh pod health, resource, and call-volume gauges from a pod snapshot."""
    MCP_PODS_BY_HEALTH.clear()
    MCP_POD_RESTARTS.clear()
    MCP_POD_CPU_MILLICORES.clear()
    MCP_POD_MEMORY_MIB.clear()
    MCP_TOOL_CALLS_24H.clear()

    counts: dict[tuple[str, str], int] = {}
    tools_seen: set[str] = set()

    for s in servers:
        tool = s.get("tool", "unknown")
        ns = s.get("namespace", "unknown")
        pod = s.get("name", "unknown")
        health = s.get("health", "healthy")
        tools_seen.add(tool)

        for state in ("healthy", "warning", "critical"):
            counts.setdefault((tool, state), 0)
        counts[(tool, health)] = counts.get((tool, health), 0) + 1

        MCP_POD_RESTARTS.labels(tool=tool, namespace=ns, pod=pod).set(s.get("restarts") or 0)
        if s.get("cpu_millicores") is not None:
            MCP_POD_CPU_MILLICORES.labels(tool=tool, namespace=ns, pod=pod).set(s["cpu_millicores"])
        if s.get("memory_mib") is not None:
            MCP_POD_MEMORY_MIB.labels(tool=tool, namespace=ns, pod=pod).set(s["memory_mib"])
        MCP_TOOL_CALLS_24H.labels(tool=tool).set(s.get("request_count") or 0)

    for (tool, state), val in counts.items():
        MCP_PODS_BY_HEALTH.labels(tool=tool, health=state).set(val)


def update_priority_metrics(priorities: list[dict]):
    """Export current P0-P3 action queue counts to Prometheus."""
    counts = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}
    for item in priorities:
        sev = str(item.get("priority", "")).upper()
        if sev in counts:
            counts[sev] += 1
    for sev, val in counts.items():
        PRIORITY_ITEMS_GAUGE.labels(priority=sev).set(val)


def render_prometheus_metrics() -> tuple[bytes, str]:
    """Return serialized OpenMetrics/Prometheus text and its Content-Type."""
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
