# Platform Operations Dashboard

> A single pane of glass for a platform engineering team: real-time Kubernetes/OpenShift pod health, MCP microservice adoption analytics, support-ticket trends, and **LLM-powered cross-system priority triage** — backed by FastAPI, Prometheus `/metrics` exposition, persistent SRE alerting, and a production Helm chart.

<p align="left">
  <a href="https://github.com/shubhs248/Operations-Dashboard/actions/workflows/ci.yml"><img alt="CI/CD" src="https://github.com/shubhs248/Operations-Dashboard/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white">
  <img alt="AI Triage" src="https://img.shields.io/badge/AI%20Triage-Gemini%20%7C%20OpenAI%20%7C%20Ollama-8B5CF6">
  <img alt="Helm" src="https://img.shields.io/badge/Helm-K8s%20%26%20OpenShift-0F1689?logo=helm&logoColor=white">
  <img alt="Prometheus" src="https://img.shields.io/badge/Prometheus-%2Fmetrics-E6522C?logo=prometheus&logoColor=white">
  <img alt="Demo Mode" src="https://img.shields.io/badge/Demo%20Mode-zero%20creds-22c55e">
</p>

**Try it in 30 seconds, no credentials required** — see [Quick Start (Demo Mode)](#quick-start-demo-mode).  
**Architectural rationale & trade-offs** — see [ADR-001: Hybrid Platform Control Plane with OpenMetrics Export](docs/adr/001-hybrid-control-plane-and-prometheus-export.md).

---

## Table of Contents

1. [The Problem](#the-problem)
2. [The Solution](#the-solution)
3. [Impact](#impact)
4. [Skills Demonstrated](#skills-demonstrated)
5. [Architecture](#architecture)
6. [Quick Start (Demo Mode)](#quick-start-demo-mode)
7. [Screenshots](#screenshots)
8. [AI / LLM Cross-System Priority Triage](#ai--llm-cross-system-priority-triage)
9. [Deployment (Helm, Compose & Systemd)](#deployment-helm-compose--systemd)
10. [Observability, Probes & Security](#observability-probes--security)
11. [Incident Write-up & Runbook](#incident-write-up--runbook)
12. [Dashboard Tabs](#dashboard-tabs)
13. [Configuration (Live Mode)](#configuration-live-mode)
14. [API Reference](#api-reference)
15. [Health Scoring & Alerting](#health-scoring--alerting)
16. [Day-2 Operations: Adding a New MCP Tool](#day-2-operations-adding-a-new-mcp-tool)
17. [Testing & CI/CD Pipeline](#testing--cicd-pipeline)
18. [Project Structure](#project-structure)
19. [Troubleshooting](#troubleshooting)

---

## The Problem

A platform team operates a fleet of internal **MCP (Model Context Protocol) microservices** across isolated namespaces on a shared enterprise OpenShift cluster — wrapping Nexus, Bitbucket, Artifactory, Jenkins, OpenShift, and Environment-as-a-Service (EaaS). Operating them day-to-day meant answering questions scattered across five systems under strict tenant-scoped RBAC (no `cluster-admin` DaemonSet privileges):

- *Are all tool pods healthy right now?* → `oc get pods` across six namespaces, manually.
- *Which tools and functions are engineers actually using?* → grepping pod logs before 1–3 day retention wiped them.
- *Which tools drive the highest support load?* → manual Jira JQL queries.
- *Are teams actively using our Grafana instance?* → manual Grafana Admin API checks.

There was **no unified control plane**, no historical adoption trend once pod logs rotated, and **no proactive pod-health alerting**.

## The Solution

A cloud-native operational control plane built *as a product for the platform team* (see [ADR-001](docs/adr/001-hybrid-control-plane-and-prometheus-export.md)):

- **Collects** pod readiness, restart velocity, and live CPU/memory from the Kubernetes + Metrics APIs, correlates function usage from pod logs, and polls Jira, Grafana, and ChatOps APIs on distributed-locked schedules.
- **Synthesizes ranked `P0–P3` operational priorities** at the heart of the Overview page via a multi-provider LLM Triage Engine (**Google Gemini**, **OpenAI / Ollama / LiteLLM**) with automatic fallback to a deterministic cross-signal SRE correlation engine.
- **Persists** daily usage via monotonic `GREATEST(...)` PostgreSQL upserts so trends survive pod restarts and short log retention.
- **Exports OpenMetrics (`/metrics`)** so upstream Prometheus / Alertmanager stacks can scrape fleet health and collector SLIs directly.
- **Alerts** on warning/critical pods using a rate-aware health model (`restarts/day`), per-tool owner routing, persistent Redis/PostgreSQL cooldowns, and `[RESOLVED]` recovery notices.
- **Degrades gracefully**: PostgreSQL falls back to thread-safe JSON snapshots, Redis falls back to an in-memory TTL cache, and `DEMO_MODE=true` runs the entire platform with zero external dependencies.

## Impact

- Consolidated **6 MCP microservices across 6 OpenShift namespaces** into one self-serve control plane.
- Cut **mean time to detect (MTTD)** unhealthy pods from user-reported incidents to **≤ 1 polling cycle (5 min)**.
- Preserved **historical adoption analytics** beyond the cluster's 1–3 day container log retention.
- Eliminated manual weekly executive status reports with live adoption, ticket-trend, and fleet-health views.

---

## Skills Demonstrated

| Area | What this project demonstrates |
|---|---|
| **AIOps & LLMOps Engineering** | Multi-provider LLM triage (`gemini-helium` Interactions API + OpenAI/Ollama/LiteLLM), strict Pydantic JSON Schema grounding, zero-key SRE heuristic fallback, and LLMOps Prometheus SLIs (`platform_ops_llm_requests_total`, `platform_ops_llm_latency_seconds`, `platform_ops_priority_items`) |
| **Kubernetes & OpenShift** | Production Helm chart, least-privilege cross-namespace `ClusterRole` + `RoleBinding`s, `NetworkPolicy`, `PodDisruptionBudget`, OpenShift `restricted-v2` SCC + `Route`, mounted projected `ServiceAccount` mTLS/CA auth |
| **Cloud-Native Observability** | OpenMetrics `/metrics` exposition (`ServiceMonitor`), `/healthz` + `/readyz` probes, structured JSON logging (`LOG_FORMAT=json`), collector latency/error SLIs |
| **SRE & Incident Management** | Rate-aware pod health scoring, persistent multi-worker alert cooldowns, `[RESOLVED]` notifications, blameless post-incident write-up, runbooks, and [ADR-001](docs/adr/001-hybrid-control-plane-and-prometheus-export.md) |
| **CI/CD & DevSecOps** | GitHub Actions pipeline: `ruff` lint, `bandit` SAST, `pytest` suite, `helm lint` + strict `kubeconform` schema validation, multi-stage non-root Docker build, live container smoke test, **Trivy** CVE scan, and GHCR publishing |
| **Resilient Backend Engineering** | FastAPI, `psycopg2` `ThreadedConnectionPool` with auto-reconnect, Redis distributed locks (`SET NX EX`), configurable TLS (`SSL_VERIFY` + `CA_BUNDLE_PATH`), retry backoff, and API rate-limiting |

---

## Architecture

```mermaid
flowchart TB
    subgraph FE["Frontend — SPA (Vanilla JS + Chart.js)"]
        T1["Overview"] --- T2["Fleet Health"] --- T3["Tool Adoption"] --- T4["Support (Jira)"] --- T5["Grafana"] --- T6["ChatOps"]
    end

    subgraph K8S_DEPLOY["FastAPI Control Plane Pod (Non-Root, ReadOnlyRootFS)"]
        R["API Routers (/api/*)"]
        AI["AI Priority Triage Engine<br/>(P0-P3 Cross-Signal Correlation)"]
        PROBES["/healthz · /readyz · /metrics"]
        SCH["APScheduler (Distributed Lock)"]
        COL["Collectors (Configurable TLS + Retries)"]
        R --> AI
        SCH --> COL
    end

    subgraph STORE["State & Cache (Graceful Fallback)"]
        C[("Redis / In-Memory TTL")]
        DB[("PostgreSQL Pool / JSON Fallback")]
        COL --> C
        COL --> DB
        R --> C
        AI --> C
    end

    subgraph EXT["Upstream Systems & LLM Providers"]
        OCP["K8s / OpenShift API + Metrics API"]
        JIRA["Jira REST API"]
        GRAF["Grafana API"]
        LLM["Gemini / OpenAI / Ollama<br/>(+ Zero-Key SRE Fallback)"]
    end

    FE -->|HTTP| R
    PROM["Prometheus / ServiceMonitor"] -->|Scrape| PROBES
    AI -->|Structured JSON Schema| LLM
    COL --> OCP
    COL --> JIRA
    COL --> GRAF
    COL --> ALERT["Persistent SMTP Alerting + Resolved Notices"]
```

---

## Quick Start (Demo Mode)

Demo mode seeds realistic synthetic fleet data (including one `warning` and one `critical` pod) into the cache and Prometheus registry — **no OpenShift, Jira, Grafana, DB, or credentials required.**

### Option 1 — Pre-built Container Image (Zero Clone)

```bash
docker run --rm -p 9200:9200 -e DEMO_MODE=true ghcr.io/shubhs248/operations-dashboard:latest
# UI: http://localhost:9200  |  Swagger: http://localhost:9200/docs  |  Metrics: http://localhost:9200/metrics
```

### Option 2 — Docker Compose (Zero-Dependency or Full Postgres + Redis Stack)

```bash
cp .env.example .env                 # DEMO_MODE=true by default
docker compose up -d --build
# UI:         http://localhost:9200
# Readiness:  http://localhost:9200/readyz
# Prometheus: http://localhost:9200/metrics

# Optional: launch with PostgreSQL 16 + Redis 7 backing storage
docker compose --profile storage up -d --build
```

### Option 3 — Local Python (3.11+)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
python -m app.main                   # Windows shortcut: start.bat
# open http://localhost:9100         (9100 locally; 9200 inside containers/Helm)
```

---

## Screenshots

All captures below are from the app running in **demo mode** with synthetic data.

### Overview — platform status at a glance
![Overview](docs/screenshots/overview.png)

### Fleet Health — rate-aware pod status & resource saturation
![Fleet Health](docs/screenshots/fleet-health.png)

### Tool Adoption — function & user analytics parsed from pod logs
![Tool Adoption](docs/screenshots/tool-adoption.png)

### Support — ticket volume & component breakdown
![Support — EaaS](docs/screenshots/support-eaas.png)

---

## AI / LLM Cross-System Priority Triage

At the center of the **Overview** tab sits the **Cross-System Priority Queue** (`app/ai_triage.py`), designed to eliminate manual morning triage across disconnected tools:

1. **Cross-Domain Signal Correlation:** Aggregates unhealthy Kubernetes/OpenShift pods (`critical`/`warning` status, memory saturation, restart velocity), live 24h MCP tool-call volume (**blast radius**), open Critical/Major Jira tickets for the same tool, ChatOps `5xx` error rates, and dormant Grafana accounts into a compact, token-bounded context.
2. **Strict Schema Grounding (Anti-Hallucination):** Prompts the configured LLM to cite *only* exact pod names, metric readings, and Jira ticket keys present in the telemetry snapshot, enforcing a Pydantic v2 JSON Schema (`PriorityBriefing` / `PriorityItem`) on the response.
3. **Multi-Provider + Zero-Key SRE Fallback (`LLM_PROVIDER=auto`):**
   - **Google Gemini (`GEMINI_API_KEY`):** Uses the Gemini Interactions API (`gemini-helium` default) with native `response_format` JSON Schema enforcement.
   - **OpenAI / Ollama / LiteLLM / vLLM (`LLM_API_KEY` or `LLM_BASE_URL`):** Supports any `/v1/chat/completions` endpoint (including air-gapped local Ollama at `http://localhost:11434/v1` with zero external API keys).
   - **Deterministic SRE Correlation Engine (Zero-Key / Fallback):** When no LLM key is set — or if an upstream LLM times out or returns `5xx` — the dashboard degrades in `<5ms` to a rule-based cross-signal correlation engine and records `status="fallback"` in Prometheus (`platform_ops_llm_requests_total`).

---

## Deployment (Helm, Compose & Systemd)

### 1. Kubernetes & OpenShift via Helm (Recommended)

The chart under [`deploy/helm/operations-dashboard`](deploy/helm/operations-dashboard) deploys the dashboard **inside the cluster** using its mounted `ServiceAccount` token and CA bundle (`/var/run/secrets/kubernetes.io/serviceaccount/ca.crt`), eliminating static bearer tokens and external refresh scripts.

```bash
# Standard Kubernetes install
helm upgrade --install ops-dashboard ./deploy/helm/operations-dashboard \
  --namespace platform-ops --create-namespace \
  --set ingress.enabled=true \
  --set serviceMonitor.enabled=true

# OpenShift install (restricted-v2 SCC compatible + TLS Edge Route)
helm upgrade --install ops-dashboard ./deploy/helm/operations-dashboard \
  --namespace platform-ops --create-namespace \
  --set openshift.enabled=true \
  --set openshift.route.enabled=true \
  --set serviceMonitor.enabled=true
```

**Chart security & reliability highlights:**
- **Least-Privilege Cross-Namespace RBAC:** Creates one read-only `ClusterRole` (`pods`, `pods/log`, `pods.metrics.k8s.io`) bound *only* to `rbac.watchedNamespaces` via namespace-scoped `RoleBinding`s.
- **Hardened Pod Security:** `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, `seccompProfile: RuntimeDefault`, and `UID 10001 / GID 0` image permissions for OpenShift arbitrary-UID compatibility.
- **Zero-Trust Egress/Ingress `NetworkPolicy`**, `PodDisruptionBudget`, `ServiceMonitor`, and `existingSecret` support for ExternalSecrets / SealedSecrets.

### 2. Alternative VM / Bare-Metal Host Scripts

For teams running the dashboard off-cluster on a Linux VM:
- **Docker Compose over SSH:** `DEPLOY_HOST=ops-vm.example.com ./deploy.sh` (syncs files, builds image, verifies `/readyz` on port `9200`).
- **Standalone Docker helper:** `./run-docker.sh` (supports optional `HTTP_PROXY` build-args and external Postgres database bootstrapping).
- **Hardened `systemd` service (no Docker):** `sudo bash deploy-systemd.sh` (provisions a dedicated non-root `platformops` user with `ProtectSystem=strict`, `PrivateTmp=true`, and `NoNewPrivileges=true`).

---

## Observability, Probes & Security

| Endpoint / Feature | Purpose |
|---|---|
| `GET /healthz` | Kubernetes `livenessProbe` (`200 {"status": "ok"}`, `Cache-Control: no-store`) |
| `GET /readyz` | Kubernetes `readinessProbe` verifying DB pool, Redis/cache, and scheduler status (`200` / `503`) |
| `GET /metrics` | Prometheus / OpenMetrics endpoint exporting HTTP request histograms, `platform_ops_mcp_pods`, `platform_ops_mcp_pod_memory_mib`, `platform_ops_mcp_tool_calls_24h`, `platform_ops_collector_duration_seconds`, and `platform_ops_alerts_sent_total` |
| `LOG_FORMAT=json` | Single-line structured JSON stdout logging for Loki, Fluent Bit, or Vector |
| `SSL_VERIFY` / `CA_BUNDLE_PATH` | Outbound TLS verification enabled by default with custom internal CA bundle support |
| `ADMIN_API_KEY` | Optional `X-API-Key` / `Bearer` guard + `429` cooldown rate-limiting on `POST /api/refresh`, `/discover`, and `/diagnostics` |

---

## Incident Write-up & Runbook

### Incident: MCP tabs went blank across the dashboard

- **Impact:** For ~40 minutes (during an earlier VM-hosted iteration), the *Fleet Health* and *Tool Adoption* tabs showed empty state while Jira and Grafana tabs stayed healthy.
- **Detection:** API logs recorded `HTTP 401` against the OpenShift API; `/api/mcp-stats/diagnostics` reported `token_status: EXPIRED_OR_INVALID`.
- **Root Cause:** A static 24-hour OpenShift bearer token had expired. Because collectors and caches are isolated per domain, the failure did not cascade to other tabs.
- **Permanent Resolution:**
  1. **In-cluster (Helm):** `ocp_token_manager.py` automatically reads the kubelet-rotated projected `ServiceAccount` token (`/var/run/secrets/kubernetes.io/serviceaccount/token`).
  2. **Off-cluster (VM):** `ocp_token_manager.py` acquires and auto-refreshes tokens via OpenShift OAuth (`OCP_SA_USER` / `OCP_SA_PASSWORD`) and force-refreshes on `HTTP 401`, exporting `platform_ops_ocp_token_configured` to `/metrics`.

**Runbook — "MCP tabs show no data"**
1. Check `GET /readyz` and `GET /api/mcp-stats/diagnostics` (`X-API-Key` if configured) → inspect `token_status`.
2. **In-cluster:** verify `RoleBinding` exists in target `{tool}-mcp` namespaces:
   ```bash
   kubectl auth can-i list pods -n nexus-mcp \
     --as=system:serviceaccount:platform-ops:ops-dashboard-operations-dashboard
   ```
3. **Off-cluster:** verify `OCP_SA_USER` / `OCP_SA_PASSWORD` (or run `./refresh-ocp-token.sh` for static tokens), then trigger `POST /api/refresh`.

---

## Dashboard Tabs

1. **Overview** — Executive KPI strip (active MCPs, active users, registered users, support tickets, pod health) + cross-system highlights.
2. **Fleet Health** — Real-time K8s pod readiness, rate-aware health classification, live CPU/memory bars from `metrics.k8s.io`, and fleet distribution charts.
3. **Tool Adoption** — Per-tool and per-function call volume + active engineer leaderboard parsed from pod logs (protocol noise like `ping`/`tools/list` filtered out).
4. **Support (Tools & EaaS)** — Jira issue trends, component classification, and searchable ticket tables.
5. **Grafana** — Non-admin user login recency (`active_7d`, `active_30d`, `inactive`) for license/adoption tracking.
6. **ChatOps** — Assistant message volume, channel split, MCP adoption rate, and pod health via K8s service proxy.

---

## Configuration (Live Mode)

Copy `.env.example` to `.env`, set `DEMO_MODE=false`, and configure your upstream endpoints:

| Variable | Description | Default |
|---|---|---|
| `DEMO_MODE` | Serve synthetic demo data with zero external connections | `true` (`.env.example`) |
| `LOG_FORMAT` / `LOG_LEVEL` | `json` (production containers) or `text` (local dev) | `text` / `INFO` |
| `SSL_VERIFY` / `CA_BUNDLE_PATH` | Verify upstream TLS certificates; optional custom CA PEM path | `true` / *(blank)* |
| `ADMIN_API_KEY` | Protects `POST /api/refresh`, `/discover`, and `/diagnostics` (`X-API-Key`) | *(blank)* |
| `REFRESH_COOLDOWN_SECONDS` | Minimum interval between manual `POST /api/refresh` triggers | `30` |
| `DATABASE_URL` | PostgreSQL DSN (`ThreadedConnectionPool`); blank = JSON fallback | *(blank)* |
| `REDIS_URL` | Redis URL (cache + distributed scheduler locks); blank = in-memory TTL | *(blank)* |
| `OCP_API_URL` | Kubernetes / OpenShift API endpoint (`https://kubernetes.default.svc` in-cluster) | see `.env.example` |
| `OCP_SA_USER` / `OCP_SA_PASSWORD` | Off-cluster OAuth auto-refresh credentials (unneeded when running in-cluster) | *(blank)* |
| `OCP_MCP_TOOLS` | Watched tool names (`{tool}-mcp` namespaces) | `nexus,bitbucket,artifactory,jenkins,ocp,eaas` |
| `JIRA_BASE_URL` / `JIRA_API_TOKEN` / `JIRA_PROJECTS` | Jira REST credentials and project keys | `DEVOPS,EAAS,CLOUD` |
| `GRAFANA_BASE_URL` / `GRAFANA_API_KEY` | Grafana user-adoption API credentials | *(blank)* |
| `ALERT_*` | SMTP host, sender, `ALERT_OWNERS` routing map, and cooldown hours | `6h` cooldown |
| `LLM_PROVIDER` | `auto`, `gemini`, `openai`, or `heuristic` (zero-key SRE correlation) | `auto` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Google Gemini Interactions API key and model | `gemini-helium` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI-compatible or local Ollama (`http://localhost:11434/v1`) endpoint | `gpt-4o-mini` |

---

## API Reference

Interactive OpenAPI docs are served at `/docs` (Swagger UI) and `/redoc`.

| Category | Endpoints |
|---|---|
| **Observability** | `GET /healthz` · `GET /readyz` · `GET /metrics` · `GET /api/meta` |
| **AI Priority Triage & Copilot** | `GET /api/ai/priorities` · `POST /api/ai/priorities/refresh` · `POST /api/ai/chat` · `GET /api/ai/status` |
| **MCP Pod Health** | `GET /api/mcp/status` · `GET /api/mcp/metrics` · `GET /api/mcp/tools` |
| **MCP Usage Analytics** | `GET /api/mcp-stats/summary` · `/daily` · `/applications` · `/functions` · `/users` · `/discover` · `/diagnostics` |
| **Jira / Grafana / ChatOps** | `GET /api/jira/{trends,by-tool,open,issues,projects}` · `GET /api/grafana/{users,panels}` · `GET /api/chatops/{summary,activity,channels,mcp,health,diagnostics}` |
| **Control** | `POST /api/refresh` (rate-limited, `X-API-Key` protected when `ADMIN_API_KEY` is set) |

---

## Health Scoring & Alerting

Health is evaluated from **restart velocity (`restarts / day`)** rather than raw cumulative restarts so a 30-day-old pod with 3 historical restarts is not treated like an active crash-loop:

| Signal | Warning | Critical |
|---|---|---|
| Restart velocity (per day) | `> 4 / day` | `> 10 / day` |
| Memory utilization (`usage / limit`) | `> 80%` | `> 95%` |
| Pod phase & readiness | Container not `Ready` | Phase not `Running` |

Alert cooldown state is persisted across **Redis + PostgreSQL** (with JSON fallback) so container restarts or multi-worker deployments never trigger duplicate alert storms, and `[RESOLVED]` emails are dispatched automatically once all pods for an affected tool return to `healthy`.

---

## Day-2 Operations: Adding a New MCP Tool

1. **Emit structured MCP call logs** in the microservice: `Recording MCP stats for <user> - App: <tool> Function: <fn>` (falls back automatically to JSON-RPC `tools/call` / `CallToolRequest` parsing).
2. **Update Helm values** (`values.yaml`): append `<tool>` to `config.ocpMcpTools` and `<tool>-mcp` to `rbac.watchedNamespaces` (or `OCP_MCP_TOOLS` in `.env` for Compose).
3. **Roll out:** `helm upgrade --install ops-dashboard ./deploy/helm/operations-dashboard -n platform-ops` — Helm provisions the new namespace `RoleBinding` and triggers a rolling pod restart via the ConfigMap SHA-256 annotation.

---

## Testing & CI/CD Pipeline

Run the full lint, SAST, and unit/integration test suite locally:

```bash
pip install -r requirements-dev.txt
ruff check app tests
bandit -r app -ll -s B104,B608
pytest -v
```

Every push and pull request runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml):
1. **Code Quality & Security:** `ruff` linting, `bandit` SAST scan, and `pytest` unit + `TestClient` API integration tests (with `DeprecationWarning` treated as error).
2. **Kubernetes Manifest Validation:** `helm lint` + strict `kubeconform` schema checks across default, Ingress/PDB/PVC, and OpenShift Route/ServiceMonitor profiles.
3. **Container Hardening & Publish:** Multi-stage non-root Docker build (`UID 10001:0`), live container smoke test against `/healthz`, `/readyz`, and `/metrics`, **Trivy** `CRITICAL/HIGH` vulnerability scan, and automated image publishing to `ghcr.io`.

---

## Project Structure

```text
Operations-Dashboard/
├── .github/workflows/ci.yml          # CI/CD: Ruff, Bandit, Pytest, Helm/Kubeconform, Trivy, GHCR
├── app/
│   ├── main.py                       # FastAPI lifespan, /healthz, /readyz, /metrics, /api/refresh
│   ├── ai_triage.py                  # Multi-provider LLM & SRE heuristic cross-system priority engine
│   ├── config.py                     # Pydantic v2 Settings
│   ├── metrics.py                    # Prometheus registry, HTTP middleware metrics, fleet gauges
│   ├── logging_config.py             # Structured JSON & text stdout logging
│   ├── http_client.py                # Configurable TLS verification, CA bundle & HTTP retry adapter
│   ├── security.py                   # Constant-time X-API-Key auth & distributed refresh rate-limiter
│   ├── database.py                   # PostgreSQL ThreadedConnectionPool + auto-reconnect + JSON fallback
│   ├── cache.py                      # Redis cache & distributed locks + thread-safe in-memory fallback
│   ├── alerting.py                   # Persistent per-owner SMTP alerting & [RESOLVED] notices
│   ├── ocp_token_manager.py          # In-cluster projected SA token + OAuth auto-refresh manager
│   ├── scheduler.py                  # Distributed-locked APScheduler jobs with Prometheus SLIs
│   ├── demo_data.py                  # Deterministic synthetic data seeding for DEMO_MODE
│   ├── collectors/                   # K8s/OCP pod logs, Jira, Grafana, ChatOps collectors
│   └── routers/                      # Non-blocking threadpool API routers
├── deploy/helm/operations-dashboard/ # Production Helm chart (K8s + OpenShift restricted-v2 SCC)
├── docs/
│   ├── adr/001-hybrid-control-plane-and-prometheus-export.md
│   └── screenshots/                  # Demo-mode UI captures
├── static/                           # SPA frontend assets (Chart.js, CSS, favicon)
├── templates/dashboard.html          # Jinja2 dashboard shell
├── tests/                            # Pytest unit & integration test suite (6 modules)
├── .dockerignore                     # Excludes tests, docs, git & local artifacts from build context
├── .env.example                      # Configuration template (DEMO_MODE=true by default)
├── Dockerfile                        # Multi-stage, non-root (10001:0), curl-free Python 3.12 image
├── docker-compose.yml                # Default zero-dep demo + optional `--profile storage` (PG 16 + Redis 7)
├── deploy.sh                         # Optional remote VM Docker Compose deployment script
├── deploy-systemd.sh                 # Optional hardened non-root systemd unit installer
├── refresh-ocp-token.sh              # Legacy VM-only static OCP token refresh helper
├── run-docker.sh                     # Standalone Docker build/run helper
├── start.bat                         # Windows local virtualenv quick-start helper
├── pyproject.toml                    # Pytest, Ruff & Bandit configuration
├── requirements.txt                  # Pinned production dependencies
└── requirements-dev.txt              # Pinned test, lint & SAST dependencies
```

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| MCP tabs blank | Missing RBAC `RoleBinding` or expired off-cluster token | Follow the [Runbook](#incident-write-up--runbook) (`GET /api/mcp-stats/diagnostics`) |
| `SSLError: CERTIFICATE_VERIFY_FAILED` | Internal enterprise root CA on OCP / Jira / Grafana | Mount internal CA PEM and set `CA_BUNDLE_PATH=/path/to/ca.pem` (keep `SSL_VERIFY=true`) |
| Pods show empty CPU/memory metrics | ServiceAccount lacks `metrics.k8s.io` permission | Enable `rbac.create=true` in Helm (grants `pods` in `metrics.k8s.io`) or grant `system:aggregate-to-view` |
| `HTTP 401` or `429` on `POST /api/refresh` | `ADMIN_API_KEY` set or refresh cooldown active | Pass `X-API-Key: <key>` header and wait `REFRESH_COOLDOWN_SECONDS` (`30s` default) |
| Port difference (`9100` vs `9200`) | Local Python uses `9100`; Docker/Helm expose `9200` | Access `:9100` for `python -m app.main` or `:9200` for Docker Compose / Helm port-forward |

---

*Licensed under [MIT](LICENSE).*
