"""Multi-provider LLM Operations Triage Engine with deterministic SRE correlation fallback.

Aggregates live signals across Kubernetes/OpenShift pod telemetry, MCP log-derived
traffic, Jira support tickets, ChatOps service health, and Grafana adoption, then
produces a ranked P0-P3 operational priority queue.

Supported providers (`LLM_PROVIDER`):
  - `gemini`: Google Gemini Interactions API (`gemini-helium` default, structured JSON schema)
  - `openai`: Any OpenAI-compatible `/v1/chat/completions` endpoint (OpenAI, Ollama, LiteLLM, vLLM)
  - `heuristic`: Zero-key deterministic cross-signal SRE correlation engine
  - `auto` (default): Uses `gemini` if `GEMINI_API_KEY` is set, `openai` if `LLM_API_KEY` or
    `LLM_BASE_URL` is set, otherwise `heuristic`. Any upstream LLM error degrades cleanly to `heuristic`.
"""
from datetime import datetime, timezone
import json
import logging
import time
from typing import Literal

from pydantic import BaseModel, Field

from app import cache
from app.config import get_settings
from app.http_client import create_http_session
from app.metrics import LLM_LATENCY_SECONDS, LLM_REQUESTS_TOTAL, update_priority_metrics

logger = logging.getLogger(__name__)

AI_CACHE_KEY = "ai:priorities:v1"
_DEPRECATED_GEMINI_PREFIXES = ("gemini-1.5", "gemini-2.0", "gemini-2.5", "gemini-4-argon")


class PriorityItem(BaseModel):
    rank: int = Field(ge=1, le=10, description="1-indexed priority order.")
    priority: Literal["P0", "P1", "P2", "P3"] = Field(description="Operational severity tier.")
    title: str = Field(description="Concise actionable incident or priority headline.")
    tool: str = Field(description="Affected MCP service or platform subsystem.")
    category: Literal["infrastructure", "ticketing", "reliability", "adoption", "governance"]
    sources: list[str] = Field(description="Correlated monitoring and ticketing sources.")
    impact_summary: str = Field(description="User blast radius and operational risk.")
    recommended_action: str = Field(description="Concrete SRE remediation or next step.")
    evidence: list[str] = Field(description="Exact metric readings or ticket keys grounding this item.")
    target_tab: Literal["mcp", "mcpusage", "jira", "jira-eaas", "grafana", "chatops"]


class _LLMPriorityOutput(BaseModel):
    """Schema enforced on LLM structured JSON output."""

    overall_posture: Literal["critical", "degraded", "healthy"]
    executive_summary: str = Field(
        description="1-2 sentence shift-handoff summary of the highest-risk cross-system issues."
    )
    priorities: list[PriorityItem] = Field(max_length=8)


class PriorityBriefing(BaseModel):
    generated_at: str
    provider: str
    model: str
    llm_active: bool
    overall_posture: Literal["critical", "degraded", "healthy"]
    executive_summary: str
    signal_counts: dict[str, int]
    priorities: list[PriorityItem]


def _normalize_gemini_model(raw_model: str) -> str:
    model = (raw_model or "gemini-helium").strip()
    if any(model.startswith(prefix) for prefix in _DEPRECATED_GEMINI_PREFIXES):
        logger.warning("Deprecated Gemini model '%s' configured; substituting 'gemini-helium'", model)
        return "gemini-helium"
    return model


def resolve_provider() -> tuple[str, str]:
    """Return (provider, model_name) based on current configuration."""
    settings = get_settings()
    choice = (settings.llm_provider or "auto").strip().lower()

    if choice == "gemini":
        if settings.gemini_api_key:
            return "gemini", _normalize_gemini_model(settings.gemini_model)
        return "heuristic", "sre-correlation-v1"

    if choice == "openai":
        if settings.llm_api_key or settings.llm_base_url:
            return "openai_compatible", settings.llm_model or "gpt-4o-mini"
        return "heuristic", "sre-correlation-v1"

    if choice == "heuristic":
        return "heuristic", "sre-correlation-v1"

    # auto mode
    if settings.gemini_api_key:
        return "gemini", _normalize_gemini_model(settings.gemini_model)
    if settings.llm_api_key or settings.llm_base_url:
        return "openai_compatible", settings.llm_model or "gpt-4o-mini"
    return "heuristic", "sre-correlation-v1"


