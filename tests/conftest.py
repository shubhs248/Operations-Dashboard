"""Shared pytest fixtures for isolated, credential-free test execution."""
import pytest

from app import cache, config, database


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Isolate every test from local .env, Redis, PostgreSQL, and filesystem state."""
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("ADMIN_API_KEY", "")
    monkeypatch.setenv("REFRESH_COOLDOWN_SECONDS", "30")
    monkeypatch.setenv("SSL_VERIFY", "true")
    monkeypatch.setenv("CA_BUNDLE_PATH", "")
    monkeypatch.setenv("ALERT_ENABLED", "true")
    monkeypatch.setenv("ALERT_DEFAULT_TO", "oncall@example.com")
    monkeypatch.setenv("ALERT_OWNERS", "nexus:nexus-owner@example.com")
    monkeypatch.setenv("ALERT_COOLDOWN_HOURS", "6")
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_BASE_URL", "")

    config.get_settings.cache_clear()
    monkeypatch.setattr(database, "_data_dir", str(tmp_path))
    monkeypatch.setattr(database, "_database_url", "")
    monkeypatch.setattr(database, "_pool", None)
    monkeypatch.setattr(cache, "_redis", None)
    cache._fallback_store.clear()

    yield

    cache._fallback_store.clear()
    config.get_settings.cache_clear()
