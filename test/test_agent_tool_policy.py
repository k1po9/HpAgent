from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool
from support.tool_config import declare_mcp, default_config, install_policy, write_config

from application.tool_policy import (
    ToolPolicyError,
    agent_role,
    harness_tool_names,
    load_tool_policy,
    tool_policy,
)
from sandbox.sandbox_manager import SandboxManager


@pytest.fixture
def configuration():
    return default_config()


def load(configuration, tmp_path):
    return load_tool_policy(write_config(tmp_path / "config", configuration))


def test_default_roles_preserve_coordinator_boundaries():
    policy = tool_policy()
    assert policy.allows("main", "accept_work")
    assert not policy.allows("worker", "accept_work")
    assert policy.allows("worker", "delegate_work")
    assert not policy.allows("main", "delegate_work")
    assert policy.allows("worker", "capability__text__v1")
    assert not policy.allows("main", "capability__text__v1")
    assert policy.allows("subagent", "read_file")
    assert not policy.allows("subagent", "web_search")
    assert not policy.allows("subagent", "result__save")
    assert not policy.allows("main", "skill__pdf_processing")
    assert not policy.skills.enabled
    assert policy.mcp.enabled and all(server.enabled for server in policy.servers.values())
    assert set(policy.mcp.tools) == set(policy.groups["mcp"].tools)
    assert not policy.allows("main", "fs_read", "mcp")
    for role in ("research", "html", "planning", "evaluation", "tool_summary", "memory_rewrite"):
        assert not any(policy.allows(role, name) for name in harness_tool_names())


@pytest.mark.parametrize("change", [
    lambda cfg: cfg["native"].update(schema_version=1),
    lambda cfg: cfg["rules"].update(typo=True),
    lambda cfg: cfg["rules"]["roles"]["worker"]["groups"].append("typo"),
    lambda cfg: cfg["native"]["tools"].update(typo={"enabled": True}),
    lambda cfg: cfg["rules"]["groups"]["web"].update(exposure="semantic"),
    lambda cfg: cfg["rules"]["groups"]["mcp"]["tools"].append("read_file"),
    lambda cfg: cfg["rules"]["groups"]["code_read"]["tools"].append("fs_read"),
    lambda cfg: cfg["rules"]["groups"]["code_read"]["tools"].append("missing_tool"),
    lambda cfg: cfg["rules"]["groups"]["code_read"]["tools"].remove("fs_read"),
    lambda cfg: cfg["rules"]["groups"].pop("code_read"),
    lambda cfg: cfg["native"]["tools"].pop("respond_directly"),
    lambda cfg: cfg["rules"]["roles"]["subagent"].update(grant="configured"),
    lambda cfg: cfg["rules"]["roles"]["research"].update(groups=["web"]),
    lambda cfg: cfg["rules"]["roles"].pop("main"),
    lambda cfg: cfg["rules"]["roles"].update(unknown=cfg["rules"]["roles"]["main"]),
    lambda cfg: cfg["rules"]["roles"]["worker"]["groups"].append("work_management"),
    lambda cfg: cfg["rules"]["roles"]["main"]["groups"].append("delegation"),
    lambda cfg: cfg["rules"]["roles"]["subagent"]["groups"].append("web"),
    lambda cfg: cfg["native"]["tools"]["fs_read"].update(enabled="false"),
    lambda cfg: cfg["mcp"].update(enabled="false"),
    lambda cfg: cfg["mcp"]["tools"]["mcp__example__lookup"].update(side_effect_class="guessed_write"),
    lambda cfg: cfg["mcp"]["tools"]["mcp__example__lookup"].update(enabled=1),
    lambda cfg: cfg["skills"].update(enabled="false"),
    lambda cfg: cfg["skills"]["skills"]["skill__pdf_processing"].update(enabled="false"),
    lambda cfg: cfg["servers"]["servers"]["example"].update(enabled=0),
    lambda cfg: cfg["mcp"]["tools"]["mcp__example__lookup"].update(server="unknown"),
    lambda cfg: cfg["skills"]["skills"]["skill__pdf_processing"].update(path="other/SKILL.md"),
    lambda cfg: cfg["skills"]["skills"]["skill__pdf_processing"].update(path="../pdf-processing/SKILL.md"),
    lambda cfg: cfg["mcp"]["tools"].update(fs_read=next(iter(cfg["mcp"]["tools"].values()))),
    lambda cfg: cfg["mcp"]["tools"].update(skill__pdf_processing=next(iter(cfg["mcp"]["tools"].values()))),
])
def test_configuration_errors_do_not_silently_grant_tools(configuration, tmp_path, change):
    configuration["servers"]["servers"]["example"] = {"enabled": False, "url": "https://example.invalid"}
    declare_mcp(configuration, "mcp__example__lookup", side_effect_class="read_only")
    change(configuration)
    with pytest.raises(ValueError):
        load(configuration, tmp_path)


