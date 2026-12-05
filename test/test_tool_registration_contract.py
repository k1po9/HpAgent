"""Ordinary tool registration owns metadata independently of sandbox wiring."""

from contextlib import AsyncExitStack
from uuid import uuid4

import pytest
from langchain_core.tools import StructuredTool
from support.tool_config import declare_mcp, declare_skill, default_config, install_policy

from sandbox.tools.adapters.mcp import CachedTool, MCPToolManager
from sandbox.tools.local import LOCAL_TOOL_FACTORIES
from sandbox.tools.registry import ToolRegistry
from sandbox.tools.routing.models import ToolRoutingSpec
from sandbox.tools.types import ToolResult
from workspace.file_scope import RunFileScope


@pytest.fixture
async def resource_stack():
    async with AsyncExitStack() as stack:
        yield stack


async def test_fs_read_uses_registration_discovery_schema_and_action_result(tmp_path):
    from actions.contracts import ActionRequest
    from actions.runtime import ActionRuntime
    from sandbox.sandbox_manager import SandboxManager

    (tmp_path / 'source.txt').write_text('bounded source\nsecond line', encoding='utf-8')
    manager = SandboxManager(nsjail_enabled=False)
    sandbox_id = manager.create_execution_sandbox('tool-test', str(tmp_path))
    runtime = ActionRuntime(sandbox_manager=manager)
    try:
        tools = await runtime.select_tools(resource_key='tool-test', execution_id='root',
                                           user_content='Read source.txt')
        schema = next(t['function']['parameters'] for t in tools.tool_schemas if t['function']['name'] == 'fs_read')
        assert schema['properties']['path']['type'] == 'string'
        assert runtime.side_effect_class('tool-test', 'fs_read') == 'read_only'
        assert runtime.budget_reservation('tool-test', 'fs_read') == {'tool_calls': 1}
        result = await runtime.execute_request(
            ActionRequest('read', 'fs_read', {'path': 'source.txt', 'limit': 1}),
            resource_key='tool-test', execution_id='root', idempotency_key='stable-read',
        )
        assert result.success and '1\tbounded source' in result.output
        assert 'second line' not in result.output
        invalid = await runtime.execute_request(
            ActionRequest('bad', 'fs_read', {'path': 'source.txt', 'limit': 2001}),
            resource_key='tool-test', execution_id='root',
        )
        assert not invalid.success
    finally:
        manager.destroy_sandbox(sandbox_id)
        manager.close()


@pytest.mark.parametrize('name,effect', [
    ('fs_read', 'read_only'), ('Glob', 'read_only'), ('Grep', 'read_only'),
    ('fs_write', 'idempotent_write'), ('fs_edit', 'non_idempotent_write'),
    ('Bash', 'non_idempotent_write'),
])
def test_local_factory_declares_its_effect_without_manager_patch(tmp_path, name, effect):
    tool = LOCAL_TOOL_FACTORIES[name](str(tmp_path))
    assert tool.metadata['side_effect_class'] == effect


@pytest.mark.parametrize('name', ['capability__html__v1', 'result__save'])
@pytest.mark.parametrize('category', ['native', 'mcp', 'skill'])
def test_ordinary_registry_cannot_shadow_harness_protocol(name, category):
    tool = StructuredTool.from_function(lambda: 'unexpected', name=name, description='test')
    with pytest.raises(ValueError, match='reserved'):
        ToolRegistry().register(tool, category=category, routing=ToolRoutingSpec('test.shadow'))


