"""Rich, realistic demo-mode telemetry seeding across all 6 connected subsystems.

When ``DEMO_MODE=true`` the app skips live upstream collectors and seeds
cohesive, cross-correlated operational data across:
  1. Kubernetes / OpenShift Fleet Health (12 HA pods across 6 MCP deployments,
     including correlated critical OOM risk on EaaS and readiness flapping on Bitbucket)
  2. MCP Pod-Log Usage Analytics (24 engineers + 4 CI/integration service accounts,
     business-hour 24h traffic curves, 3-day trends, and function distributions)
  3. Jira Ticketing across DEVOPS, EAAS, and CLOUD (320+ tickets spanning both OGS
     incidents/bugs/support and Planned stories/features/epics, directly correlated
     with the active pod health anomalies)
  4. Grafana User Adoption & Access Governance (96 users across OAuth/LDAP/Basic)
  5. ChatOps Assistant Analytics (365-day time-series, channel split, MCP adoption, 5xx rate)
"""
from datetime import datetime, timedelta, timezone
import math
import random

from app import cache
from app.metrics import DEMO_MODE_GAUGE, update_fleet_metrics, update_priority_metrics

_TTL = 10 * 365 * 24 * 3600

_TOOLS = ["eaas", "bitbucket", "ocp", "nexus", "jenkins", "artifactory"]

_TOOL_FUNCTIONS = {
    "nexus": [
        "search_artifacts", "list_repositories", "get_system_status",
        "check_filesystem_space", "rebuild_index", "trace_proxy_chain",
    ],
    "bitbucket": [
        "get_pull_requests", "search_bitbucket", "get_commit_details",
        "scan_pr_secrets", "manage_branches", "pr_analytics", "compare_refs",
    ],
    "artifactory": [
        "artifactory_search", "artifactory_aql_query", "artifactory_get",
        "artifactory_cleanup_policy", "artifactory_federated_sync",
    ],
    "jenkins": [
        "jenkins_jobs", "jenkins_builds", "jenkins_build_log_snapshot",
        "jenkins_queue", "jenkins_nodes", "jenkins_list_branches",
    ],
    "ocp": [
        "get_current_cluster_state", "get_not_running_pods", "get_nodes",
        "get_cpu_ram_requests_limits_per_namespace", "get_operators_state", "oc_run",
    ],
    "eaas": [
        "get_vapps", "power_on_vapp", "create_vapp_from_template",
        "check_vm_connectivity", "get_vm_performance_metrics", "increase_vm_filesystem",
    ],
}

_HUMAN_USERS = [
    "jsmith", "apatel", "mwang", "rgomez", "lchen", "kdubois", "ssingh",
    "torourke", "nkowalski", "fbianchi", "hokafor", "ymoreau", "dnovak",
    "ekim", "cfernandez", "pzimmerman", "abergstrom", "rsharma", "vpetrov",
    "mbennett", "tnguyen", "salkhalil", "jmeier", "ksuzuki",
]

_SERVICE_ACCOUNTS = [
    "svc_ci_orchestrator",
    "app_release_bot",
    "integ_gitops_sync",
    "_unknown",
]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else dt.replace(tzinfo=timezone.utc).isoformat()


