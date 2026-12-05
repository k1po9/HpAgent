"""Tool source configuration and role assignments for the Worker."""

import re
from functools import lru_cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from memory.quality_config import MemoryConfigError, read_yaml

ToolSource = Literal["native", "mcp", "skill"]
ToolId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
DomainId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$", max_length=64)]
NonEmpty = Annotated[str, Field(min_length=1)]
PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]


def harness_tool_names() -> frozenset[str]:
    # Import only when loading policy, after Activity composition modules exist.
    from agent_activities.composition import capability_registrations
    from agent_activities.result_tools import NAMES as RESULT_TOOLS
    from agent_activities.web_tools import NAMES as WEB_TOOLS
    from agent_workflows.delegation_contracts import DELEGATE_TOOL
    from application.main_response import RESPOND

    return WEB_TOOLS | RESULT_TOOLS | {
        DELEGATE_TOOL, RESPOND, *(entry.binding.tool_name for entry in capability_registrations()),
    }


class ToolPolicyError(ValueError):
    pass


class ToolConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolSwitch(ToolConfigModel):
    enabled: StrictBool


class NativeTools(ToolConfigModel):
    tools: dict[ToolId, ToolSwitch]


class McpTool(ToolSwitch):
    server: NonEmpty
    remote_name: NonEmpty
    side_effect_class: Literal["read_only", "idempotent_write", "non_idempotent_write"] | None = None
    idempotency_key_argument: NonEmpty | None = None
    hint: str | None = None
    enrich: str | None = None
    domain: DomainId | None = None
    capability: NonEmpty | None = None
    intent_examples: tuple[NonEmpty, ...] = ()
    depends_on: tuple[ToolId, ...] = ()


MatchWeight = Annotated[float, Field(strict=True, gt=0, le=1, allow_inf_nan=False)]


class McpKeyword(ToolConfigModel):
    text: NonEmpty
    weight: MatchWeight


