"""模型工具分配配置；不代替资源权限、服务依赖与执行 fencing。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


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


class PolicyYamlLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        if any(not isinstance(key, str) for key in keys) or len(keys) != len(set(keys)):
            raise ToolPolicyError("工具配置只允许不重复的文本键")
        return super().construct_mapping(node, deep=deep)


class ToolGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    description: str = Field(min_length=1)
    category: Literal["mcp", "skill"] | None = None
    exposure: Literal["existing", "always", "semantic"]


class BuiltinTool(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: StrictBool
    group: str


class AgentTools(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    description: str = Field(min_length=1)
    groups: tuple[str, ...]
    grant: Literal["configured", "parent_read_only_subset", "none"]


class ToolPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[2]
    tools: dict[str, BuiltinTool]
    groups: dict[str, ToolGroup]
    roles: dict[str, AgentTools]

    @model_validator(mode="after")
    def validate_references(self):
        expected = {"main", "worker", "subagent", "research", "html", "planning", "evaluation", "tool_summary", "memory_rewrite"}
        if set(self.roles) != expected:
            raise ValueError("必须配置全部已支持的 agent 角色")
        categories = [group.category for group in self.groups.values() if group.category]
        if len(categories) != len(set(categories)):
            raise ValueError("动态工具类别不能分属多个组")
        for name, spec in self.tools.items():
            if spec.group not in self.groups or self.groups[spec.group].category is not None:
                raise ValueError(f"内置工具 {name} 引用了未知或动态工具组 {spec.group}")
        for role, spec in self.roles.items():
            if len(set(spec.groups)) != len(spec.groups) or set(spec.groups) - self.groups.keys():
                raise ValueError(f"角色 {role} 引用了重复或未知的工具组")
            grant = "parent_read_only_subset" if role == "subagent" else (
                "configured" if role in {"main", "worker"} else "none"
            )
            if spec.grant != grant or (grant == "none" and spec.groups):
                raise ValueError(f"角色 {role} 的授予方式不受支持")
        return self

    def is_enabled(self, name: str) -> bool:
        spec = self.tools.get(name)
        return spec is not None and spec.enabled

    def group_for(self, name: str, category: str | None = None) -> str | None:
        spec = self.tools.get(name)
        dynamic = category in {"mcp", "skill"}
        if spec is not None:
            return spec.group if spec.enabled and not dynamic else None
        if dynamic:
            return next((key for key, group in self.groups.items() if group.category == category), None)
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


def load_tool_policy(path: Path) -> ToolPolicy:
    from agent_activities.composition import capability_registrations
    from agent_workflows.delegation_contracts import DELEGATE_TOOL
    from application.main_response import RESPOND
    from sandbox.tools.routing.contracts import NATIVE_ROUTING_SPECS

    with path.open(encoding="utf-8") as stream:
        data = yaml.load(stream, Loader=PolicyYamlLoader)
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
        raise ToolPolicyError("工具配置必须包含整数 schema_version")
    policy = ToolPolicy.model_validate(data)
    harness = harness_tool_names()
    known = NATIVE_ROUTING_SPECS.keys() | harness
    unknown = policy.tools.keys() - known
    if unknown:
        raise ToolPolicyError("配置包含未注册工具：" + ", ".join(sorted(unknown)))
    missing = known - policy.tools.keys()
    if missing:
        raise ToolPolicyError("内置工具缺少配置：" + ", ".join(sorted(missing)))
    for name in harness:
        if policy.groups[policy.tools[name].group].exposure != "always":
            raise ToolPolicyError(f"根执行工具 {name} 的工具组只支持 always")
    work_tools = {name for name, spec in NATIVE_ROUTING_SPECS.items() if spec.capability.startswith("work.")}
    forbidden = {
        "main": {DELEGATE_TOOL} | {
            entry.binding.tool_name for entry in capability_registrations()
            if "chat" not in entry.definition.allowed_surfaces
        },
        "worker": work_tools | {RESPOND} | {
            entry.binding.tool_name for entry in capability_registrations()
            if "work" not in entry.definition.allowed_surfaces
        },
        "subagent": work_tools | harness,
    }
    for role, names in forbidden.items():
        # Validate the assignment even while a tool is disabled.
        if any(policy.tools[name].group in policy.roles[role].groups for name in names):
            raise ToolPolicyError(f"角色 {role} 的工具分配超出服务端执行边界")
    return policy


@lru_cache(maxsize=1)
def tool_policy() -> ToolPolicy:
    source_root = Path(__file__).resolve().parents[1]
    project_root = source_root.parent if source_root.name == "src" else source_root
    path = project_root / "config" / "agent_tools.yaml"
    try:
        return load_tool_policy(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ToolPolicyError(f"工具分配配置无效或不可读取：{path}；{exc}") from exc