def _human_age_label(days_ago: int | None) -> str:
    if days_ago is None:
        return "Never"
    if days_ago == 0:
        return "2h ago"
    if days_ago == 1:
        return "1d ago"
    if days_ago < 30:
        return f"{days_ago}d ago"
    months = max(1, days_ago // 30)
    return f"{months}mo ago"


# ── 1. Kubernetes / OpenShift MCP Pod Health (12 HA pods across 6 tools) ────
def _build_pod_health() -> list[dict]:
    now = datetime.now(timezone.utc)
    specs = [
        # tool, pod_suffix, status, restarts, age_hours, ready, mem_pct, cpu_m, mem_mib, cpu_lim, mem_lim
        ("eaas",        "7f9c4d8b6-k4p9m", "up", 3,  186.0, True,  96.5, 420, 988,  500, 1024),  # CRITICAL: memory > 95%
        ("eaas",        "7f9c4d8b6-x2w8q", "up", 1,  186.0, True,  83.2, 355, 852,  500, 1024),  # WARNING: memory > 80%
        ("bitbucket",   "6b8d5c9f4-m9v2n", "up", 14, 48.0,  False, 84.0, 390, 860,  500, 1024),  # WARNING: 7.0 restarts/day + not ready
        ("bitbucket",   "6b8d5c9f4-q4t7r", "up", 1,  410.0, True,  62.5, 215, 640,  500, 1024),
        ("bitbucket",   "6b8d5c9f4-z8j3l", "up", 0,  410.0, True,  58.0, 195, 594,  500, 1024),
        ("ocp",         "5d4a9e7c1-p3n6k", "up", 0,  680.0, True,  44.0, 130, 450,  500, 1024),
        ("ocp",         "5d4a9e7c1-v7m2j", "up", 0,  680.0, True,  39.5, 115, 404,  500, 1024),
        ("jenkins",     "8c2f1b6a9-h5r8t", "up", 2,  590.0, True,  71.0, 275, 727,  500, 1024),
        ("jenkins",     "8c2f1b6a9-w9d4s", "up", 1,  590.0, True,  64.0, 240, 655,  500, 1024),
        ("nexus",       "4e7b3c2d8-l6f1p", "up", 1,  650.0, True,  58.0, 165, 594,  500, 1024),
        ("nexus",       "4e7b3c2d8-n2k9c", "up", 0,  650.0, True,  51.5, 145, 527,  500, 1024),
        ("artifactory", "9a1d6f4e2-b8g5y", "up", 0,  720.0, True,  49.0, 140, 502,  500, 1024),
    ]
    servers = []
    for tool, suffix, status, restarts, age_h, ready, mem_pct, cpu_m, mem_mib, cpu_lim, mem_lim in specs:
        rate = restarts / max(age_h / 24, 0.042)
        if status != "up" or mem_pct > 95 or rate > 10:
            health = "critical"
        elif rate > 4 or mem_pct > 80 or not ready:
            health = "warning"
        else:
            health = "healthy"
        d, h = divmod(int(age_h), 24)
        pod_name = f"{tool}-mcp-{suffix}"
        servers.append({
            "name": pod_name,
            "namespace": f"{tool}-mcp",
            "container": f"{tool}-mcp",
            "host": f"{tool}-mcp/{pod_name}",
            "port": 8000,
            "status": status,
            "restarts": restarts,
            "age": f"{d}d {h}h" if d else f"{h}h",
            "age_hours": age_h,
            "ready": ready,
            "cpu_limit": cpu_lim,
            "cpu_request": 100,
            "memory_limit": mem_lim,
            "memory_request": 256,
            "cpu_millicores": cpu_m,
            "memory_mib": mem_mib,
            "memory_pct": mem_pct,
            "health": health,
            "tool": tool,
            "request_count": 0,
            "checked_at": _iso(now),
        })
    return servers


def _pod_summary(servers: list[dict]) -> dict:
    up = sum(1 for s in servers if s["status"] == "up")
    seen_tool_reqs: dict[str, int] = {}
    for s in servers:
        seen_tool_reqs.setdefault(s["tool"], s["request_count"])
    total_reqs = sum(seen_tool_reqs.values())
    return {
        "servers_up": up,
        "servers_down": len(servers) - up,
        "total_pods": len(servers),
        "healthy_pods": sum(1 for s in servers if s["health"] == "healthy"),
        "warning_pods": sum(1 for s in servers if s["health"] == "warning"),
        "critical_pods": sum(1 for s in servers if s["health"] == "critical"),
        "total_requests": total_reqs,
        "total_tool_calls": total_reqs,
        "tools_active": len({s["tool"] for s in servers}),
        "total_cpu_millicores": sum(s["cpu_millicores"] for s in servers),
        "total_memory_mib": sum(s["memory_mib"] for s in servers),
        "total_restarts": sum(s["restarts"] for s in servers),
        "collected_at": _iso(datetime.now(timezone.utc)),
    }


# ── 2. MCP Pod-Log Usage Analytics ──────────────────────────────────────────
def _build_mcp_stats(days: int) -> dict:
    rng = random.Random(100 + days)
    base_weights = {
        "eaas": 1140,
        "bitbucket": 960,
        "ocp": 740,
        "jenkins": 580,
        "nexus": 470,
        "artifactory": 330,
    }
    by_application, func_tool_map, by_function = [], {}, []
    per_tool_calls = {}
    for tool in _TOOLS:
        base = int(base_weights[tool] * days * rng.uniform(0.92, 1.08))
        per_tool_calls[tool] = base
        by_application.append({"name": tool, "count": base})
        fns = _TOOL_FUNCTIONS[tool]
        weights = [max(1, len(fns) - idx + rng.uniform(-0.3, 0.8)) for idx in range(len(fns))]
        w_sum = sum(weights)
        allocated = 0
        for idx, fn in enumerate(fns):
            func_tool_map[fn] = tool
            c = base - allocated if idx == len(fns) - 1 else max(5, int(base * (weights[idx] / w_sum)))
            allocated += c
            by_function.append({"name": fn, "count": c})

    by_application.sort(key=lambda x: -x["count"])
    by_function.sort(key=lambda x: -x["count"])
    total = sum(a["count"] for a in by_application)

    all_user_functions, top_users = {}, []
    for idx, user in enumerate(_HUMAN_USERS):
        n_tools = rng.randint(2, 4) if idx < 10 else rng.randint(1, 3)
        user_tools = rng.sample(_TOOLS, n_tools)
        fns = {}
        activity_scale = max(0.35, 1.5 - (idx * 0.045))
        for tool in user_tools:
            picked_fns = rng.sample(_TOOL_FUNCTIONS[tool], rng.randint(2, min(4, len(_TOOL_FUNCTIONS[tool]))))
            for fn in picked_fns:
                fns[fn] = max(2, int(rng.randint(8, 52) * days * activity_scale))
        all_user_functions[user] = fns
        count = sum(fns.values())
        top = sorted(fns.items(), key=lambda x: -x[1])[:5]
        top_users.append({
            "username": user,
            "count": count,
            "top_functions": [
                {"name": fn, "count": c, "pct": round(c / count * 100, 1)}
                for fn, c in top
            ],
            "tools_used": sorted(user_tools),
        })

    # Seed realistic CI / automation / unattributed service accounts
    sa_profiles = [
        ("svc_ci_orchestrator", ["jenkins", "artifactory", "nexus"], 210),
        ("app_release_bot", ["bitbucket", "jenkins"], 145),
        ("integ_gitops_sync", ["ocp", "bitbucket"], 115),
        ("_unknown", ["nexus"], 28),
    ]
    for sa_name, sa_tools, base_rate in sa_profiles:
        fns = {}
        for tool in sa_tools:
            for fn in _TOOL_FUNCTIONS[tool][:2]:
                fns[fn] = int(base_rate * days * rng.uniform(0.7, 1.2) / len(sa_tools))
        all_user_functions[sa_name] = fns
        count = sum(fns.values())
        top = sorted(fns.items(), key=lambda x: -x[1])[:5]
        top_users.append({
            "username": sa_name,
            "count": count,
            "top_functions": [
                {"name": fn, "count": c, "pct": round(c / max(1, count) * 100, 1)}
                for fn, c in top
            ],
            "tools_used": sa_tools,
        })

    top_users.sort(key=lambda u: -u["count"])

    # Time-series: space-separated hourly timestamps ("YYYY-MM-DD HH:00") for 1D so frontend renders 24H view
    daily_users = []
    now_utc = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if days == 1:
        for h in range(24):
            slot = now_utc - timedelta(hours=23 - h)
            # Smooth diurnal engineering activity curve peaking 09:00-17:00 UTC
            diurnal = 0.45 + 0.85 * math.exp(-((slot.hour - 13.5) ** 2) / 26.0)
            label = slot.strftime("%Y-%m-%d %H:00")
            bucket = {
                t: max(2, int((per_tool_calls[t] / 24.0) * diurnal * rng.uniform(0.85, 1.15)))
                for t in _TOOLS
            }
            active_u = min(len(_HUMAN_USERS), max(4, int(len(_HUMAN_USERS) * 0.68 * diurnal)))
            daily_users.append({
                "date": label,
                "users": active_u,
                "requests": sum(bucket.values()),
                "by_tool": bucket,
            })
    else:
        today = now_utc.date()
        for i in range(days):
            day = today - timedelta(days=days - 1 - i)
            wknd_factor = 0.42 if day.weekday() >= 5 else 1.05
            bucket = {
                t: max(10, int((per_tool_calls[t] / days) * wknd_factor * rng.uniform(0.9, 1.12)))
                for t in _TOOLS
            }
            daily_users.append({
                "date": str(day),
                "users": max(6, int(len(_HUMAN_USERS) * 0.78 * wknd_factor)),
                "requests": sum(bucket.values()),
                "by_tool": bucket,
            })

    return {
        "collected_at": _iso(datetime.now(timezone.utc)),
        "period_days": days,
        "total_requests": total,
        "total_tool_calls": total,
        "by_application": by_application,
        "by_function": by_function,
        "top_users": top_users,
        "all_user_functions": all_user_functions,
        "func_tool_map": func_tool_map,
        "daily_users": daily_users,
    }


# ── 3. Jira Ticketing (320+ tickets: OGS Incidents/Bugs + Planned Stories/Epics)
def _build_jira() -> dict:
    rng = random.Random(77)
    now = datetime.now(timezone.utc)

    # Pin realistic, directly correlated open incidents/tickets for the AI Priority Queue
    pinned = [
        ("EAAS-1402", "EAAS", "EaaS MCP pod memory >96% and OOM risk during concurrent vApp template clones",
         "Incident", "Critical", "Open", "To Do", "rsharma", "eaas", 0),
        ("EAAS-1398", "EAAS", "Memory leak in create_vapp_from_template session pool under burst load",
         "Bug", "Major", "In Progress", "In Progress", "apatel", "eaas", 2),
        ("DEVOPS-1289", "DEVOPS", "Bitbucket MCP pod readiness probe flapping & 7 restarts/day on PR secret scans",
         "Incident", "Critical", "Open", "To Do", "mwang", "bitbucket", 0),
        ("DEVOPS-1284", "DEVOPS", "Bitbucket MCP diff cache unbounded memory growth on large monorepo PRs",
         "Bug", "Major", "In Progress", "In Progress", "kdubois", "bitbucket", 3),
        ("CLOUD-1195", "CLOUD", "OpenShift tenant ResourceQuota saturation blocking transient EaaS sandbox namespaces",
         "Incident", "Major", "Open", "To Do", "lchen", "ocp", 1),
        ("DEVOPS-1279", "DEVOPS", "Jenkins MCP multibranch build log snapshot timeout on >50MB console outputs",
         "Bug", "Major", "Open", "To Do", "jsmith", "jenkins", 4),
        ("DEVOPS-1275", "DEVOPS", "Add Prometheus ServiceMonitor and persistent Redis alert deduplication for MCP fleet",
         "Feature", "Major", "In Progress", "In Progress", "rsharma", "platform", 5),
        ("EAAS-1391", "EAAS", "Self-service VM lease extension workflow via ChatOps slash command",
         "Story", "Major", "In Progress", "In Progress", "rgomez", "eaas", 6),
    ]

    issues = []
    for key, _proj, summary, itype, prio, status, cat, assignee, tool, days_old in pinned:
        created = now - timedelta(days=days_old)
        issues.append({
            "key": key,
            "summary": summary,
            "type": itype,
            "priority": prio,
            "status": status,
            "status_category": cat,
            "assignee": assignee,
            "tool": tool,
            "created": created.strftime("%Y-%m-%d"),
            "created_month": created.strftime("%Y-%m"),
            "url": f"https://jira.example.com/browse/{key}",
        })

    ogs_templates = [
        ("Bug", "MCP pod restarting under burst API requests", ["bitbucket", "eaas", "jenkins"]),
        ("Incident", "Upstream TLS handshake timeout from tool namespace", ["nexus", "artifactory", "ocp"]),
        ("Support", "Grant namespace RBAC view role for new microservice onboarding", ["ocp", "platform"]),
        ("Support", "Grafana SSO team folder permission & viewer access request", ["grafana", "platform"]),
        ("Task", "Tune container memory & CPU requests based on 30d VPA recommendation", ["eaas", "bitbucket", "jenkins"]),
        ("Bug", "Slow AQL artifact query latency on federated repository", ["artifactory", "nexus"]),
        ("Change", "Upgrade MCP Python base runtime image to 3.12-slim security patch", ["platform", "jenkins", "nexus"]),
        ("Support", "Extend vApp sandbox lease quota for release regression suite", ["eaas"]),
    ]
    planned_templates = [
        ("Story", "Add rate-aware pod health scoring & RESOLVED email notifications", ["platform", "ocp"]),
        ("Feature", "Expose OpenMetrics /metrics endpoint for Prometheus Operator scraping", ["platform", "grafana"]),
        ("Epic", "Q1 Platform MCP Fleet Reliability & Multi-Cluster Observability Hardening", ["platform", "ocp"]),
        ("Story", "Automate Nexus & Artifactory cleanup policy dry-run reporting", ["nexus", "artifactory"]),
        ("Feature", "Automated vApp template disk consolidation & snapshot pruning", ["eaas"]),
        ("Story", "Integrate PR secret-scan summary badges into Bitbucket MCP", ["bitbucket"]),
    ]

    projects = ["DEVOPS", "EAAS", "CLOUD"]
    priorities = ["Critical", "Major", "Minor", "Minor", "Trivial"]

    for n in range(320):
        proj = rng.choices(projects, weights=[0.46, 0.34, 0.20])[0]
        # Spread across trailing 350 days with higher recent density
        days_ago = int((rng.random() ** 1.35) * 345)
        created = now - timedelta(days=days_ago)

        is_planned = rng.random() < 0.28
        itype, summary, candidate_tools = rng.choice(planned_templates if is_planned else ogs_templates)
        tool = "eaas" if proj == "EAAS" and rng.random() < 0.65 else rng.choice(candidate_tools)

        # Older tickets much more likely to be Resolved/Closed
        resolve_prob = 0.35 if days_ago <= 14 else (0.78 if days_ago <= 60 else 0.94)
        if rng.random() < resolve_prob:
            status, cat = rng.choice([("Resolved", "Done"), ("Closed", "Done")])
        else:
            status, cat = rng.choice([("Open", "To Do"), ("In Progress", "In Progress")])

        prio = rng.choice(priorities)
        if cat != "Done" and days_ago > 45 and prio == "Critical":
            prio = "Minor"

        key = f"{proj}-{1020 + n}"
        issues.append({
            "key": key,
            "summary": summary,
            "type": itype,
            "priority": prio,
            "status": status,
            "status_category": cat,
            "assignee": rng.choice(_HUMAN_USERS),
            "tool": tool,
            "created": created.strftime("%Y-%m-%d"),
            "created_month": created.strftime("%Y-%m"),
            "url": f"https://jira.example.com/browse/{key}",
        })

    issues.sort(key=lambda i: i["created"], reverse=True)
    return {"issues": issues}


# ── 4. Grafana User Adoption & Governance (96 users) ────────────────────────
def _build_grafana() -> dict:
    rng = random.Random(111)
    auth_choices = [["OAuth"], ["OAuth"], ["LDAP"], ["LDAP"], ["Basic"]]
    users = []
    now = datetime.now(timezone.utc)
    roster = _HUMAN_USERS + [f"{u}_{idx}" for idx in range(1, 4) for u in _HUMAN_USERS]

    for i, login in enumerate(roster[:96]):
        roll = rng.random()
        if roll < 0.38:
            days_ago = rng.randint(0, 7)
            status = "active_7d"
        elif roll < 0.66:
            days_ago = rng.randint(8, 30)
            status = "active_30d"
        elif roll < 0.88:
            days_ago = rng.randint(31, 210)
            status = "inactive"
        else:
            days_ago = None
            status = "never"

        last_seen = "0001-01-01T00:00:00Z" if days_ago is None else _iso(now - timedelta(days=days_ago))
        pretty_name = login.replace("_", " ").title()
        users.append({
            "id": i + 1,
            "login": login,
            "name": pretty_name,
            "email": f"{login}@example.com",
            "status": status,
            "days_ago": days_ago,
            "lastSeenAt": last_seen,
            "lastSeenAtAge": _human_age_label(days_ago),
            "isDisabled": False,
            "authLabels": rng.choice(auth_choices),
        })

    summary = {
        "total_users": len(users),
        "active_7d": sum(1 for u in users if u["status"] == "active_7d"),
        "active_30d": sum(1 for u in users if u["status"] == "active_30d"),
        "inactive": sum(1 for u in users if u["status"] == "inactive"),
        "never_logged": sum(1 for u in users if u["status"] == "never"),
        "collected_at": _iso(now),
    }
    return {"users": users, "summary": summary}


# ── 5. ChatOps Assistant Analytics (365-day full history) ───────────────────
def _build_chatops():
    rng = random.Random(232)
    today = datetime.now(timezone.utc).date()
    daily = []
    for i in range(365):
        day = today - timedelta(days=364 - i)
        growth = 0.65 + 0.55 * (i / 365.0)
        wknd = 0.35 if day.weekday() >= 5 else 1.0
        reqs = max(25, int(rng.randint(240, 460) * growth * wknd))
        mcp_c = max(10, int(reqs * rng.uniform(0.42, 0.58)))
        users = max(6, int(rng.randint(32, 68) * growth * wknd))
        mails = max(4, int(reqs * rng.uniform(0.16, 0.25)))
        errs = rng.choices([0, 1, 2, 5, 9], weights=[0.48, 0.28, 0.14, 0.07, 0.03])[0]
        daily.append({
            "date": str(day),
            "users": users,
            "requests": reqs,
            "mcp_calls": mcp_c,
            "mails_sent": mails,
            "errors": errs,
        })

    trailing_30 = daily[-30:]
    errors_30d = sum(d["errors"] for d in trailing_30)
    msgs_30d = sum(d["requests"] for d in trailing_30)
    mails_30d = sum(d["mails_sent"] for d in trailing_30)
    mcp_30d = sum(d["mcp_calls"] for d in trailing_30)

    summary = {
        "teams_messages": msgs_30d,
        "unique_users": 84,
        "errors_5xx": max(24, errors_30d),
        "mail": {"mails_sent": mails_30d},
    }
    activity = {
        "daily": daily,
        "total_users": 84,
        "mail": {"mails_sent": mails_30d},
    }
    channels = {
        "teams_direct": {"messages": int(msgs_30d * 0.44), "pct": 44.0},
        "mail_forward": {"messages": int(msgs_30d * 0.31), "pct": 31.0},
        "mail_direct": {"messages": int(msgs_30d * 0.15), "pct": 15.0},
        "teams_forward": {"messages": int(msgs_30d * 0.10), "pct": 10.0},
        "total_messages": msgs_30d,
    }
    tool_weights = {"eaas": 0.26, "bitbucket": 0.22, "ocp": 0.19, "jenkins": 0.14, "nexus": 0.11, "artifactory": 0.08}
    mcp = {
        "total_calls": mcp_30d,
        "adoption": {"pct": 74, "mcp_users": 62, "total_users": 84},
        "tools": [{"tool": t, "count": int(mcp_30d * w)} for t, w in tool_weights.items()],
    }
    health = {
        "services": [
            {"name": "ChatOps Analytics API", "env": "prod", "status": "ok"},
            {"name": "ChatOps Worker Pod", "env": "prod", "status": "Running",
             "restarts": 1, "ready": True, "age": "18d 6h"},
            {"name": "Teams Webhook Relay", "env": "prod", "status": "ok"},
        ],
        "pod": {"name": "chatops-analytics-api-6f9b8d-k2m7v", "phase": "Running",
                "restarts": 1, "ready": True, "age": "18d 6h"},
    }
    return summary, activity, channels, mcp, health


def seed_demo_cache():
    """Populate every cache key the routers read with cohesive synthetic data."""
    servers = _build_pod_health()
    summary = _pod_summary(servers)
    for days in (1, 2, 3):
        cache.set(f"mcp:ocp_status_{days}", {"servers": servers, "summary": summary}, ttl=_TTL)
    cache.set("mcp:tools", _TOOLS, ttl=_TTL)

    for days in (1, 2, 3):
        stats = _build_mcp_stats(days)
        cache.set(f"mcp_stats_{days}", stats, ttl=_TTL)
        if days == 1:
            counts = {a["name"]: a["count"] for a in stats["by_application"]}
            for s in servers:
                s["request_count"] = counts.get(s["tool"], 0)
            summary = _pod_summary(servers)
            for d in (1, 2, 3):
                cache.set(f"mcp:ocp_status_{d}", {"servers": servers, "summary": summary}, ttl=_TTL)

    cache.set("jira:all", _build_jira(), ttl=_TTL)
    cache.set("grafana:users", _build_grafana(), ttl=_TTL)
    cache.set("grafana:panels", [], ttl=_TTL)

    s, a, c, m, h = _build_chatops()
    cache.set("chatops:data:production", s, ttl=_TTL)
    cache.set("chatops:activity:production", a, ttl=_TTL)
    cache.set("chatops:channels:production", c, ttl=_TTL)
    cache.set("chatops:mcp:production", m, ttl=_TTL)
    cache.set("chatops:health", h, ttl=_TTL)

    DEMO_MODE_GAUGE.set(1)
    update_fleet_metrics(servers)
    from app.ai_triage import (
        AI_CACHE_KEY,
        build_heuristic_briefing,
        collect_cross_system_signals,
        resolve_provider,
    )
    cache.delete(AI_CACHE_KEY)
    baseline = build_heuristic_briefing(
        collect_cross_system_signals(),
        provider_label="demo_heuristic",
    ).model_dump()
    update_priority_metrics(baseline["priorities"])
    if resolve_provider()[0] == "heuristic":
        cache.set(AI_CACHE_KEY, baseline, ttl=_TTL)