class McpKeywordPattern(ToolConfigModel):
    pattern: NonEmpty
    weight: MatchWeight

    @model_validator(mode="after")
    def validate_pattern(self):
        try:
            re.compile(self.pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError("invalid MCP keyword regex") from exc
        return self


class McpDomain(ToolConfigModel):
    name: NonEmpty
    description: NonEmpty
    keywords: tuple[NonEmpty | McpKeyword, ...] = ()
    keyword_patterns: tuple[McpKeywordPattern, ...] = ()
    examples: tuple[NonEmpty, ...] = ()


class McpTools(ToolSwitch):
    tools: dict[ToolId, McpTool]
    domains: dict[DomainId, McpDomain] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_routes(self):
        graph = {}
        for name, tool in self.tools.items():
            if tool.domain is not None and tool.domain not in self.domains:
                raise ValueError(f"{name}: unknown MCP domain {tool.domain}")
            if tool.domain is not None and not tool.capability:
                raise ValueError(f"{name}: a domain tool requires capability")
            if len(set(tool.depends_on)) != len(tool.depends_on):
                raise ValueError(f"{name}: duplicate depends_on entries")
            if unknown := set(tool.depends_on) - self.tools.keys():
                raise ValueError(f"{name}: unknown MCP dependencies {sorted(unknown)}")
            graph[name] = tool.depends_on
        try:
            tuple(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            raise ValueError("MCP depends_on cycle: " + " -> ".join(exc.args[1])) from None
        return self


class McpServer(ToolSwitch):
    transport: Literal["http", "sse", "stdio"] = "http"
    url: NonEmpty | None = None
    description: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    request_timeout: PositiveSeconds = 60.0
    session_ttl: PositiveSeconds = 1500.0
    truncate_limit: Annotated[int, Field(strict=True, gt=0)] | None = None
    required: StrictBool = False
    result_transform: Literal["extract_content"] | None = None
    command: NonEmpty | None = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = Field(default_factory=dict)
    cwd: NonEmpty | None = None

    @model_validator(mode="after")
    def validate_endpoint(self):
        if self.transport == "stdio":
            if self.command is None:
                raise ValueError("stdio requires command")
        elif self.url is None:
            raise ValueError("http/sse requires url")
        return self


class McpServers(ToolConfigModel):
    servers: dict[NonEmpty, McpServer]


class Skill(ToolSwitch):
    path: Path


class Skills(ToolSwitch):
    root: Path
    skills: dict[ToolId, Skill]

    @model_validator(mode="after")
    def validate_paths(self):
        if self.root.is_absolute():
            raise ValueError("Skill root must be relative to the project")
        for tool_id, skill in self.skills.items():
            path = skill.path
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"{tool_id}: Skill path must stay under root")
            if path.name == "SKILL.md":
                name = path.parent.name
            elif path.suffix == ".yaml":
                name = path.stem
            else:
                raise ValueError(f"{tool_id}: expected .yaml or a directory containing SKILL.md")
            if not name or tool_id != skill_tool_id(name):
                raise ValueError(f"{tool_id}: Skill ID does not match path {path}")
        return self


def skill_tool_id(name: str) -> str:
    return "skill__" + name.replace("-", "_")


class ToolGroup(ToolConfigModel):
    description: NonEmpty
    exposure: Literal["existing", "always", "semantic"]
    tools: tuple[ToolId, ...]


class AgentTools(ToolConfigModel):
    description: NonEmpty
    groups: tuple[str, ...]
    grant: Literal["configured", "parent_read_only_subset", "none"]


class ToolRules(ToolConfigModel):
    groups: dict[NonEmpty, ToolGroup]
    roles: dict[str, AgentTools]

    @model_validator(mode="after")
    def validate_roles(self):
        expected = {"main", "worker", "subagent", "research", "html", "planning", "evaluation", "tool_summary", "memory_rewrite"}
        if set(self.roles) != expected:
            unknown = ", ".join(sorted(self.roles.keys() - expected))
            missing = ", ".join(sorted(expected - self.roles.keys()))
            raise ValueError(f"Unknown roles [{unknown}]; missing roles [{missing}]")
        for role, spec in self.roles.items():
            if len(set(spec.groups)) != len(spec.groups) or set(spec.groups) - self.groups.keys():
                raise ValueError(f"角色 {role} 引用了重复或未知的工具组")
            grant = "parent_read_only_subset" if role == "subagent" else (
                "configured" if role in {"main", "worker"} else "none"
            )
            if spec.grant != grant or (grant == "none" and spec.groups):
                raise ValueError(f"角色 {role} 的授予方式不受支持")
        return self


class AssignedTool(ToolSwitch):
    group: str
    source: ToolSource


class ToolPolicy(ToolRules):
    tools: dict[str, AssignedTool]
    mcp: McpTools
    servers: dict[str, McpServer]
    skills: Skills
    project_root: Path

    def is_enabled(self, name: str) -> bool:
        spec = self.tools.get(name)
        return spec is not None and spec.enabled

    def group_for(self, name: str, category: str | None = None) -> str | None:
        spec = self.tools.get(name)
        if spec and spec.enabled and (category is None or spec.source == category):
            return spec.group
        return None

    def allows(self, role: str, name: str, category: str | None = None) -> bool:
        return self.group_for(name, category) in self.roles[role].groups

    def require(self, role: str, name: str, category: str | None = None) -> None:
        if not self.allows(role, name, category):
            raise ToolPolicyError(f"角色 {role} 未获准使用工具 {name}")


def agent_role(source_kind: str, execution_role: str = "root") -> str:
    if execution_role == "subagent":
        return "subagent"
    if execution_role != "root" or source_kind not in {"chat", "work"}:
        raise ToolPolicyError("执行身份不支持交互工具分配")
    return "worker" if source_kind == "work" else "main"


_ConfigType = TypeVar("_ConfigType", bound=ToolConfigModel)


def _load(path: Path, model: type[_ConfigType]) -> _ConfigType:
    try:
        return model.model_validate(read_yaml(path, section=str(path)))
    except MemoryConfigError as exc:
        raise ToolPolicyError(str(exc)) from None
    except ValidationError as exc:
        raise ToolPolicyError(f"{path}: {exc.json(include_input=False, include_url=False, include_context=False)}") from None


def load_tool_policy(config_dir: Path, *, servers_path: Path | None = None) -> ToolPolicy:
    from agent_activities.composition import capability_registrations
    from agent_workflows.delegation_contracts import DELEGATE_TOOL
    from application.main_response import RESPOND
    from sandbox.tools.routing.contracts import NATIVE_ROUTING_SPECS

    tools_dir = config_dir / "tools"
    native = _load(tools_dir / "native.yaml", NativeTools)
    mcp = _load(tools_dir / "mcp.yaml", McpTools)
    skills = _load(tools_dir / "skills.yaml", Skills)
    rules = _load(tools_dir / "rules.yaml", ToolRules)
    servers = _load(servers_path or config_dir / "mcp" / "servers.yaml", McpServers).servers

    harness = harness_tool_names()
    known = NATIVE_ROUTING_SPECS.keys() | harness
    unknown = native.tools.keys() - known
    if unknown:
        raise ToolPolicyError("native.yaml 包含未注册工具：" + ", ".join(sorted(unknown)))
    missing = known - native.tools.keys()
    if missing:
        raise ToolPolicyError("native.yaml 缺少内置工具：" + ", ".join(sorted(missing)))
    for name, tool in mcp.tools.items():
        if tool.server not in servers:
            raise ToolPolicyError(f"mcp.yaml: {name} 引用了未知 Server {tool.server}")

    declared: dict[str, tuple[ToolSource, bool]] = {}
    for source, tools in (
        ("native", {name: spec.enabled for name, spec in native.tools.items()}),
        ("mcp", {name: mcp.enabled and spec.enabled and servers[spec.server].enabled
                 for name, spec in mcp.tools.items()}),
        ("skill", {name: skills.enabled and spec.enabled for name, spec in skills.skills.items()}),
    ):
        for name, enabled in tools.items():
            if name in declared:
                raise ToolPolicyError(f"重复工具 ID {name}")
            if source == "mcp" and name.startswith(("capability__", "result__")):
                raise ToolPolicyError(f"mcp.yaml: 保留的工具 ID {name}")
            declared[name] = (source, enabled)

    assigned = {}
    for group_name, group in rules.groups.items():
        for name in group.tools:
            if name not in declared:
                raise ToolPolicyError(f"rules.yaml: 工具组 {group_name} 包含未知工具 {name}")
            if name in assigned:
                raise ToolPolicyError(f"rules.yaml: 工具 {name} 重复归组")
            source, enabled = declared[name]
            assigned[name] = AssignedTool(group=group_name, source=source, enabled=enabled)
    if unassigned := declared.keys() - assigned.keys():
        raise ToolPolicyError("rules.yaml 工具缺少归属组：" + ", ".join(sorted(unassigned)))

    for name, tool in mcp.tools.items():
        exposure = rules.groups[assigned[name].group].exposure
        if tool.depends_on and (exposure == "always" or exposure == "existing" and servers[tool.server].required):
            raise ToolPolicyError(f"mcp.yaml: ALWAYS 工具 {name} 不能声明 depends_on")

    work_only_capabilities = {entry.binding.tool_name for entry in capability_registrations()
                              if "chat" not in entry.definition.allowed_surfaces}
    for name in {DELEGATE_TOOL, RESPOND} | work_only_capabilities:
        if rules.groups[assigned[name].group].exposure != "always":
            raise ToolPolicyError(f"rules.yaml: 协议工具 {name} 的工具组只支持 always")
    work_tools = {name for name, spec in NATIVE_ROUTING_SPECS.items() if spec.capability.startswith("work.")}
    forbidden = {
        "main": {DELEGATE_TOOL} | work_only_capabilities,
        "worker": work_tools | {RESPOND} | {
            entry.binding.tool_name for entry in capability_registrations()
            if "work" not in entry.definition.allowed_surfaces
        },
        "subagent": work_tools | harness,
    }
    policy = ToolPolicy(
        tools=assigned, groups=rules.groups, roles=rules.roles, mcp=mcp, servers=servers,
        skills=skills, project_root=config_dir.resolve().parent,
    )
    for role, names in forbidden.items():
        if any(policy.tools[name].group in policy.roles[role].groups for name in names):
            raise ToolPolicyError(f"rules.yaml: 角色 {role} 的工具分配超出服务端执行边界")
    return policy


@lru_cache(maxsize=1)
def tool_policy() -> ToolPolicy:
    source_root = Path(__file__).resolve().parents[1]
    project_root = source_root.parent if source_root.name == "src" else source_root
    return load_tool_policy(project_root / "config")