def collect_cross_system_signals() -> dict:
    """Gather bounded, high-signal operational telemetry from all cached subsystems."""
    ocp_data = cache.get("mcp:ocp_status_1") or {}
    servers = ocp_data.get("servers") or []
    ocp_summary = ocp_data.get("summary") or {}

    mcp_stats = cache.get("mcp_stats_1") or {}
    app_calls = {
        a.get("name", "").lower(): a.get("count", 0)
        for a in (mcp_stats.get("by_application") or [])
    }

    jira_data = cache.get("jira:all") or {}
    all_issues = jira_data.get("issues") or []
    open_issues = [
        i for i in all_issues
        if i.get("status_category") not in ("Done", "Complete")
    ]
    high_prio_open = [
        i for i in open_issues
        if i.get("priority") in ("Critical", "Highest", "High", "Major", "Blocker")
    ]
    # Sort Critical/Blocker ahead of Major, newest first
    prio_rank = {"Blocker": 0, "Critical": 1, "Highest": 1, "Major": 2, "High": 2}
    high_prio_open.sort(
        key=lambda i: (prio_rank.get(i.get("priority", ""), 9), -(int(i.get("created", "0").replace("-", "") or 0)))
    )

    chatops_summary = cache.get("chatops:data:production") or {}
    chatops_health = cache.get("chatops:health") or {}
    grafana_data = cache.get("grafana:users") or {}
    grafana_summary = grafana_data.get("summary") or {}

    degraded_pods = [
        {
            "name": s.get("name"),
            "namespace": s.get("namespace"),
            "tool": s.get("tool", "unknown").lower(),
            "health": s.get("health"),
            "status": s.get("status"),
            "ready": s.get("ready"),
            "restarts": s.get("restarts", 0),
            "age": s.get("age", ""),
            "age_hours": s.get("age_hours") or 1,
            "memory_pct": s.get("memory_pct"),
            "memory_mib": s.get("memory_mib"),
            "memory_limit": s.get("memory_limit"),
            "cpu_millicores": s.get("cpu_millicores"),
            "daily_tool_calls": app_calls.get(s.get("tool", "").lower(), s.get("request_count", 0)),
        }
        for s in servers
        if s.get("health") in ("critical", "warning") or s.get("status") != "up" or not s.get("ready", True)
    ]

    # Group open tickets by normalized tool name for cross-correlation
    tickets_by_tool: dict[str, list[dict]] = {}
    for issue in open_issues:
        tool_key = (issue.get("tool") or "other").lower()
        tickets_by_tool.setdefault(tool_key, []).append({
            "key": issue.get("key"),
            "summary": issue.get("summary"),
            "priority": issue.get("priority"),
            "type": issue.get("type"),
            "status": issue.get("status"),
            "created": issue.get("created"),
        })

    chatops_down = [
        svc for svc in (chatops_health.get("services") or [])
        if str(svc.get("status", "")).lower() not in ("ok", "healthy", "running")
    ]

    signal_counts = {
        "total_pods": ocp_summary.get("total_pods", len(servers)),
        "critical_pods": sum(1 for p in degraded_pods if p.get("health") == "critical" or p.get("status") != "up"),
        "warning_pods": sum(1 for p in degraded_pods if p.get("health") == "warning"),
        "open_tickets": len(open_issues),
        "open_high_tickets": len(high_prio_open),
        "chatops_5xx": int(chatops_summary.get("errors_5xx") or 0),
    }

    return {
        "signal_counts": signal_counts,
        "degraded_pods": degraded_pods,
        "high_priority_tickets": high_prio_open[:15],
        "tickets_by_tool": {k: v[:5] for k, v in tickets_by_tool.items()},
        "app_calls_24h": app_calls,
        "chatops": {
            "errors_5xx": signal_counts["chatops_5xx"],
            "unique_users": chatops_summary.get("unique_users", 0),
            "unhealthy_services": chatops_down,
        },
        "grafana": {
            "total_users": grafana_summary.get("total_users", 0),
            "active_7d": grafana_summary.get("active_7d", 0),
            "inactive": grafana_summary.get("inactive", 0),
            "never_logged": grafana_summary.get("never_logged", 0),
        },
    }


