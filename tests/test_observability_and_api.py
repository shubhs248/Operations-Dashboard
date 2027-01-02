"""Integration and smoke tests for FastAPI endpoints, probes, and Prometheus metrics."""
from fastapi.testclient import TestClient

from app.main import app


def test_liveness_and_readiness_probes():
    with TestClient(app) as client:
        live = client.get("/healthz")
        assert live.status_code == 200
        assert live.json() == {"status": "ok"}
        assert live.headers.get("cache-control") == "no-store"

        ready = client.get("/readyz")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ready"
        assert body["demo_mode"] is True
        assert body["database"]["ok"] is True
        assert body["cache"]["ok"] is True
        assert ready.headers.get("cache-control") == "no-store"


def test_prometheus_metrics_exposition():
    with TestClient(app) as client:
        client.get("/api/mcp/status")
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert "text/plain" in resp.headers.get("content-type", "")
        assert resp.headers.get("cache-control") == "no-store"

        text = resp.text
        assert "platform_ops_up 1.0" in text
        assert "platform_ops_demo_mode 1.0" in text
        assert 'platform_ops_mcp_pods{' in text
        assert 'platform_ops_mcp_pod_memory_mib{' in text
        assert 'platform_ops_http_requests_total{' in text


def test_demo_mode_dashboard_and_api_endpoints():
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "Platform Operations Dashboard" in home.text

        meta = client.get("/api/meta")
        assert meta.status_code == 200
        assert meta.json()["demo_mode"] is True

        status_resp = client.get("/api/mcp/status?days=1")
        assert status_resp.status_code == 200
        payload = status_resp.json()
        assert payload["summary"]["total_pods"] == 12
        assert payload["summary"]["warning_pods"] >= 1
        assert payload["summary"]["critical_pods"] >= 1

        stats = client.get("/api/mcp-stats/summary?days=1")
        assert stats.status_code == 200
        assert stats.json()["total_tool_calls"] > 0

        filtered = client.get("/api/mcp-stats/functions?days=1&app=nexus")
        assert filtered.status_code == 200
        assert len(filtered.json()["functions"]) > 0

        jira = client.get("/api/jira/open?days=30")
        assert jira.status_code == 200
        assert "open_summary" in jira.json()

        # Malformed ?days= query parameter should degrade safely instead of raising HTTP 500
        jira_bad_days = client.get("/api/jira/issues?days=not-an-int")
        assert jira_bad_days.status_code == 200
        assert jira_bad_days.json()["total"] > 0

        grafana = client.get("/api/grafana/users")
        assert grafana.status_code == 200
        assert grafana.json()["summary"]["total_users"] > 0

        chatops = client.get("/api/chatops/summary")
        assert chatops.status_code == 200
        assert chatops.json()["unique_users"] > 0
