"""Unit and API integration tests for the multi-provider LLM Operations Priority Triage Engine."""
import json

from fastapi.testclient import TestClient

from app import ai_triage, cache, config
from app.main import app


class _FakeResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


class _FakeSession:
    def __init__(self, response: _FakeResponse):
        self._response = response
        self.calls: list[tuple[str, dict]] = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self._response


def test_zero_key_heuristic_priority_correlation_and_metrics():
    with TestClient(app) as client:
        status_resp = client.get("/api/ai/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["provider"] == "heuristic"
        assert status_resp.json()["llm_configured"] is False

        resp = client.get("/api/ai/priorities")
        assert resp.status_code == 200
        data = resp.json()
        assert data["overall_posture"] == "critical"
        assert data["llm_active"] is False
        assert len(data["priorities"]) >= 2

        # Top item must be the critical memory-saturated EaaS pod (P0)
        top = data["priorities"][0]
        assert top["rank"] == 1
        assert top["priority"] == "P0"
        assert top["tool"] == "eaas"
        assert top["target_tab"] == "mcp"
        assert any("96.5%" in ev for ev in top["evidence"])

        # Prometheus /metrics must expose priority queue gauges
        metrics_text = client.get("/metrics").text
        assert 'platform_ops_priority_items{priority="P0"} 1.0' in metrics_text


def test_gemini_interactions_structured_output_and_model_upgrade(monkeypatch):
    # Configure deprecated model name to verify automatic substitution to gemini-helium
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.0-flash")
    config.get_settings.cache_clear()

    provider, resolved_model = ai_triage.resolve_provider()
    assert provider == "gemini"
    assert resolved_model == "gemini-helium"

    llm_payload = {
        "overall_posture": "critical",
        "executive_summary": "EaaS pod is at 96.5% memory saturation alongside open critical Jira incidents.",
        "priorities": [
            {
                "rank": 1,
                "priority": "P0",
                "title": "Mitigate EaaS MCP OOM risk (96.5% memory)",
                "tool": "eaas",
                "category": "infrastructure",
                "sources": ["OpenShift Metrics", "Jira (EAAS-1002)"],
                "impact_summary": "High blast radius on EaaS microservice.",
                "recommended_action": "Increase memory limit to 2Gi and inspect heap.",
                "evidence": ["memory=985/1024 MiB", "EAAS-1002"],
                "target_tab": "mcp",
            }
        ],
    }
    fake_session = _FakeSession(
        _FakeResponse(
            200,
            {
                "id": "v1_test",
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": json.dumps(llm_payload)}],
                    }
                ],
            },
        )
    )
    monkeypatch.setattr(ai_triage, "create_http_session", lambda **kw: fake_session)

    with TestClient(app) as client:
        cache.delete(ai_triage.AI_CACHE_KEY)
        resp = client.get("/api/ai/priorities")
        assert resp.status_code == 200
        body = resp.json()
        assert body["llm_active"] is True
        assert body["provider"] == "gemini"
        assert body["model"] == "gemini-helium"
        assert body["priorities"][0]["title"] == "Mitigate EaaS MCP OOM risk (96.5% memory)"

        called_url, req_kwargs = fake_session.calls[0]
        assert called_url.endswith("/interactions")
        assert req_kwargs["json"]["model"] == "gemini-helium"
        assert req_kwargs["json"]["response_format"]["mime_type"] == "application/json"


def test_openai_compatible_provider_and_graceful_fallback(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_BASE_URL", "http://ollama.internal:11434/v1")
    monkeypatch.setenv("LLM_MODEL", "llama3.2")
    config.get_settings.cache_clear()

    llm_payload = {
        "overall_posture": "degraded",
        "executive_summary": "Bitbucket pod memory elevated at 84%.",
        "priorities": [
            {
                "rank": 1,
                "priority": "P1",
                "title": "Review Bitbucket MCP memory growth",
                "tool": "bitbucket",
                "category": "infrastructure",
                "sources": ["OpenShift Metrics"],
                "impact_summary": "Serving active repository operations.",
                "recommended_action": "Check cache eviction policy.",
                "evidence": ["memory_pct=84.0%"],
                "target_tab": "mcp",
            }
        ],
    }
    fenced_json = "```json\n" + json.dumps(llm_payload) + "\n```"
    ok_session = _FakeSession(
        _FakeResponse(200, {"choices": [{"message": {"content": fenced_json}}]})
    )
    monkeypatch.setattr(ai_triage, "create_http_session", lambda **kw: ok_session)

    with TestClient(app) as client:
        cache.delete(ai_triage.AI_CACHE_KEY)
        resp = client.get("/api/ai/priorities")
        assert resp.status_code == 200
        assert resp.json()["llm_active"] is True
        assert resp.json()["provider"] == "openai_compatible"
        assert resp.json()["model"] == "llama3.2"

        # Now simulate upstream LLM 503 outage -> must gracefully degrade to SRE heuristic engine
        failing_session = _FakeSession(_FakeResponse(503, {}))
        monkeypatch.setattr(ai_triage, "create_http_session", lambda **kw: failing_session)

        refresh_resp = client.post("/api/ai/priorities/refresh")
        assert refresh_resp.status_code == 200
        fallback_data = refresh_resp.json()
        assert fallback_data["llm_active"] is False
        assert fallback_data["provider"] == "openai_compatible_fallback"
        assert len(fallback_data["priorities"]) >= 2

        # Immediate second refresh hits 10s rate-limit guard (HTTP 429)
        throttled = client.post("/api/ai/priorities/refresh")
        assert throttled.status_code == 429


def test_ops_ai_chat_ticket_lookup_and_cross_system_qa():
    with TestClient(app) as client:
        # 1. Exact Jira ticket lookup
        t_resp = client.post("/api/ai/chat", json={"question": "Tell me about EAAS-1402"})
        assert t_resp.status_code == 200
        t_body = t_resp.json()
        assert "EAAS-1402" in t_body["answer"]
        assert "EAAS-1402" in t_body["citations"]
        assert t_body["suggested_tab"] == "jira-eaas"

        # 2. Service-specific correlation question
        b_resp = client.post("/api/ai/chat", json={"question": "Why is bitbucket degraded right now?"})
        assert b_resp.status_code == 200
        b_body = b_resp.json()
        assert "BITBUCKET" in b_body["answer"]
        assert "DEVOPS-1289" in b_body["citations"]

        # 3. Ownership question
        o_resp = client.post("/api/ai/chat", json={"question": "Who owns the critical open incidents?"})
        assert o_resp.status_code == 200
        assert "EAAS-1402" in o_resp.json()["citations"]
