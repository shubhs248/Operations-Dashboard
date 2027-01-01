"""Unit tests for OpenShift MCP pod log parsing, protocol filtering, and trace correlation."""
import base64

from app.collectors.ocp_mcp_collector import _parse_logs


def test_parse_stats_lines_filters_protocol_and_deduplicates_traces():
    sample_logs = "\n".join([
        "'2026-07-04 10:05:10' - mcp - INFO - trace_id=aaa111 - Recording MCP stats for Alice - App: nexus Function: tools/list",
        "'2026-07-04 10:05:12' - mcp - INFO - trace_id=bbb222 - Recording MCP stats for Alice - App: nexus Function: search_artifacts",
        # Duplicate trace_id should not double-count
        "'2026-07-04 10:05:12' - mcp - INFO - trace_id=bbb222 - Recording MCP stats for Alice - App: nexus Function: search_artifacts",
        "'2026-07-04 11:15:00' - mcp - INFO - trace_id=ccc333 - Recording MCP stats for Bob - App: nexus Function: list_repositories",
    ])

    parsed = _parse_logs(sample_logs, tool="nexus", hourly=False)
    assert parsed["total_calls"] == 2
    assert parsed["user_call_count"]["alice"] == 1
    assert parsed["user_call_count"]["bob"] == 1
    assert parsed["functions_count"]["search_artifacts"] == 1
    assert parsed["functions_count"]["list_repositories"] == 1
    assert "tools/list" not in parsed["functions_count"]


def test_correlates_unknown_user_via_trace_id_and_basic_auth():
    basic_token = base64.b64encode(b"carol:api-secret").decode("ascii")
    sample_logs = "\n".join([
        f"'2026-07-04 12:00:01' INFO [auth] trace_id=deadbeef1234 - Authorization: Basic {basic_token}",
        "'2026-07-04 12:00:02' INFO [mcp] trace_id=deadbeef1234 - Recording MCP stats for _unknown - App: jenkins Function: jenkins_builds",
    ])

    parsed = _parse_logs(sample_logs, tool="jenkins", hourly=True)
    assert parsed["total_calls"] == 1
    assert parsed["user_call_count"]["carol"] == 1
    assert parsed["functions_count"]["jenkins_builds"] == 1