@pytest.mark.parametrize("source,execution,expected", [
    ("chat", "root", "main"), ("work", "root", "worker"),
    ("work", "subagent", "subagent"),
])
def test_role_comes_from_execution_identity(source, execution, expected):
    assert agent_role(source, execution) == expected


def test_unknown_execution_role_is_denied():
    with pytest.raises(ToolPolicyError):
        agent_role("work", "capability")


async def test_removing_group_prevents_selection_and_execution(configuration, tmp_path, monkeypatch):
    from sandbox import sandbox_manager

    configuration["rules"]["roles"]["main"]["groups"].remove("code_write")
    policy = load(configuration, tmp_path)
    monkeypatch.setattr(sandbox_manager, "tool_policy", lambda: policy)
    manager = SandboxManager(nsjail_enabled=False)
    sandbox_id = manager.create_execution_sandbox("resource", str(tmp_path), session_context={"source_kind": "chat"})
    try:
        sandbox = manager.get_sandbox_for_execution("resource")
        selection = await sandbox.select_tools("write a file", top_k=12)
        manifests, audit = selection.tool_schemas, selection.audit
        assert "fs_write" not in audit["tools"]
        assert all(tool["function"]["name"] != "fs_write" for tool in manifests)
        result, _ = await sandbox.execute("fs_write", {"path": "should-not-exist", "content": "data"})
        assert not result.success
        assert not (tmp_path / "should-not-exist").exists()
        assert sandbox.get_tool_category("fs_write") is None
        assert sandbox.get_tool_category("fs_read") == "native"
    finally:
        manager.destroy_sandbox(sandbox_id)
        manager.close()


@pytest.mark.parametrize("source,role", [("chat", "root"), ("work", "root"), ("work", "subagent")])
async def test_disabled_tools_are_absent_from_catalog_and_execution(configuration, tmp_path, monkeypatch, source, role):
    from application import tool_policy as policy_module
    from bootstrap.worker_dependencies import build_tool_catalog
    from sandbox import sandbox_manager

    for name in ("fs_read", "fs_write"):
        configuration["native"]["tools"][name]["enabled"] = False
    policy = load(configuration, tmp_path)
    monkeypatch.setattr(policy_module, "tool_policy", lambda: policy)
    monkeypatch.setattr(sandbox_manager, "tool_policy", lambda: policy)
    definitions = {item["name"] for item in build_tool_catalog(work_commands=object()).snapshot()}
    assert {"fs_read", "fs_write"}.isdisjoint(definitions)
    assert "Glob" in definitions
    manager = SandboxManager(nsjail_enabled=False)
    try:
        manager.create_execution_sandbox("resource", str(tmp_path), session_context={
            "source_kind": source, "execution_role": role,
            "parent_tool_names": ["fs_read", "fs_write", "Glob"],
        })
        sandbox = manager.get_sandbox_for_execution("resource")
        registered = {tool["function"]["name"] for tool in await sandbox.list_tools()}
        selected = await sandbox.select_tools("", top_k=12)
        assert {"fs_read", "fs_write"}.isdisjoint(registered)
        assert {"fs_read", "fs_write"}.isdisjoint(selected.audit["tools"])
        assert "Glob" in registered
        result, _ = await sandbox.execute("fs_write", {"path": "denied.txt", "content": "denied"})
        assert not result.success
        assert not (tmp_path / "denied.txt").exists()
        assert policy.group_for("fs_read", "mcp") is None
    finally:
        manager.close()