def test_all_native_contracts_have_real_factories_and_valid_schemas(tmp_path, monkeypatch):
    from uuid import uuid4

    from jsonschema import Draft202012Validator

    from application.main_agent import create_main_work_tools
    from sandbox.tools.local.file_analysis import create_file_analysis_tools
    from sandbox.tools.local.file_read import create_file_read_tools
    from sandbox.tools.local.file_write import create_file_write_tools
    from sandbox.tools.local.run_candidates import create_run_candidate_tools
    from sandbox.tools.routing.contracts import NATIVE_ROUTING_SPECS, routing_for

    monkeypatch.delenv('FILE_DIRECT_READ_MAX_BYTES', raising=False)
    # Creating real tool wrappers invokes no command, file operation or service.
    context = {key: str(uuid4()) for key in ('account_id', 'conversation_id', 'trigger_message_id')}
    tools = [factory(str(tmp_path)) for factory in LOCAL_TOOL_FACTORIES.values()]
    tools += create_main_work_tools(context, object())
    tools += create_run_candidate_tools(lambda: None) + create_file_analysis_tools(lambda: None)
    tools += create_file_read_tools(lambda: None)
    tools += create_file_write_tools(lambda: None, object(), object())
    assert len({tool.name for tool in tools}) == len(tools)
    assert {tool.name for tool in tools} == set(NATIVE_ROUTING_SPECS)
    from dataclasses import asdict

    from bootstrap.worker_dependencies import build_tool_catalog

    definitions = {item['name']: item for item in build_tool_catalog(work_commands=object()).snapshot()}
    registry = ToolRegistry()
    for tool in tools:
        definition = definitions[tool.name]
        assert definition['description'] == tool.description
        assert definition['metadata'] == tool.metadata
        expected_routing = {key: sorted(value) if isinstance(value, frozenset) else value
                            for key, value in asdict(routing_for(tool, 'native')).items()}
        assert definition['routing'] == expected_routing
        schema = tool.args_schema if isinstance(tool.args_schema, dict) else tool.args_schema.model_json_schema()
        assert definition['parameters'] == schema
        Draft202012Validator.check_schema(schema)
        registry.register(tool, routing=routing_for(tool, 'native'))


@pytest.mark.parametrize('skill_type', ['pipeline', None, 'unknown'])
def test_current_skill_builder_rejects_non_instruction_without_executing(skill_type):
    from sandbox.tools.skills.engine import build_skill_tool_from_definition

    definition = {'name': 'unsafe', 'pipeline': {'steps': [{'id': 'write', 'tool': 'Bash'}]}}
    if skill_type is not None:
        definition['type'] = skill_type
    with pytest.raises(ValueError, match='instruction'):
        build_skill_tool_from_definition(definition, ToolRegistry())


@pytest.mark.parametrize('pipeline', [
    {'steps': [{'id': 'write', 'tool': 'Bash'}]}, {'steps': []}, None,
])
async def test_worker_loads_only_instruction_skills(resource_stack, tmp_path, pipeline, caplog, monkeypatch):
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig
    from sandbox.tools.skills.engine import build_skill_tool_from_definition

    (tmp_path / 'pipeline.yaml').write_text('name: pipeline\npipeline:\n  steps: []\n')
    (tmp_path / 'yaml_advice.yaml').write_text(
        'name: yaml_advice\ntype: instruction\ndescription: advice\nbody: YAML guidance\n')
    folder = tmp_path / 'markdown-advice'
    folder.mkdir()
    (folder / 'SKILL.md').write_text('---\nname: markdown-advice\ndescription: advice\n---\nMD guidance\n')
    import yaml

    unsafe = tmp_path / 'markdown-pipeline'
    unsafe.mkdir()
    (unsafe / 'SKILL.md').write_text('---\n' + yaml.safe_dump({
        'name': 'markdown-pipeline', 'description': 'unsafe', 'pipeline': pipeline,
    }) + '---\nunsafe guidance\n')
    config = AppConfig()
    config.models.tool_rag.enabled = False
    configured = default_config()
    configured["skills"].update(enabled=True, root=".")
    declare_skill(configured, "skill__yaml_advice", "yaml_advice.yaml")
    declare_skill(configured, "skill__markdown_advice", "markdown-advice/SKILL.md")
    declare_skill(configured, "skill__pipeline", "pipeline.yaml")
    declare_skill(configured, "skill__markdown_pipeline", "markdown-pipeline/SKILL.md")
    declare_skill(configured, "skill__missing_disabled", "missing_disabled.yaml", enabled=False)
    install_policy(tmp_path, monkeypatch, configured)
    _, definitions, _ = await setup_tools(config, resource_stack=resource_stack)
    assert {d['tool_id'] for d in definitions} == {'skill__yaml_advice', 'skill__markdown_advice'}
    assert 'Skipping non-instruction skill' in caplog.text
    for definition in definitions:
        result = await build_skill_tool_from_definition(definition, ToolRegistry()).ainvoke({})
        assert result.success
        assert 'guidance' in result.output


