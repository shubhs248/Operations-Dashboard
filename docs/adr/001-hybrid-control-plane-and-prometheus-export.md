# ADR 001: Hybrid Platform Control Plane with OpenMetrics Export

- **Status:** Accepted
- **Date:** 2026-07-05 (Updated 2027-01-01)
- **Context:** Multi-tenant OpenShift / Kubernetes platform operations for internal MCP microservices

## Context & Problem Statement

Our platform engineering team operates six internal Model Context Protocol (MCP) microservices (`nexus`, `bitbucket`, `artifactory`, `jenkins`, `ocp`, `eaas`) deployed across isolated tenant namespaces on a shared enterprise OpenShift cluster.

A recurring architectural question is: **Why build a lightweight FastAPI control plane instead of relying solely on cluster-wide Prometheus + Loki/Vector + Alertmanager + Grafana?**

In our operating environment, three real-world constraints prevented a pure cluster-admin observability stack from solving the whole problem:

1. **Tenant-Scoped RBAC Boundaries:** The team owns application namespaces (`{tool}-mcp`) with namespace-scoped `view` permissions, not `cluster-admin`. Installing privileged cluster-wide DaemonSet log forwarders (Promtail / Fluent Bit / Vector) or modifying cluster-monitoring CRDs was restricted by central cluster governance.
2. **Short Ephemeral Pod Log Retention (1–3 Days):** Application-level MCP usage telemetry (which engineer invoked which MCP function, correlated across auth headers and JSON-RPC `trace_id`s) lived only in container `stdout` logs that rolled off whenever pods restarted or hit retention limits.
3. **Cross-Domain Product Signals:** Leadership and on-call engineers needed one correlated view combining **infrastructure health** (K8s pod readiness, CPU/memory saturation, rate-aware restart velocity) with **product adoption & support load** (per-function MCP usage, Jira support ticket trends by tool, ChatOps channel volume, and Grafana user login activity).

## Decision

We built a **hybrid control plane** that bridges tenant-scoped API collection with standard cloud-native observability:

1. **In-Cluster Least-Privilege Collection:** Deployed via Helm using a mounted `ServiceAccount` token and a minimal read-only `ClusterRole` (`pods`, `pods/log`, `pods.metrics.k8s.io`) bound *only* to the watched `{tool}-mcp` namespaces via namespace-scoped `RoleBinding`s.
2. **Monotonic Usage Snapshots (`GREATEST` Upserts):** Scheduled collectors parse MCP function invocations from pod logs and upsert daily `(date, username, function_name)` aggregates into PostgreSQL using `GREATEST(existing, current)` semantics so pod restarts or log rotation never shrink historical counts.
3. **Export Standard OpenMetrics (`/metrics`) Upstream:** Rather than becoming an observability silo, the service exposes a Prometheus `/metrics` endpoint (and optional `ServiceMonitor`) exporting `platform_ops_mcp_pods`, `platform_ops_mcp_pod_memory_mib`, `platform_ops_mcp_tool_calls_24h`, and collector SLIs (`platform_ops_collector_duration_seconds`, `platform_ops_collector_runs_total`). Teams running Prometheus / Alertmanager can scrape the control plane directly, while built-in persistent SMTP alerting (backed by Redis/PostgreSQL cooldowns and `[RESOLVED]` notices) provides zero-dependency alerting where Alertmanager is unavailable.
4. **Graceful Degradation:** PostgreSQL degrades cleanly to locked JSON snapshots, Redis degrades to a thread-safe TTL cache, and `DEMO_MODE=true` seeds synthetic data across every subsystem for local development and CI smoke testing.
5. **Grounded Multi-Provider AI Triage with Deterministic Fallback:** The Overview page synthesizes cross-system `P0–P3` priorities from pre-aggregated telemetry (`app/ai_triage.py`) using strict Pydantic JSON Schema validation across Google Gemini (`gemini-helium`) or OpenAI-compatible/Ollama endpoints, automatically falling back to a deterministic SRE correlation engine when unconfigured or if an upstream LLM fails, while exporting LLMOps SLIs (`platform_ops_llm_requests_total`, `platform_ops_llm_latency_seconds`, `platform_ops_priority_items`) to `/metrics`.

## Consequences

### Positive
- Works inside strict multi-tenant OpenShift `restricted-v2` SCC environments without `cluster-admin` privileges.
- Preserves long-term tool adoption history despite 1–3 day container log retention.
- Integrates natively into existing Prometheus/Grafana stacks via `/metrics` and Kubernetes `/healthz` + `/readyz` probes.
- Runs locally or in CI with zero external dependencies (`DEMO_MODE=true`).

### Trade-offs & Mitigations
- **Polling vs. Streaming Logs:** Pulling pod logs via `sinceSeconds` over the K8s API every 5 minutes scales well for 5–30 internal platform microservices, though it would not scale to thousands of high-throughput pods (at that scale, OpenTelemetry / sidecar log shipping or dedicated MCP metric counters are preferred).
- **Multi-Replica Coordination:** Running `APScheduler` inside the web process requires distributed locks (`SET NX EX` in Redis) and persisted alert cooldowns (`alert_cooldowns` in PostgreSQL) when scaling `replicaCount > 1`. Both guards are implemented in `app/cache.py`, `app/scheduler.py`, and `app/alerting.py`.
