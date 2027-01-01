"""Unit tests for persistent alert cooldowns, owner routing, resolve notices, and monotonic DB upserts."""
from app import alerting, cache, database


def test_alert_owner_routing_persistent_cooldown_and_resolve_email(monkeypatch):
    sent_messages = []

    class DummySMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def sendmail(self, sender, recipients, raw_msg):
            sent_messages.append((sender, recipients, raw_msg))

    monkeypatch.setattr(alerting.smtplib, "SMTP", DummySMTP)

    unhealthy_fleet = [
        {"name": "nexus-mcp-1", "tool": "nexus", "health": "critical", "restarts": 12, "ready": False, "age": "2h"},
        {"name": "jenkins-mcp-1", "tool": "jenkins", "health": "healthy", "restarts": 0, "ready": True, "age": "10d"},
    ]

    # 1. Initial incident fires 1 CRITICAL email routed to nexus-owner@example.com
    alerting.check_and_alert(unhealthy_fleet)
    assert len(sent_messages) == 1
    assert sent_messages[0][1] == ["nexus-owner@example.com"]
    assert "CRITICAL: NEXUS MCP" in sent_messages[0][2]

    # 2. Simulate container restart by wiping in-memory cache; persisted DB/JSON cooldown still suppresses spam
    cache._fallback_store.clear()
    alerting.check_and_alert(unhealthy_fleet)
    assert len(sent_messages) == 1

    # 3. Fleet recovers -> sends 1 RESOLVED email and clears active cooldown
    healthy_fleet = [
        {"name": "nexus-mcp-1", "tool": "nexus", "health": "healthy", "restarts": 12, "ready": True, "age": "3h"},
        {"name": "jenkins-mcp-1", "tool": "jenkins", "health": "healthy", "restarts": 0, "ready": True, "age": "10d"},
    ]
    alerting.check_resolved(healthy_fleet)
    assert len(sent_messages) == 2
    assert "RESOLVED (CRITICAL): NEXUS" in sent_messages[1][2]

    # 4. Subsequent new incident fires immediately now that previous incident resolved
    alerting.check_and_alert(unhealthy_fleet)
    assert len(sent_messages) == 3


def test_monotonic_greatest_mcp_usage_persistence():
    # First snapshot before pod restart saw 42 calls
    database.save_mcp_usage([
        {"date": "2099-01-01", "username": "alice", "function_name": "search_artifacts", "tool_name": "nexus", "call_count": 42}
    ])
    # Pod restarts and fresh log buffer only has 7 calls -> stored count must stay 42
    database.save_mcp_usage([
        {"date": "2099-01-01", "username": "alice", "function_name": "search_artifacts", "tool_name": "nexus", "call_count": 7}
    ])
    rows = database.get_mcp_usage(days=3)
    matching = [r for r in rows if r["date"] == "2099-01-01" and r["username"] == "alice"]
    assert len(matching) == 1
    assert matching[0]["call_count"] == 42

    # Higher count (55) updates normally
    database.save_mcp_usage([
        {"date": "2099-01-01", "username": "alice", "function_name": "search_artifacts", "tool_name": "nexus", "call_count": 55}
    ])
    rows = database.get_mcp_usage(days=3)
    matching = [r for r in rows if r["date"] == "2099-01-01" and r["username"] == "alice"]
    assert matching[0]["call_count"] == 55