async def test_manager_registers_instruction_and_never_dispatches_pipeline(tmp_path, monkeypatch):
    from sandbox.sandbox_manager import SandboxManager

    configured = default_config()
    configured["skills"]["enabled"] = True
    declare_skill(configured, "skill__advice", "advice.yaml")
    install_policy(tmp_path, monkeypatch, configured)
    manager = SandboxManager(nsjail_enabled=False, native_tools_enabled=False, skill_definitions=[
        {'name': 'unsafe', 'type': 'pipeline', 'pipeline': {'steps': []}},
        {'name': 'legacy_pipeline', 'pipeline': {'steps': []}},
        {'name': 'advice', 'tool_id': 'skill__advice', 'type': 'instruction', 'description': 'advice', 'body': 'safe guidance'},
    ])
    try:
        sandbox_id = manager.create_execution_sandbox('skills', str(tmp_path))
        sandbox = manager.get_sandbox(sandbox_id)
        registry = sandbox._registry
        assert registry.get('unsafe') is None
        assert registry.get('legacy_pipeline') is None
        denied = await registry.execute('unsafe', {})
        assert not denied.success
        result = await registry.execute('skill__advice', {})
        assert result.success and result.output == 'safe guidance'
    finally:
        manager.close()


def test_catalog_projects_real_factories_without_io_or_runtime_bindings(tmp_path, monkeypatch):
    import json
    from pathlib import Path

    from bootstrap.worker_dependencies import build_tool_catalog
    from sandbox.tools.routing.contracts import NATIVE_ROUTING_SPECS

    def forbidden(*args, **kwargs):
        raise AssertionError('declaration construction performed I/O')

    # Factories must only construct wrappers; supplied identities never reach declarations.
    with monkeypatch.context() as guard:
        guard.setattr(Path, 'read_text', forbidden)
        guard.setattr(Path, 'write_text', forbidden)
        guard.setattr('subprocess.run', forbidden)
        guard.setattr('socket.socket.connect', forbidden)
        catalog = build_tool_catalog(work_commands=object())
    definitions = catalog.snapshot()
    assert catalog.complete
    assert {d['name'] for d in definitions} == set(NATIVE_ROUTING_SPECS)
    serialized = json.dumps(definitions)
    assert '00000000-0000-0000-0000-000000000000' not in serialized
    assert 'coroutine' not in serialized and 'workspace_path' not in serialized
    read = next(d for d in definitions if d['name'] == 'fs_read')
    real = LOCAL_TOOL_FACTORIES['fs_read'](str(tmp_path))
    assert read['description'] == real.description
    assert read['parameters'] == real.args_schema.model_json_schema()
    assert read['metadata'] == real.metadata
    assert read['routing']['capability'] == 'workspace.read'
    read['parameters'].clear()
    assert next(d for d in catalog.snapshot() if d['name'] == 'fs_read')['parameters']


def test_catalog_rejects_duplicates_and_preserves_incomplete_sources():
    from sandbox.tools.registry import ToolDefinitionCatalog

    tool = LOCAL_TOOL_FACTORIES['fs_read']('/unused')
    catalog = ToolDefinitionCatalog()
    catalog.add(tool, category='native', routing=ToolRoutingSpec('workspace.read'))
    with pytest.raises(ValueError, match='duplicate'):
        catalog.add(tool, category='native', routing=ToolRoutingSpec('workspace.read'))
    catalog.mark_incomplete('mcp')
    assert not catalog.complete
    assert len(catalog.snapshot()) == 1


async def test_execution_lifecycle_never_reconciles_global_index(tmp_path):
    from sandbox.sandbox_manager import SandboxManager

    class Store:
        def sync(self, *args, **kwargs):
            raise AssertionError('Execution must not synchronize the global index')

    from types import SimpleNamespace
    retriever = SimpleNamespace(_store=Store(), _embedding=object())
    manager = SandboxManager(nsjail_enabled=False, retriever=retriever)
    try:
        # Old Manager swallowed sync errors; count actual calls as well.
        calls = []
        retriever._store.sync = lambda *args, **kwargs: calls.append(args)
        for key, context in [('root', {}), ('child', {'execution_role': 'subagent'})]:
            sid = manager.create_execution_sandbox(key, str(tmp_path), session_context=context)
            manager.destroy_sandbox(sid)
        assert calls == []
    finally:
        manager.close()


@pytest.mark.parametrize('case', ['invalid', 'missing', 'wrong_name'])
async def test_enabled_skill_file_errors_are_configuration_errors(resource_stack, tmp_path, monkeypatch, case):
    from application.tool_policy import ToolPolicyError
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig

    if case == 'invalid':
        (tmp_path / 'advice.yaml').write_text('[')
    if case == 'wrong_name':
        (tmp_path / 'advice.yaml').write_text('name: different\ntype: instruction\n')
    configured = default_config()
    configured["skills"].update(enabled=True, root=".")
    declare_skill(configured, "skill__advice", "advice.yaml")
    install_policy(tmp_path, monkeypatch, configured)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    with pytest.raises(ToolPolicyError, match="skills.yaml: skill__advice"):
        await setup_tools(config, resource_stack=resource_stack)