def test_disabled_response_cannot_create_a_manual_response(configuration, tmp_path, monkeypatch):
    from application import tool_policy as policy_module
    from application.main_response import execute_response

    configuration["native"]["tools"]["respond_directly"]["enabled"] = False
    policy = load(configuration, tmp_path)
    monkeypatch.setattr(policy_module, "tool_policy", lambda: policy)
    store = SimpleNamespace(begin_operation=lambda *_: None)
    request = SimpleNamespace(operation_id="manual", run_id="test-run")
    with pytest.raises(ToolPolicyError, match="respond_directly"):
        execute_response(store, request, {})


@pytest.mark.parametrize("name", ["capability__html__v1", "capability__research__v1"])
def test_fixed_parent_admission_cannot_bypass_global_switch(configuration, tmp_path, name):
    from agent_activities.composition import compose_capabilities
    from workspace.resources import ResourceDenied

    configuration["native"]["tools"][name]["enabled"] = False
    activities = compose_capabilities(None, services=frozenset({"research", "html"}))
    activities.tool_policy = load(configuration, tmp_path)
    binding = activities.bindings[name]
    definition = activities.facts.registry.get(binding.key, binding.contract_version)

    def execute(sql, *args):
        if "pg_advisory_xact_lock" in sql:
            return None
        assert "SELECT 1 FROM capability_invocations" in sql
        return SimpleNamespace(fetchone=lambda: None)

    with pytest.raises(ResourceDenied, match=name):
        activities.admit_in_uow(SimpleNamespace(execute=execute), {"source_kind": "chat"}, {}, definition, "new")


def test_generated_matrix_tracks_policy_and_runtime_conditions(configuration, tmp_path, monkeypatch, capsys):
    import runpy

    from application import tool_policy as policy_module

    configuration["native"]["tools"]["web_search"]["enabled"] = False
    configuration["rules"]["roles"]["main"]["groups"].remove("code_write")
    policy = load(configuration, tmp_path)
    monkeypatch.setattr(policy_module, "tool_policy", lambda: policy)
    script = Path(__file__).resolve().parents[1] / "scripts" / "check" / "tool-permission-matrix.py"
    runpy.run_path(str(script), run_name="__main__")
    result = capsys.readouterr().out
    assert "| `web_search` | web | 已关闭 | 已关闭 | 已关闭 | 已关闭 |" in result
    assert "| `fs_write` | code_write | 未授权 | 未授权 | 条件允许 | 未授权 |" in result
    assert "| `read_file` | file_read | 条件允许 | 渠道限制 | 条件允许 | 需父级授权 |" in result


async def test_child_registration_intersects_parent_manifest_and_read_only_metadata(tmp_path, monkeypatch, configuration):
    configuration["mcp"]["enabled"] = True
    configuration["servers"]["servers"]["example"] = {"enabled": True, "url": "https://example.invalid"}
    declare_mcp(configuration, "mcp__read", side_effect_class="read_only")
    declare_mcp(configuration, "mcp__write", remote="write", side_effect_class="idempotent_write")
    install_policy(tmp_path, monkeypatch, configuration)
    def remote_read():
        return "read"

    def remote_write():
        return "write"

    read = StructuredTool.from_function(remote_read, name="mcp__read", description="读取资料", metadata={"side_effect_class": "read_only"})
    write = StructuredTool.from_function(remote_write, name="mcp__write", description="写入资料", metadata={"side_effect_class": "idempotent_write"})
    manager = SandboxManager(nsjail_enabled=False, mcp_manager=SimpleNamespace(get_cached_tools=lambda: [read, write], is_tool_available=lambda _: True))
    sandbox_id = manager.create_execution_sandbox("child", str(tmp_path), session_context={
        "source_kind": "work", "execution_role": "subagent",
        "parent_tool_names": ["fs_read", "mcp__read", "mcp__write", "Bash"],
    })
    try:
        sandbox = manager.get_sandbox_for_execution("child")
        audit = (await sandbox.select_tools("read", top_k=12)).audit
        assert set(audit["tools"]) == {"fs_read", "mcp__read"}
        for name in ("Glob", "mcp__write", "Bash"):
            assert sandbox.get_tool_category(name) is None
    finally:
        manager.destroy_sandbox(sandbox_id)
        manager.close()