def _target_jira_tab(ticket_keys: list[str]) -> Literal["jira", "jira-eaas"]:
    for key in ticket_keys:
        if key.startswith(("EAAS-", "CLOUD-")):
            return "jira-eaas"
    return "jira"


def build_heuristic_briefing(signals: dict, provider_label: str = "heuristic") -> PriorityBriefing:
    """Deterministic cross-signal SRE correlation engine (zero external API required)."""
    items: list[PriorityItem] = []
    covered_ticket_keys: set[str] = set()
    tickets_by_tool: dict[str, list[dict]] = signals.get("tickets_by_tool", {})
    counts = signals["signal_counts"]

    # 1. Correlate unhealthy Kubernetes/OpenShift pods with live call blast-radius & open Jira tickets
    # Group degraded pods by tool so multi-replica saturation produces one cohesive priority item per service
    pods_by_tool: dict[str, list[dict]] = {}
    for p in signals.get("degraded_pods", []):
        pods_by_tool.setdefault(p["tool"], []).append(p)

    sorted_tool_groups = sorted(
        pods_by_tool.items(),
        key=lambda kv: (
            0 if any(p["health"] == "critical" or p["status"] != "up" for p in kv[1]) else 1,
            -(kv[1][0].get("daily_tool_calls") or 0),
        ),
    )
    for tool, tool_pods in sorted_tool_groups:
        tool_pods.sort(key=lambda p: (0 if p["health"] == "critical" else 1, -(p.get("memory_pct") or 0)))
        pod = tool_pods[0]
        is_crit = any(p["health"] == "critical" or p["status"] != "up" for p in tool_pods)
        prio: Literal["P0", "P1"] = "P0" if is_crit else "P1"

        related_tickets = [
            t for t in tickets_by_tool.get(tool, [])
            if t.get("priority") in ("Blocker", "Critical", "Highest", "Major", "High")
        ][:2]
        sources = ["OpenShift Pod Health", "K8s Metrics API"]
        evidence = [f"{len(tool_pods)} degraded pod(s)"] if len(tool_pods) > 1 else []

        if pod.get("status") != "up":
            reason = f"Pod {pod['name']} is not Running"
            evidence.append(f"status={pod['status']}")
            action = f"oc describe pod {pod['name']} -n {pod['namespace']} && oc logs {pod['name']} -n {pod['namespace']} --previous"
        elif not pod.get("ready", True) and (pod.get("restarts") or 0) >= 5:
            age_days = max((pod.get("age_hours") or 24) / 24, 0.042)
            rate = round((pod.get("restarts") or 0) / age_days, 1)
            reason = f"Readiness probe flapping & {rate} restarts/day ({pod['memory_pct']}% mem)"
            evidence.append(f"ready=False, restarts={pod['restarts']} ({rate}/day)")
            if pod.get("memory_pct"):
                evidence.append(f"memory={pod['memory_mib']}/{pod['memory_limit']} MiB ({pod['memory_pct']}%)")
            action = (
                f"oc logs {pod['name']} -n {pod['namespace']} --previous --tail=150  # inspect readiness timeouts & memory pressure"
            )
        elif (pod.get("memory_pct") or 0) > 80:
            replica_note = f" across {len(tool_pods)} replicas" if len(tool_pods) > 1 else ""
            reason = f"Memory saturation peaking at {pod['memory_pct']}%{replica_note}"
            evidence.append(f"memory={pod['memory_mib']}/{pod['memory_limit']} MiB ({pod['memory_pct']}%)")
            action = (
                f"oc adm top pods -n {pod['namespace']} && oc set resources deployment/{tool}-mcp -n {pod['namespace']} --limits=memory=2Gi"
            )
        else:
            age_days = max((pod.get("age_hours") or 24) / 24, 0.042)
            rate = round((pod.get("restarts") or 0) / age_days, 1)
            reason = f"Elevated restart velocity ({pod['restarts']} restarts, {rate}/day)"
            evidence.append(f"restarts={pod['restarts']} ({rate}/day)")
            action = f"oc logs {pod['name']} -n {pod['namespace']} --previous --tail=150"

        if pod.get("restarts"):
            evidence.append(f"restarts={pod['restarts']}")
        calls = pod.get("daily_tool_calls") or 0
        if calls:
            sources.append("MCP Usage Logs")
            evidence.append(f"{calls} calls/24h")

        if related_tickets:
            t_keys = [t["key"] for t in related_tickets if t.get("key")]
            covered_ticket_keys.update(t_keys)
            sources.append(f"Jira ({', '.join(t_keys)})")
            evidence.extend(f"{t['key']}: {t['priority']}" for t in related_tickets if t.get("key"))

        blast = (
            f"High blast radius: {tool.upper()} MCP serves {calls} tool calls/24h"
            if calls >= 300
            else f"Affects {tool.upper()} MCP availability in namespace {pod['namespace']}"
        )
        if related_tickets:
            blast += f" and correlates with {len(related_tickets)} open high-priority support ticket(s)."
        else:
            blast += "."

        items.append(
            PriorityItem(
                rank=len(items) + 1,
                priority=prio,
                title=f"{tool.upper()} MCP pod {pod['health']}: {reason}",
                tool=tool,
                category="infrastructure",
                sources=sources,
                impact_summary=blast,
                recommended_action=action,
                evidence=list(dict.fromkeys(evidence)),
                target_tab="mcp",
            )
        )

    # 2. High-priority unaddressed Jira Incidents & Bugs not already merged into a pod incident
    unmerged_crit_by_tool: dict[str, list[dict]] = {}
    for issue in signals.get("high_priority_tickets", []):
        key = issue.get("key", "")
        if key in covered_ticket_keys:
            continue
        if issue.get("priority") in ("Blocker", "Critical", "Highest") or issue.get("type") == "Incident":
            t_name = (issue.get("tool") or "platform").lower()
            unmerged_crit_by_tool.setdefault(t_name, []).append(issue)

    for tool_name, issues in list(unmerged_crit_by_tool.items())[:3]:
        if len(items) >= 6:
            break
        top = issues[0]
        keys = [i["key"] for i in issues[:3] if i.get("key")]
        calls = signals.get("app_calls_24h", {}).get(tool_name, 0)
        has_incident = any(i.get("type") == "Incident" for i in issues)
        sev: Literal["P1", "P2"] = "P1" if has_incident or top.get("priority") in ("Blocker", "Critical") else "P2"
        ev = [f"{k} ({next(i['priority'] for i in issues if i.get('key') == k)})" for k in keys]
        if calls:
            ev.append(f"{calls} MCP calls/24h")

        items.append(
            PriorityItem(
                rank=len(items) + 1,
                priority=sev,
                title=f"Triage {len(issues)} open Critical/Incident ticket(s) for {tool_name.upper()}: {top.get('summary', '')}",
                tool=tool_name,
                category="ticketing",
                sources=[f"Jira ({', '.join(keys)})"] + (["MCP Usage Logs"] if calls else []),
                impact_summary=(
                    f"Open {top.get('type', 'issue')} backlog on {tool_name.upper()} "
                    f"({keys[0]} opened {top.get('created', 'recently')}) awaiting engineering resolution."
                ),
                recommended_action=(
                    f"Assign owner and verify reproduction for {', '.join(keys)}; link to runbook or deployment PR."
                ),
                evidence=ev,
                target_tab=_target_jira_tab(keys),
            )
        )

    # 3. ChatOps 5xx errors or service degradation
    chatops = signals.get("chatops", {})
    if (chatops.get("unhealthy_services") or chatops.get("errors_5xx", 0) >= 20) and len(items) < 6:
        unhealthy = chatops.get("unhealthy_services") or []
        err_5xx = chatops.get("errors_5xx", 0)
        sev_chat: Literal["P1", "P2"] = "P1" if unhealthy else "P2"
        items.append(
            PriorityItem(
                rank=len(items) + 1,
                priority=sev_chat,
                title=(
                    "ChatOps analytics pod degraded"
                    if unhealthy
                    else f"Investigate {err_5xx} HTTP 5xx errors in ChatOps assistant"
                ),
                tool="chatops",
                category="reliability",
                sources=["ChatOps Analytics Proxy", "OpenShift Pod Status"],
                impact_summary=(
                    f"Impacts {chatops.get('unique_users', 0)} ChatOps assistant users across Teams and email channels."
                ),
                recommended_action="Inspect ChatOps pod logs for upstream MCP timeout or OAuth token errors.",
                evidence=[f"errors_5xx={err_5xx}", f"users={chatops.get('unique_users', 0)}"],
                target_tab="chatops",
            )
        )

    # 4. Grafana inactive/dormant user governance (P3)
    graf = signals.get("grafana", {})
    dormant = (graf.get("inactive") or 0) + (graf.get("never_logged") or 0)
    total_graf = graf.get("total_users") or 0
    if total_graf > 0 and dormant / total_graf >= 0.30 and len(items) < 6:
        pct = round(dormant / total_graf * 100)
        items.append(
            PriorityItem(
                rank=len(items) + 1,
                priority="P3",
                title=f"Audit {dormant} dormant Grafana accounts ({pct}% of registered users)",
                tool="grafana",
                category="governance",
                sources=["Grafana Admin API"],
                impact_summary=f"{graf.get('never_logged', 0)} accounts never logged in and {graf.get('inactive', 0)} are inactive >30d.",
                recommended_action="Prune stale non-SSO viewer accounts during monthly access review.",
                evidence=[f"dormant={dormant}/{total_graf}", f"active_7d={graf.get('active_7d', 0)}"],
                target_tab="grafana",
            )
        )

    # Re-index ranks cleanly 1..N
    for idx, item in enumerate(items, start=1):
        item.rank = idx

    if counts["critical_pods"] > 0 or any(i.priority == "P0" for i in items):
        posture: Literal["critical", "degraded", "healthy"] = "critical"
    elif counts["warning_pods"] > 0 or any(i.priority == "P1" for i in items):
        posture = "degraded"
    else:
        posture = "healthy"

    if not items:
        summary = (
            f"All {counts['total_pods']} monitored MCP pods are healthy with zero high-priority ticket escalations."
        )
    else:
        p0_p1 = sum(1 for i in items if i.priority in ("P0", "P1"))
        top_title = items[0].title
        summary = (
            f"Identified {len(items)} cross-system priorities ({p0_p1} immediate P0/P1) across "
            f"{counts['total_pods']} pods and {counts['open_tickets']} open tickets. "
            f"Top action: {top_title}."
        )

    return PriorityBriefing(
        generated_at=datetime.now(timezone.utc).isoformat(),
        provider=provider_label,
        model="sre-correlation-v1",
        llm_active=False,
        overall_posture=posture,
        executive_summary=summary,
        signal_counts=counts,
        priorities=items,
    )


