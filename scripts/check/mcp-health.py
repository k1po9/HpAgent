#!/usr/bin/env python3
"""Probe configured MCP servers without invoking business tools.

The probe performs only the MCP initialize handshake and ``tools/list``.  It
reports availability, connection/list latency, and static security annotations
derived from the MCP server and tool configuration.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from application.tool_policy import McpTool, ToolPolicy, load_tool_policy
from sandbox.tools.adapters.mcp import build_mcp_session, expand_server_environment


@dataclass
class ToolHealth:
    remote_name: str
    tool_id: str | None
    enabled: bool
    side_effect_class: str
    risk: str
    security_note: str
    configured: bool


@dataclass
class ServerHealth:
    name: str
    available: bool
    enabled: bool
    transport: str
    endpoint_security: str
    connect_ms: float | None = None
    list_tools_ms: float | None = None
    total_ms: float | None = None
    tool_count: int = 0
    tools: list[ToolHealth] = field(default_factory=list)
    configured_tools_not_advertised: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def endpoint_security(cfg: dict) -> tuple[str, list[str]]:
    transport = str(cfg.get("transport") or "http").lower()
    if transport == "stdio":
        return "local_process", [
            "stdio 会启动本地子进程；仅应配置受信任的 command、args、cwd 和 env。"
        ]

    url = str(cfg.get("url") or "")
    parsed = urlparse(url)
    if parsed.scheme == "https":
        return "tls", []
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return "local_cleartext", ["本机 HTTP 未加密，仅适用于可信本机环境。"]
    if parsed.scheme == "http":
        return "insecure_cleartext", ["远程 HTTP 未加密，可能泄露请求、凭据和工具结果。"]
    return "unknown", ["无法确认端点传输安全性。"]


def annotate_tool(remote_name: str, tool_id: str | None = None, cfg: McpTool | None = None) -> ToolHealth:
    side_effect_class = cfg.side_effect_class if cfg is not None else None
    if side_effect_class == "read_only":
        risk, note = "low", "声明为只读；检活不会调用该工具。"
    elif side_effect_class == "idempotent_write":
        risk, note = "medium", "可重复写操作；调用前仍需确认目标与权限。"
    elif side_effect_class == "non_idempotent_write":
        risk, note = "high", "非幂等写操作；重试可能造成重复副作用。"
    else:
        side_effect_class = "unknown"
        risk, note = "unreviewed", "缺少有效 side_effect_class，需人工审查。"
    return ToolHealth(
        remote_name=remote_name,
        tool_id=tool_id,
        enabled=cfg.enabled if cfg is not None else False,
        side_effect_class=side_effect_class,
        risk=risk,
        security_note=note,
        configured=cfg is not None,
    )


def _redact_error(exc: BaseException, cfg: dict) -> str:
    message = f"{type(exc).__name__}: {exc}"
    secrets: list[str] = []
    for container_name in ("headers", "env"):
        container = cfg.get(container_name, {})
        if isinstance(container, dict):
            secrets.extend(str(value) for value in container.values() if value)
    for secret in sorted(secrets, key=len, reverse=True):
        message = message.replace(secret, "<redacted>")
    url = str(cfg.get("url") or "")
    if url:
        parsed = urlparse(url)
        safe_url = f"{parsed.scheme}://{parsed.hostname or '<host>'}"
        if parsed.port:
            safe_url += f":{parsed.port}"
        message = message.replace(url, safe_url + "/<redacted-path>")
    return message[:500]


async def probe_server(
    name: str,
    policy: ToolPolicy,
    timeout: float,
) -> ServerHealth:
    server = policy.servers[name]
    cfg, missing_env = expand_server_environment(server)
    transport = "stdio" if cfg.get("transport") == "stdio" else (
        "sse" if cfg.get("transport") == "sse" or str(cfg.get("url", "")).rstrip("/").endswith("/sse") else "http"
    )
    endpoint_label, endpoint_warnings = endpoint_security(cfg)
    result = ServerHealth(
        name=name,
        available=False,
        enabled=policy.mcp.enabled and server.enabled,
        transport=transport,
        endpoint_security=endpoint_label,
        warnings=endpoint_warnings,
    )
    if not result.enabled:
        result.error = "MCP disabled globally" if not policy.mcp.enabled else "server disabled by configuration"
        return result
    if missing_env:
        result.error = "missing environment variables: " + ", ".join(sorted(missing_env))
        return result

    started = time.perf_counter()
    session = None
    try:
        cfg["request_timeout"] = timeout
        session = build_mcp_session(name, cfg, policy.project_root)
        connect_started = time.perf_counter()
        await asyncio.wait_for(session.connect(), timeout=timeout)
        result.connect_ms = round((time.perf_counter() - connect_started) * 1000, 1)

        list_started = time.perf_counter()
        discovered = await asyncio.wait_for(session.list_tools(), timeout=timeout)
        result.list_tools_ms = round((time.perf_counter() - list_started) * 1000, 1)
        configured = [(tool_id, spec) for tool_id, spec in policy.mcp.tools.items() if spec.server == name]
        discovered_names = {tool.name for tool in discovered}
        for tool in discovered:
            matches = [annotate_tool(tool.name, tool_id, spec) for tool_id, spec in configured
                       if spec.remote_name == tool.name]
            result.tools.extend(matches or [annotate_tool(tool.name)])
        result.configured_tools_not_advertised = sorted(
            tool_id for tool_id, spec in configured if spec.enabled and spec.remote_name not in discovered_names
        )
        for tool_id, spec in configured:
            if spec.enabled and spec.side_effect_class == "idempotent_write" and not spec.idempotency_key_argument:
                result.warnings.append(f"幂等写工具 {tool_id} 未配置 idempotency_key_argument。")
        if result.configured_tools_not_advertised:
            result.warnings.append("已启用工具未被服务端公布。")
        result.tool_count = len(result.tools)
        result.available = True
    except Exception as exc:
        result.error = _redact_error(exc, cfg)
    finally:
        result.total_ms = round((time.perf_counter() - started) * 1000, 1)
        if session is not None:
            try:
                await asyncio.wait_for(session.disconnect(), timeout=5.0)
            except Exception as exc:
                result.warnings.append(f"断开连接失败：{_redact_error(exc, cfg)}")
    return result


async def run_probes(
    names: list[str],
    policy: ToolPolicy,
    timeout: float,
    concurrency: int,
) -> list[ServerHealth]:
    semaphore = asyncio.Semaphore(concurrency)

    async def bounded(name: str) -> ServerHealth:
        async with semaphore:
            return await probe_server(name, policy, timeout)

    return await asyncio.gather(*(bounded(name) for name in names))


def print_human(results: list[ServerHealth]) -> None:
    print("MCP 检活（只执行 initialize + tools/list，不调用业务工具）")
    print()
    for server in results:
        status = "可用" if server.available else ("已禁用" if not server.enabled else "不可用")
        latency = f"{server.total_ms:.1f} ms" if server.total_ms is not None else "-"
        print(f"[{status}] {server.name}  transport={server.transport}  total={latency}  security={server.endpoint_security}")
        if server.connect_ms is not None:
            print(f"  latency: connect={server.connect_ms:.1f} ms, tools/list={server.list_tools_ms:.1f} ms")
        if server.error:
            print(f"  error: {server.error}")
        for warning in server.warnings:
            print(f"  warning: {warning}")
        for tool in server.tools:
            print(f"  - {tool.remote_name}: id={tool.tool_id or '-'}, enabled={tool.enabled}, "
                  f"side_effect={tool.side_effect_class}, risk={tool.risk}")
        if server.configured_tools_not_advertised:
            print("  configured but not advertised: " + ", ".join(server.configured_tools_not_advertised))
        print()

    enabled = [item for item in results if item.enabled]
    healthy = sum(item.available for item in enabled)
    unreviewed = sum(tool.risk == "unreviewed" for item in results for tool in item.tools)
    high = sum(tool.risk == "high" for item in results for tool in item.tools)
    print(f"汇总: servers={healthy}/{len(enabled)} available, tools={sum(item.tool_count for item in results)}, unreviewed={unreviewed}, high_risk={high}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="安全探测 MCP 可用性、延迟和工具副作用标注")
    parser.add_argument("--config-dir", type=Path, default=PROJECT_ROOT / "config", help="配置目录")
    parser.add_argument("--config", type=Path, help="覆盖 MCP Server 配置文件路径")
    parser.add_argument("--server", action="append", default=[], help="仅检查指定 server；可重复")
    parser.add_argument("--timeout", type=float, default=20.0, help="每个连接/请求的超时秒数（默认 20）")
    parser.add_argument("--concurrency", type=int, default=4, help="最大并发探测数（默认 4）")
    parser.add_argument("--include-disabled", action="store_true", help="在报告中包含未启用的 Server")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--strict-security", action="store_true", help="存在未审查工具或不安全远程 HTTP 时返回非零")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.timeout <= 0 or args.concurrency <= 0:
        print("error: --timeout and --concurrency must be positive", file=sys.stderr)
        return 2
    try:
        policy = load_tool_policy(args.config_dir, servers_path=args.config)
    except (OSError, ValueError) as exc:
        print(f"error: cannot load MCP config: {exc}", file=sys.stderr)
        return 2

    unknown = sorted(set(args.server) - policy.servers.keys())
    if unknown:
        print("error: unknown server(s): " + ", ".join(unknown), file=sys.stderr)
        return 2
    names = [
        name for name, server in policy.servers.items()
        if (not args.server or name in args.server)
        and (args.include_disabled or (policy.mcp.enabled and server.enabled))
    ]
    results = asyncio.run(run_probes(names, policy, args.timeout, args.concurrency))
    if args.json:
        payload = {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "enabled": policy.mcp.enabled,
            "probe_policy": "initialize_and_tools_list_only",
            "results": [asdict(item) for item in results],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if not policy.mcp.enabled:
            print("MCP 全局开关已关闭。")
        print_human(results)

    if any(item.enabled and (not item.available or item.configured_tools_not_advertised) for item in results):
        return 1
    if args.strict_security and any(
        item.enabled and (item.endpoint_security in {"insecure_cleartext", "unknown"}
        or any(tool.risk == "unreviewed" for tool in item.tools))
        for item in results
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