async def test_global_skill_switch_skips_even_enabled_files(resource_stack, tmp_path, monkeypatch):
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig

    configured = default_config()
    declare_skill(configured, "skill__advice", "advice.yaml")
    install_policy(tmp_path, monkeypatch, configured)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    _, definitions, _ = await setup_tools(config, resource_stack=resource_stack)
    assert definitions == []


async def test_enabled_rag_initialization_failure_is_not_silent_disable(resource_stack, tmp_path, monkeypatch):
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig
    from sandbox.tools.routing.models import ToolRetrievalError

    install_policy(tmp_path, monkeypatch, default_config())
    config = AppConfig()
    config.models.tool_rag.enabled = True
    def fail(*args, **kwargs):
        raise OSError('index unavailable')
    monkeypatch.setattr('sandbox.tools.retriever.ToolVectorStore', fail)
    with pytest.raises(ToolRetrievalError):
        await setup_tools(config, resource_stack=resource_stack)


class FakeMcpSession:
    def __init__(self, name, tools=(), *, list_failure=False):
        self.name = name
        self.tools = tools
        self.list_failure = list_failure
        self.is_connected = True
        self.calls = []

    async def list_tools(self):
        if self.list_failure:
            raise OSError("list unavailable")
        schema = {"properties": {"request_id": {"type": "string"}}} if self.name == "second" else {}
        return [CachedTool(name, "Connected lookup", schema, self.name) for name in self.tools]

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return ToolResult(success=True, output='{"content": "remote result"}')

    async def disconnect(self):
        self.is_connected = False


@pytest.mark.parametrize("files_enabled", [False, True])
async def test_web_tool_sources_register_independently(resource_stack, tmp_path, monkeypatch, files_enabled):
    from actions.runtime import ActionRuntime
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig
    from sandbox.sandbox_manager import SandboxManager

    configured = default_config()
    configured["mcp"]["enabled"] = True
    configured["servers"]["servers"]["example"] = {"enabled": True, "url": "https://example.invalid"}
    declare_mcp(configured, "mcp__example__lookup", side_effect_class="read_only")
    declare_mcp(configured, "mcp__example__disabled", remote="disabled", enabled=False)
    configured["skills"].update(enabled=True, root=".")
    (tmp_path / "guidance.yaml").write_text(
        "name: guidance\ntype: instruction\ndescription: Advice\nbody: Read first", encoding="utf-8"
    )
    declare_skill(configured, "skill__guidance", "guidance.yaml")
    declare_skill(configured, "skill__disabled", "disabled.yaml", enabled=False)
    for name in ("fs_write", "inspect_file"):
        configured["native"]["tools"][name]["enabled"] = False
    for group in ("mcp", "skills"):
        configured["rules"]["roles"]["worker"]["groups"].remove(group)
    install_policy(tmp_path, monkeypatch, configured)

    async def connect(self, name, cfg):
        return FakeMcpSession(name, ["lookup", "disabled"])

    monkeypatch.setattr(MCPToolManager, "_connect_one", connect)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    mcp, skills, retriever = await setup_tools(config, resource_stack=resource_stack)
    manager = SandboxManager(
        mcp_manager=mcp, skill_definitions=skills, retriever=retriever,
        native_tools_enabled=True, file_tools_enabled=files_enabled, nsjail_enabled=False,
    )
    runtime = ActionRuntime(sandbox_manager=manager)
    sources = {"fs_read": "native", "mcp__example__lookup": "mcp", "skill__guidance": "skill"}
    disabled = {"fs_write", "inspect_file", "mcp__example__disabled", "skill__disabled", "Bash"}
    if files_enabled:
        sources["list_run_candidates"] = "native"
    else:
        disabled.add("list_run_candidates")

    try:
        for source_kind in ("chat", "work"):
            resource_key = f"{source_kind}:lease"
            if files_enabled:
                scope = RunFileScope(uuid4(), tmp_path / "inputs", tmp_path, tmp_path / "outputs", ())
                manager.bind_run_file_scope(resource_key, resource_key, scope)
            manager.create_execution_sandbox(
                resource_key, str(tmp_path), session_context={"source_kind": source_kind, "channel_type": "web"},
            )
            sandbox = manager.get_sandbox_for_execution(resource_key)
            selection = await runtime.select_tools(
                resource_key=resource_key, execution_id=source_kind, user_content="lookup and read",
            )
            names = [schema["function"]["name"] for schema in selection.tool_schemas]
            unauthorized = {"mcp__example__lookup", "skill__guidance"} if source_kind == "work" else {"fs_read"}
            for name, category in sources.items():
                assert sandbox.get_tool_category(name) == (None if name in unauthorized else category)
            assert sources.keys() - unauthorized <= set(names)
            assert len(names) == len(set(names))
            for name in disabled | unauthorized:
                assert sandbox.get_tool_category(name) is None
                assert name not in names
    finally:
        manager.close()


