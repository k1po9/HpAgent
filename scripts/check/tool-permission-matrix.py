#!/usr/bin/env python3
"""Print the current tool policy as a Markdown matrix, without starting a Worker."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


def main():
    from agent_activities.composition import capability_registrations
    from agent_activities.result_tools import NAMES as RESULT_TOOLS
    from agent_activities.web_tools import NAMES as WEB_TOOLS
    from agent_workflows.delegation_contracts import DELEGATE_TOOL
    from application.main_response import RESPOND
    from application.tool_policy import tool_policy
    from bootstrap.worker_dependencies import build_tool_catalog
    from sandbox.tools.routing.contracts import NATIVE_ROUTING_SPECS

    policy = tool_policy()
    catalog = build_tool_catalog(work_commands=object())
    native = {item["name"]: item for item in catalog.snapshot()}
    capability_services = {
        entry.binding.tool_name: "、".join(entry.definition.required_services)
        for entry in capability_registrations()
    }
    columns = (("main", "web"), ("main", "qq"), ("worker", "web"), ("subagent", "web"))
    print("# 工具权限矩阵")
    print("\n“条件允许”仍取决于该列的渠道、下列运行条件和当轮工具选择。")
    print("子执行还须由获准委派的 Generic Work 根执行从本轮只读工具中授予。")
    print("文件工具在 Generic Work 和子执行使用运行资源入口的 Web 默认来源。\n")
    print("| 工具 | 工具组 | Web Main | QQ Main | Generic Work | Subagent | 运行条件 |")
    print("| --- | --- | --- | --- | --- | --- | --- |")

    for name, spec in policy.tools.items():
        routing = NATIVE_ROUTING_SPECS.get(name)
        if spec.source == "mcp":
            remote = policy.mcp.tools[name]
            condition = f"MCP 全局、Server 和工具开启，{remote.server} 公布 {remote.remote_name}"
        elif spec.source == "skill":
            condition = "Skill 全局和单项开启，Instruction 文件加载成功"
        elif routing is not None and routing.requires_run_file_scope:
            condition = "文件模式开启，当前 Run 文件范围与适用文件"
            if name in native and native[name]["metadata"]["side_effect_class"] != "read_only":
                condition += "，输出发布器"
            if routing.required_services:
                condition += "，" + "、".join(sorted(routing.required_services))
        elif routing is not None and routing.requires_workspace:
            condition = "原生代码工具开启，Execution 工作区"
            if routing.capability == "workspace.shell":
                condition += "，显式 Host Bash 授权"
        elif routing is not None:
            condition = "Main Chat 与 Work 命令服务"
        elif name in capability_services:
            condition = f"专业能力服务 {capability_services[name]}"
        elif name in RESULT_TOOLS:
            condition = "适用的专业能力服务、当前成果引用和授权"
        elif name in WEB_TOOLS:
            condition = "联网服务、后端配置和预算"
        elif name == DELEGATE_TOOL:
            condition = "Generic Work 根执行、父侧只读工具清单和资源范围"
        elif name == RESPOND:
            condition = "Main Chat 使用 tool_first_v1 协议"
        else:
            raise ValueError(f"unknown tool condition: {name}")

        if spec.source == "native" and name != RESPOND and policy.allows("main", name):
            condition += "；Main 按请求意图暴露"

        cells = []
        for role, surface in columns:
            if not spec.enabled:
                status = "已关闭"
            elif not policy.allows(role, name):
                status = "未授权"
            elif surface == "qq" and routing is not None and routing.requires_run_file_scope:
                status = "渠道限制"
            elif role == "subagent":
                parent_can_delegate = policy.allows("worker", DELEGATE_TOOL) and policy.allows("worker", name)
                effect = native.get(name, {}).get("metadata", {}).get("side_effect_class")
                if spec.source == "mcp":
                    effect = policy.mcp.tools[name].side_effect_class
                elif spec.source == "skill":
                    effect = "read_only"  # Only Instruction skills can register.
                read_only = effect == "read_only"
                status = "需父级授权" if parent_can_delegate and read_only else "不可委派"
            else:
                status = "条件允许"
            cells.append(status)
        print("| " + " | ".join([f"`{name}`", spec.group, *cells, condition]) + " |")

    print("\n矩阵读取本地配置。MCP 公布状态及 Skill 加载状态由 Worker 启动时确认。")


if __name__ == "__main__":
    main()