@pytest.mark.parametrize("exposure", ["always", "semantic"])
async def test_configured_exposure_changes_actual_selection(configuration, tmp_path, monkeypatch, exposure):
    from sandbox import sandbox_manager

    configuration["rules"]["groups"]["code_read"]["exposure"] = exposure
    policy = load(configuration, tmp_path)
    monkeypatch.setattr(sandbox_manager, "tool_policy", lambda: policy)
    manager = SandboxManager(nsjail_enabled=False)
    sandbox_id = manager.create_execution_sandbox("root", str(tmp_path))
    try:
        sandbox = manager.get_sandbox_for_execution("root")
        audit = (await sandbox.select_tools("", top_k=12)).audit
        reads = {"Glob", "Grep", "fs_read"}
        if exposure == "always":
            assert set(audit["always_candidates"]) == reads
        else:
            assert not audit["always_candidates"]
            assert reads <= {candidate["tool"] for candidate in audit["semantic_candidates"]}
    finally:
        manager.destroy_sandbox(sandbox_id)
        manager.close()


def test_missing_file_and_invalid_yaml_fail_explicitly(tmp_path, configuration):
    with pytest.raises(ToolPolicyError, match="native.yaml"):
        load_tool_policy(tmp_path)
    config_dir = write_config(tmp_path / "config", configuration)
    (config_dir / "tools/rules.yaml").write_text("groups: [", encoding="utf-8")
    with pytest.raises(ToolPolicyError, match="rules.yaml"):
        load_tool_policy(config_dir)


def test_duplicate_yaml_keys_are_rejected(tmp_path, configuration):
    config_dir = write_config(tmp_path / "config", configuration)
    (config_dir / "tools/native.yaml").write_text("tools:\n  fs_read: {}\n  fs_read: {}\n", encoding="utf-8")
    with pytest.raises(ToolPolicyError, match="duplicate YAML key"):
        load_tool_policy(config_dir)


def test_special_tool_catalog_tracks_production_registration():
    from agent_activities.composition import compose_capabilities
    from agent_activities.web_tools import NAMES
    from agent_workflows.delegation_contracts import DELEGATE_TOOL
    from application.main_response import RESPOND

    capabilities = compose_capabilities(None, services=frozenset({"research", "html", "text"}))
    names = {tool["function"]["name"] for tool in capabilities.discover("work")}
    assert names | NAMES | {DELEGATE_TOOL, RESPOND} == harness_tool_names()


def test_capability_discovery_applies_role_configuration_and_service_availability(configuration, tmp_path):
    from agent_activities.capabilities import CapabilityActivities
    from agent_activities.composition import compose_capabilities

    for group in ("research", "html", "results"):
        configuration["rules"]["roles"]["main"]["groups"].remove(group)
    policy = load(configuration, tmp_path)
    registered = compose_capabilities(None, services=frozenset({"research", "html", "text"}))
    capabilities = CapabilityActivities(None, registered.facts, tuple(registered.bindings.values()), policy=policy)
    assert capabilities.discover("chat") == []
    assert "capability__research__v1" in {tool["function"]["name"] for tool in capabilities.discover("work")}
    unavailable = compose_capabilities(None, services=frozenset())
    assert unavailable.discover("work") == []


@pytest.mark.parametrize("directory", ["src", ""])
def test_policy_path_supports_checkout_and_flat_worker_layout(configuration, tmp_path, monkeypatch, directory):
    from application import tool_policy as module

    write_config(tmp_path / "config", configuration)
    monkeypatch.setattr(module, "__file__", str(tmp_path / directory / "application" / "tool_policy.py"))
    module.tool_policy.cache_clear()
    try:
        assert module.tool_policy().allows("main", "web_search")
    finally:
        module.tool_policy.cache_clear()