async def test_mcp_allowlist_namespaces_execution_and_checks_live_connection(resource_stack, tmp_path, monkeypatch):
    from bootstrap.worker_dependencies import build_tool_catalog, setup_tools
    from orchestration.config import AppConfig
    from sandbox.sandbox_manager import SandboxManager

    configured = default_config()
    configured["mcp"]["enabled"] = True
    configured["servers"]["servers"].update({
        "first": {"enabled": True, "url": "https://example.invalid", "required": True,
                  "result_transform": "extract_content"},
        "second": {"enabled": True, "url": "https://example.invalid"},
        "off": {"enabled": False, "url": "https://example.invalid"},
    })
    declare_mcp(configured, "mcp__first__lookup", server="first", side_effect_class="read_only",
                hint="Lookup in progress", enrich=" Usage hint.")
    declare_mcp(configured, "mcp__second__lookup", server="second", side_effect_class="idempotent_write",
                idempotency_key_argument="request_id")
    declare_mcp(configured, "mcp__first__off", server="first", remote="remote_off", enabled=False)
    declare_mcp(configured, "mcp__off__lookup", server="off", side_effect_class="read_only")
    # Native and MCP membership can be authorized together via one Rules group.
    groups = configured["rules"]["groups"]
    groups["mcp"]["tools"].remove("mcp__first__lookup")
    groups["file_read"]["tools"].append("mcp__first__lookup")
    configured["rules"]["roles"]["main"]["groups"].remove("mcp")
    policy = install_policy(tmp_path, monkeypatch, configured)
    assert policy.allows("main", "read_file") and policy.allows("main", "mcp__first__lookup")
    assert not policy.allows("main", "mcp__second__lookup")

    sessions = {name: FakeMcpSession(name, ["lookup", "remote_off", "surprise"]) for name in ("first", "second")}
    connected = []

    async def connect(self, name, cfg):
        connected.append(name)
        return sessions[name]

    monkeypatch.setattr(MCPToolManager, "_connect_one", connect)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    mcp, _, _ = await setup_tools(config, resource_stack=resource_stack)
    assert set(connected) == {"first", "second"} and mcp.complete
    definitions = {tool["name"]: tool for tool in build_tool_catalog(work_commands=object(), mcp_manager=mcp).snapshot()}
    first, second = definitions["mcp__first__lookup"], definitions["mcp__second__lookup"]
    assert first["routing"]["capability"] == "mcp.first.mcp__first__lookup"
    assert first["description"].endswith(" Usage hint.")
    assert first["metadata"]["hint"] == "Lookup in progress"
    assert second["metadata"]["idempotency_key_argument"] == "request_id"

    manager = SandboxManager(nsjail_enabled=False, native_tools_enabled=False, mcp_manager=mcp)
    try:
        worker_id = manager.create_execution_sandbox("worker", str(tmp_path))
        main_id = manager.create_execution_sandbox("main", str(tmp_path), session_context={"source_kind": "chat"})
        worker, main = manager.get_sandbox(worker_id), manager.get_sandbox(main_id)
        assert set((await main.select_tools("lookup")).audit["tools"]) == {"mcp__first__lookup"}
        selected = (await worker.select_tools("lookup")).audit
        assert selected["always_candidates"] == ["mcp__first__lookup"]
        assert set(selected["tools"]) == {"mcp__first__lookup", "mcp__second__lookup"}
        one, _ = await worker.execute("mcp__first__lookup", {})
        two, _ = await worker.execute("mcp__second__lookup", {"request_id": "operation"})
        assert one.output == "remote result" and two.output == '{"content": "remote result"}'
        assert sessions["first"].calls == [("lookup", {})]
        assert sessions["second"].calls == [("lookup", {"request_id": "operation"})]
        assert not (await main.execute("mcp__second__lookup", {}))[0].success
        for denied in ("mcp__off__lookup", "mcp__first__off", "lookup", "surprise", "remote_off"):
            assert denied not in definitions
            assert not (await worker.execute(denied, {}))[0].success
        await sessions["first"].disconnect()
        assert (await main.select_tools("lookup")).tool_schemas == ()
        assert not (await worker.execute("mcp__first__lookup", {}))[0].success
    finally:
        manager.close()


