from pathlib import Path

import yaml

from application.tool_policy import load_tool_policy

ROOT = Path(__file__).resolve().parents[2]
FILES = {
    "native": "tools/native.yaml",
    "mcp": "tools/mcp.yaml",
    "skills": "tools/skills.yaml",
    "rules": "tools/rules.yaml",
    "servers": "mcp/servers.yaml",
}


def default_config():
    """Use the repository policy while keeping real MCP connections disabled."""
    config = {name: yaml.safe_load((ROOT / "config" / path).read_text(encoding="utf-8"))
              for name, path in FILES.items()}
    config["mcp"]["enabled"] = False
    for server in config["servers"]["servers"].values():
        server["enabled"] = False
    return config


def write_config(config_dir, config):
    for name, entry in FILES.items():
        path = config_dir / entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(config[name], allow_unicode=True), encoding="utf-8")
    return config_dir


def install_policy(tmp_path, monkeypatch, config):
    from application import tool_policy as policy_module
    from sandbox import sandbox_manager

    policy = load_tool_policy(write_config(tmp_path / "config", config))
    monkeypatch.setattr(policy_module, "tool_policy", lambda: policy)
    monkeypatch.setattr(sandbox_manager, "tool_policy", lambda: policy)
    return policy


def declare_mcp(config, tool_id, *, server="example", remote="lookup", **metadata):
    config["mcp"]["tools"][tool_id] = {
        "enabled": True, "server": server, "remote_name": remote, **metadata,
    }
    config["rules"]["groups"]["mcp"]["tools"].append(tool_id)


def declare_skill(config, tool_id, path, *, enabled=True):
    config["skills"]["skills"][tool_id] = {"enabled": enabled, "path": path}
    config["rules"]["groups"]["skills"]["tools"].append(tool_id)
