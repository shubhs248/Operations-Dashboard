"""Tests for ADMIN_API_KEY auth, refresh rate-limiting, TLS verification defaults, and JSON logging."""
import json
import logging

from fastapi.testclient import TestClient

from app import config, http_client
from app.logging_config import JsonLogFormatter
from app.main import app


def test_admin_api_key_and_refresh_rate_limit(monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "super-secret-ops-key")
    monkeypatch.setenv("REFRESH_COOLDOWN_SECONDS", "60")
    config.get_settings.cache_clear()

    with TestClient(app) as client:
        # Unauthenticated refresh rejected with 401
        unauth = client.post("/api/refresh")
        assert unauth.status_code == 401

        # Wrong key rejected with 401
        bad = client.post("/api/refresh", headers={"X-API-Key": "wrong-key"})
        assert bad.status_code == 401

        # Valid X-API-Key succeeds
        ok = client.post("/api/refresh", headers={"X-API-Key": "super-secret-ops-key"})
        assert ok.status_code == 200
        assert ok.json()["success"] is True

        # Immediate second refresh hits 429 rate-limit cooldown
        throttled = client.post("/api/refresh", headers={"Authorization": "Bearer super-secret-ops-key"})
        assert throttled.status_code == 429


def test_ssl_verify_defaults_to_true_and_respects_ca_bundle(monkeypatch):
    config.get_settings.cache_clear()
    assert http_client.get_ssl_verify() is True

    monkeypatch.setenv("CA_BUNDLE_PATH", "/etc/ssl/certs/internal-ca.pem")
    config.get_settings.cache_clear()
    assert http_client.get_ssl_verify() == "/etc/ssl/certs/internal-ca.pem"


def test_json_log_formatter_emits_structured_single_line_json():
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="app.scheduler",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Collected %d MCP pods",
        args=(6,),
        exc_info=None,
    )
    rendered = formatter.format(record)
    assert "\n" not in rendered
    parsed = json.loads(rendered)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.scheduler"
    assert parsed["message"] == "Collected 6 MCP pods"
    assert "timestamp" in parsed