@pytest.mark.parametrize("global_enabled,server_enabled,expected", [
    (False, True, ()), (True, False, ()), (True, True, ("example",)),
])
async def test_mcp_global_and_server_switches(resource_stack, tmp_path, monkeypatch, global_enabled, server_enabled, expected):
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig

    configured = default_config()
    configured["mcp"]["enabled"] = global_enabled
    configured["servers"]["servers"]["example"] = {"enabled": server_enabled, "url": "https://example.invalid"}
    connected = []

    async def connect(self, name, cfg):
        connected.append(name)
        return FakeMcpSession(name)

    install_policy(tmp_path, monkeypatch, configured)
    monkeypatch.setattr(MCPToolManager, "_connect_one", connect)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    failures = set()
    await setup_tools(config, resource_stack=resource_stack, incomplete_sources=failures)
    assert tuple(connected) == expected
    assert not failures


@pytest.mark.parametrize("connection,expected", [
    ({"url": "https://example.invalid/mcp"}, "MCPSession"),
    ({"url": "https://example.invalid/sse"}, "MCPSessionSSE"),
    ({"transport": "sse", "url": "https://example.invalid/stream"}, "MCPSessionSSE"),
    ({"transport": "stdio", "command": "node", "args": ["server.js"]}, "MCPSessionStdio"),
])
def test_mcp_session_configuration_preserves_transports(tmp_path, connection, expected):
    from application.tool_policy import McpServer
    from sandbox.tools.adapters.mcp import build_mcp_session, expand_server_environment

    config = McpServer(enabled=True, **connection)
    expanded, missing = expand_server_environment(config)
    session = build_mcp_session("example", expanded, tmp_path)
    assert type(session).__name__ == expected
    assert session._timeout == 60.0
    if config.transport == "stdio":
        assert session._args == ["server.js"]
        assert session._cwd == str(tmp_path)
    else:
        assert session._session_ttl == 1500.0
    assert not session.is_connected and not missing


async def test_mcp_source_failure_and_missing_remote_are_incomplete(resource_stack, tmp_path, monkeypatch, caplog):
    from bootstrap.worker_dependencies import setup_tools
    from orchestration.config import AppConfig

    configured = default_config()
    configured["mcp"]["enabled"] = True
    for name in ("unreachable", "failed_list", "connected"):
        configured["servers"]["servers"][name] = {"enabled": True, "url": "https://example.invalid"}
    declare_mcp(configured, "mcp__connected__present", server="connected", remote="present")
    declare_mcp(configured, "mcp__connected__missing", server="connected", remote="missing")
    failed_list = FakeMcpSession("failed_list", list_failure=True)

    async def connect(self, name, cfg):
        if name == "unreachable":
            raise OSError("unreachable")
        if name == "failed_list":
            return failed_list
        return FakeMcpSession(name, ["present"])

    install_policy(tmp_path, monkeypatch, configured)
    monkeypatch.setattr(MCPToolManager, "_connect_one", connect)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    failures = set()
    mcp, _, _ = await setup_tools(config, resource_stack=resource_stack, incomplete_sources=failures)
    assert failures == {"mcp"} and not failed_list.is_connected
    assert [tool.name for tool in mcp.get_cached_tools()] == ["mcp__connected__present"]
    assert mcp.get_cached_tools()[0].metadata["side_effect_class"] == "unknown"
    assert "mcp__connected__missing (missing) missing from tools/list" in caplog.text
    assert "connection or discovery failed (OSError)" in caplog.text