_SYSTEM_PROMPT = """You are a Principal Site Reliability Engineer (SRE) triaging live telemetry for an OpenShift/Kubernetes platform team running internal MCP microservices (nexus, bitbucket, artifactory, jenkins, ocp, eaas), Jira ticketing, ChatOps, and Grafana.

Given the JSON snapshot of live monitoring and ticketing signals:
1. Correlate infrastructure symptoms (critical/warning pods, memory saturation, high restart rates, high 24h call blast radius) with open Critical/Major Jira tickets for the same tool into unified priority items instead of listing duplicates.
2. Rank the top 3 to 6 actionable priorities strictly from highest urgency (P0 = service down / >95% memory / active outage, P1 = warning pod saturation or critical customer incident, P2 = major bug backlog or elevated 5xx rate, P3 = adoption/access hygiene).
3. Cite ONLY exact pod names, metric numbers, and Jira ticket keys present in the input JSON inside `evidence` and `sources`. Never invent ticket keys or metrics.
4. Set `target_tab` to one of: "mcp", "mcpusage", "jira", "jira-eaas" (for EAAS-* or CLOUD-* tickets), "grafana", "chatops".
Return valid JSON matching the requested schema."""


def _call_gemini_interactions(signals: dict, model: str) -> _LLMPriorityOutput:
    """Invoke Google Gemini Interactions API with strict JSON Schema output."""
    settings = get_settings()
    base_url = settings.gemini_api_base_url.rstrip("/")
    url = f"{base_url}/interactions"

    session = create_http_session(trust_env=True, retries=1)
    payload = {
        "model": model,
        "system_instruction": _SYSTEM_PROMPT,
        "input": f"Triaged telemetry snapshot:\n{json.dumps(signals, default=str)}",
        "store": False,
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": _LLMPriorityOutput.model_json_schema(),
        },
    }
    resp = session.post(
        url,
        headers={
            "x-goog-api-key": settings.gemini_api_key,
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=settings.llm_timeout_seconds,
    )
    resp.raise_for_status()
    body = resp.json()

    text_chunks: list[str] = []
    if isinstance(body.get("output_text"), str) and body["output_text"].strip():
        text_chunks.append(body["output_text"])
    else:
        for step in body.get("steps") or []:
            if step.get("type") == "model_output":
                for part in step.get("content") or []:
                    if part.get("type") == "text" and part.get("text"):
                        text_chunks.append(part["text"])

    raw_json = "".join(text_chunks).strip()
    if not raw_json:
        raise ValueError("Gemini interaction response contained no model_output text")
    return _LLMPriorityOutput.model_validate_json(raw_json)


def _extract_json_object(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _call_openai_compatible(signals: dict, model: str) -> _LLMPriorityOutput:
    """Invoke OpenAI-compatible /v1/chat/completions (OpenAI, Ollama, LiteLLM, vLLM)."""
    settings = get_settings()
    base_url = (settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{base_url}/chat/completions"

    session = create_http_session(bearer_token=settings.llm_api_key, trust_env=True, retries=1)
    schema_hint = json.dumps(_LLMPriorityOutput.model_json_schema())
    payload = {
        "model": model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": f"{_SYSTEM_PROMPT}\n\nRespond ONLY with a JSON object conforming to this JSON Schema:\n{schema_hint}",
            },
            {
                "role": "user",
                "content": json.dumps(signals, default=str),
            },
        ],
    }
    resp = session.post(url, json=payload, timeout=settings.llm_timeout_seconds)
    resp.raise_for_status()
    body = resp.json()
    choices = body.get("choices") or []
    if not choices:
        raise ValueError("OpenAI-compatible endpoint returned empty choices")
    content = choices[0].get("message", {}).get("content", "")
    return _LLMPriorityOutput.model_validate_json(_extract_json_object(content))


def generate_priority_briefing(force: bool = False) -> dict:
    """Return cached or freshly synthesized cross-system priority briefing."""
    settings = get_settings()
    if not force:
        cached = cache.get(AI_CACHE_KEY)
        if cached:
            return cached

    signals = collect_cross_system_signals()
    provider, model = resolve_provider()

    if provider == "heuristic":
        start = time.perf_counter()
        label = "demo_heuristic" if settings.demo_mode else "heuristic"
        briefing = build_heuristic_briefing(signals, provider_label=label)
        LLM_LATENCY_SECONDS.labels(provider=label, model=briefing.model).observe(time.perf_counter() - start)
        LLM_REQUESTS_TOTAL.labels(provider=label, model=briefing.model, status="success").inc()
    else:
        start = time.perf_counter()
        try:
            if provider == "gemini":
                llm_out = _call_gemini_interactions(signals, model=model)
            else:
                llm_out = _call_openai_compatible(signals, model=model)

            for idx, item in enumerate(llm_out.priorities, start=1):
                item.rank = idx

            briefing = PriorityBriefing(
                generated_at=datetime.now(timezone.utc).isoformat(),
                provider=provider,
                model=model,
                llm_active=True,
                overall_posture=llm_out.overall_posture,
                executive_summary=llm_out.executive_summary,
                signal_counts=signals["signal_counts"],
                priorities=llm_out.priorities,
            )
            LLM_LATENCY_SECONDS.labels(provider=provider, model=model).observe(time.perf_counter() - start)
            LLM_REQUESTS_TOTAL.labels(provider=provider, model=model, status="success").inc()
            logger.info("Synthesized %d operational priorities via %s (%s)", len(briefing.priorities), provider, model)
        except Exception as e:
            LLM_LATENCY_SECONDS.labels(provider=provider, model=model).observe(time.perf_counter() - start)
            LLM_REQUESTS_TOTAL.labels(provider=provider, model=model, status="fallback").inc()
            logger.warning("LLM triage (%s/%s) failed (%s) — falling back to SRE correlation engine", provider, model, e)
            briefing = build_heuristic_briefing(signals, provider_label=f"{provider}_fallback")

    result = briefing.model_dump()
    update_priority_metrics(result["priorities"])
    cache.set(AI_CACHE_KEY, result, ttl=max(30, settings.llm_cache_ttl_seconds))
    return result
