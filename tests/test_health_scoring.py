"""Unit tests for Kubernetes resource unit parsing and rate-aware pod health scoring."""
from app.routers.mcp_router import _health_status, _parse_cpu, _parse_mem


def test_parse_cpu_units():
    assert _parse_cpu("250m") == 250
    assert _parse_cpu("2") == 2000
    assert _parse_cpu("15000000n") == 15
    assert _parse_cpu("4000u") == 4
    assert _parse_cpu("") is None
    assert _parse_cpu("invalid") is None


def test_parse_memory_units():
    assert _parse_mem("512Mi") == 512
    assert _parse_mem("2Gi") == 2048
    assert _parse_mem("1024Ki") == 1
    assert _parse_mem("") is None
    assert _parse_mem("bogus") is None


def test_rate_aware_health_scoring():
    # Long-lived pod (30 days = 720h) with 6 accumulated restarts (0.2/day) is healthy
    long_lived = {
        "status": "up",
        "restarts": 6,
        "age_hours": 720.0,
        "ready": True,
        "memory_pct": 55.0,
    }
    assert _health_status(long_lived) == "healthy"

    # Rapid crash-loop: 3 restarts in 2 hours (36/day) -> critical
    crash_loop = {
        "status": "up",
        "restarts": 3,
        "age_hours": 2.0,
        "ready": True,
        "memory_pct": 40.0,
    }
    assert _health_status(crash_loop) == "critical"

    # Moderate restart rate: 6 restarts in 24 hours (6/day) -> warning
    moderate_restarts = {
        "status": "up",
        "restarts": 6,
        "age_hours": 24.0,
        "ready": True,
        "memory_pct": 40.0,
    }
    assert _health_status(moderate_restarts) == "warning"

    # Memory saturation thresholds
    high_mem = {"status": "up", "restarts": 0, "age_hours": 100.0, "ready": True, "memory_pct": 85.0}
    assert _health_status(high_mem) == "warning"

    crit_mem = {"status": "up", "restarts": 0, "age_hours": 100.0, "ready": True, "memory_pct": 97.2}
    assert _health_status(crit_mem) == "critical"

    # Readiness & pod phase
    unready = {"status": "up", "restarts": 0, "age_hours": 100.0, "ready": False, "memory_pct": 30.0}
    assert _health_status(unready) == "warning"

    down_pod = {"status": "down", "restarts": 0, "age_hours": 100.0, "ready": False, "memory_pct": 10.0}
    assert _health_status(down_pod) == "critical"