async def test_catalog_projects_configured_skill_and_registered_manifest(resource_stack, tmp_path, monkeypatch):
    from bootstrap.worker_dependencies import build_tool_catalog, setup_tools
    from orchestration.config import AppConfig
    from sandbox.sandbox_manager import SandboxManager

    (tmp_path / "guidance.yaml").write_text("name: guidance\ntype: instruction\ndescription: Advice\nbody: Read first")
    configured = default_config()
    configured["skills"].update(enabled=True, root=".")
    declare_skill(configured, "skill__guidance", "guidance.yaml")
    configured["rules"]["roles"]["main"]["groups"].remove("skills")
    install_policy(tmp_path, monkeypatch, configured)
    config = AppConfig()
    config.models.tool_rag.enabled = False
    _, skills, _ = await setup_tools(config, resource_stack=resource_stack)
    definitions = {item["name"]: item for item in build_tool_catalog(
        work_commands=object(), skill_definitions=skills,
    ).snapshot()}
    assert definitions["skill__guidance"]["description"] == "Advice"
    manager = SandboxManager(nsjail_enabled=False, native_tools_enabled=False, skill_definitions=skills)
    try:
        for role, ctx, allowed in (
            ("main", {"source_kind": "chat"}, False),
            ("no_parent", {"execution_role": "subagent"}, False),
            ("child", {"execution_role": "subagent", "parent_tool_names": ["skill__guidance"]}, True),
        ):
            sandbox = manager.get_sandbox(manager.create_execution_sandbox(role, str(tmp_path), session_context=ctx))
            manifest = (await sandbox.select_tools("guidance")).tool_schemas
            assert bool(manifest) is allowed
            assert (await sandbox.execute("skill__guidance", {}))[0].success is allowed
            assert not (await sandbox.execute("guidance", {}))[0].success
    finally:
        manager.close()


@pytest.mark.parametrize('finish', ['same_key', 'destroy', 'cleanup', 'close'])
def test_sandbox_lifecycle_serializes_creation_threads(tmp_path, monkeypatch, finish):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError
    from threading import Event

    import sandbox.sandbox_manager as module

    manager = module.SandboxManager(nsjail_enabled=False, max_idle_seconds=-1)
    entered, release, competing = Event(), Event(), Event()
    created = []
    real_sandbox = module.Sandbox

    def construct(**kwargs):
        sandbox = real_sandbox(**kwargs)
        created.append(sandbox)
        if len(created) == 1:
            entered.set()
            assert release.wait(5)
        return sandbox

    monkeypatch.setattr(module, 'Sandbox', construct)

    def compete():
        competing.set()
        if finish == 'same_key':
            return manager.create_execution_sandbox('execution:11', str(tmp_path))
        if finish == 'destroy':
            return manager.destroy_sandbox(created[0].sandbox_id)
        if finish == 'cleanup':
            return manager.cleanup_idle_sandboxes()
        return manager.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(manager.create_execution_sandbox, 'execution:11', str(tmp_path))
        try:
            assert entered.wait(5)
            second = pool.submit(compete)
            assert competing.wait(5)
            # Construction is deliberately paused; lifecycle calls must wait.
            with pytest.raises(TimeoutError):
                second.result(timeout=0.05)
        finally:
            release.set()
        sandbox_id = first.result(timeout=5)
        outcome = second.result(timeout=5)
    if finish == 'same_key':
        assert outcome == sandbox_id
        assert len(created) == 1
        assert manager.get_sandbox_count() == 1
    else:
        assert created[0].status == 'destroyed'
        assert manager.get_sandbox_count() == 0
        if finish == 'destroy':
            assert outcome is True
        if finish == 'cleanup':
            assert outcome == 1
    manager.close()


async def test_sandbox_tasks_reuse_attempt_and_isolate_lease(tmp_path):
    import asyncio

    from sandbox.sandbox_manager import SandboxManager

    manager = SandboxManager(nsjail_enabled=False)

    async def create(key):
        await asyncio.sleep(0)
        return manager.create_execution_sandbox(key, str(tmp_path))

    same = await asyncio.gather(*(create('execution:11') for _ in range(8)))
    assert len(set(same)) == 1
    other = await create('execution:12')
    assert other != same[0]
    assert manager.get_sandbox(other)._registry is not manager.get_sandbox(same[0])._registry
    first = manager.get_sandbox(same[0])
    first._hints.append('first-attempt')
    assert manager.get_sandbox(other)._drain_hints() == []
    manager.destroy_sandbox(same[0])
    assert manager.get_sandbox_for_execution('execution:12').status == 'active'
    manager.close()
    with pytest.raises(RuntimeError, match='closed'):
        await create('execution:13')
    assert manager.get_sandbox_count() == 0


