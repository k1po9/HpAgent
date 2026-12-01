from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts/check/mcp-health.py"
SPEC = importlib.util.spec_from_file_location("check_mcp_health", SCRIPT_PATH)
assert SPEC and SPEC.loader
health = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = health
SPEC.loader.exec_module(health)


def test_tool_security_annotations_are_conservative():
    read_only = health.annotate_tool("search", "mcp__search", health.McpTool(
        enabled=True, server="demo", remote_name="search", side_effect_class="read_only",
    ))
    unconfigured = health.annotate_tool("surprise")

    assert read_only.risk == "low"
    assert read_only.side_effect_class == "read_only"
    assert unconfigured.risk == "unreviewed"
    assert unconfigured.side_effect_class == "unknown"
    assert unconfigured.configured is False


def test_remote_cleartext_endpoint_is_flagged():
    label, warnings = health.endpoint_security({"url": "http://example.test/mcp"})

    assert label == "insecure_cleartext"
    assert warnings


def test_load_config_tracks_missing_environment_variables(tmp_path, monkeypatch):
    from support.tool_config import default_config, write_config

    monkeypatch.delenv("MCP_HEALTH_TEST_TOKEN", raising=False)
    config = default_config()
    config["servers"]["servers"]["demo"] = {
        "enabled": True, "url": "https://example.test/mcp",
        "headers": {"Authorization": "Bearer ${MCP_HEALTH_TEST_TOKEN}"},
    }
    policy = health.load_tool_policy(write_config(tmp_path / "config", config))

    loaded, missing = health.expand_server_environment(policy.servers["demo"])

    assert loaded["headers"]["Authorization"] == "Bearer "
    assert missing == {"MCP_HEALTH_TEST_TOKEN"}


async def test_probe_honors_global_switch_without_connecting(tmp_path, monkeypatch):
    from support.tool_config import default_config, write_config

    config = default_config()
    config["servers"]["servers"]["example"] = {"enabled": True, "url": "https://example.invalid"}
    policy = health.load_tool_policy(write_config(tmp_path / "config", config))

    def fail(*args):
        raise AssertionError("disabled MCP must not open a connection")

    monkeypatch.setattr(health, "build_mcp_session", fail)
    report = await health.probe_server("example", policy, 1.0)
    assert not report.enabled
    assert report.error == "MCP disabled globally"