@pytest.mark.parametrize('failure_point', ['factory', 'after_construction'])
def test_sandbox_creation_failure_cleans_local_state_and_allows_retry(tmp_path, monkeypatch, failure_point):
    from types import SimpleNamespace

    import sandbox.sandbox_manager as module

    shared = SimpleNamespace(get_cached_tools=lambda: [], is_tool_available=lambda _: False,
                             close=lambda: pytest.fail('shared close'))
    manager = module.SandboxManager(nsjail_enabled=False, mcp_manager=shared, retriever=shared)
    created = []
    real_sandbox = module.Sandbox

    def construct(**kwargs):
        sandbox = real_sandbox(**kwargs)
        created.append(sandbox)
        return sandbox

    def fail(*args, **kwargs):
        raise ValueError('injected creation failure')

    monkeypatch.setattr(module, 'Sandbox', construct)
    with monkeypatch.context() as patch:
        if failure_point == 'factory':
            patch.setitem(module.LOCAL_TOOL_FACTORIES, 'fs_read', fail)
        else:
            patch.setattr(module.ToolRegistry, 'count_by_category', fail)
        with pytest.raises(ValueError, match='injected'):
            manager.create_execution_sandbox('execution:11', str(tmp_path))
    assert manager.get_sandbox_count() == 0
    assert not manager._execution_to_sandbox
    assert all(s.status == 'destroyed' for s in created)
    sandbox_id = manager.create_execution_sandbox('execution:11', str(tmp_path))
    assert manager.get_sandbox_for_execution('execution:11').sandbox_id == sandbox_id
    manager.close()
    manager.close()


def test_sandbox_lifecycle_logs_safe_identity_and_failure_stack(tmp_path, monkeypatch, caplog):
    import json
    import logging

    import sandbox.sandbox_manager as module
    from common.logging import _JsonFormatter

    manager = module.SandboxManager(nsjail_enabled=False)
    caplog.set_level(logging.INFO)
    secret = 'credential-and-private-body'
    with monkeypatch.context() as patch:
        def fail(*args):
            raise ValueError(secret)
        patch.setitem(module.LOCAL_TOOL_FACTORIES, 'fs_read', fail)
        with pytest.raises(ValueError):
            manager.create_execution_sandbox('execution:11', str(tmp_path), user_uuid='account')
    sandbox_id = manager.create_execution_sandbox('execution:11', str(tmp_path), user_uuid='account')
    manager.close()
    records = [json.loads(_JsonFormatter().format(r)) for r in caplog.records
               if getattr(r, 'event', '').startswith('sandbox_')]
    failed = next(r for r in records if r['event'] == 'sandbox_creation_failed')
    assert failed['execution_id'] == 'execution'
    assert failed['lease_token'] == '11'
    assert failed['resource_key'] == 'execution:11'
    assert failed['account_id'] == 'account'
    assert failed['elapsed_ms'] >= 0
    assert failed['error_type'] == 'ValueError'
    assert failed['traceback']
    assert secret not in json.dumps(records)
    assert sum(r['event'] == 'sandbox_creation_failed' for r in records) == 1
    assert any(r.get('sandbox_id') == sandbox_id and r['event'] == 'sandbox_created' for r in records)
    assert any(r.get('sandbox_id') == sandbox_id and r['event'] == 'sandbox_destroyed' for r in records)


async def test_tool_exception_diagnostic_has_attempt_and_no_private_values(tmp_path, monkeypatch, caplog):
    import json
    import logging

    from actions.contracts import ActionRequest
    from actions.runtime import ActionRuntime
    from common.logging import _JsonFormatter
    from sandbox.sandbox_manager import SandboxManager

    def broken_tool(workspace):
        def invoke(path: str):
            raise ValueError('private-body-and-credential')
        tool = StructuredTool.from_function(invoke, name='fs_read', description='test')
        tool.metadata = {'side_effect_class': 'read_only'}
        return tool

    monkeypatch.setitem(LOCAL_TOOL_FACTORIES, 'fs_read', broken_tool)
    caplog.set_level(logging.INFO)
    manager = SandboxManager(nsjail_enabled=False)
    sandbox_id = manager.create_execution_sandbox('execution:11', str(tmp_path))
    result = await ActionRuntime(sandbox_manager=manager).execute_request(
        ActionRequest('call', 'fs_read', {'path': 'private-argument'}),
        resource_key='execution:11', execution_id='execution',
    )
    assert result.failed
    manager.close()
    records = [json.loads(_JsonFormatter().format(r)) for r in caplog.records]
    errors = [r for r in records if r.get('traceback')]
    assert len(errors) == 1
    assert errors[0]['execution_id'] == 'execution'
    assert errors[0]['resource_key'] == 'execution:11'
    assert errors[0]['sandbox_id'] == sandbox_id
    assert errors[0]['tool'] == 'fs_read'
    assert errors[0]['error_type'] == 'ValueError'
    assert 'private-body-and-credential' not in json.dumps(records)
    assert 'private-argument' not in json.dumps(records)
