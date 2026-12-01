"""Load the configured Instruction skills with their stable model tool IDs."""

import logging
from pathlib import Path

from yaml import YAMLError

from application.tool_policy import Skills, ToolPolicyError, skill_tool_id
from memory.quality_config import read_yaml
from sandbox.tools.skills.skillmd import parse_skillmd, skillmd_to_definition

logger = logging.getLogger("HpAgent.Skills")


def load_skill_definitions(config: Skills, project_root: Path) -> list[dict]:
    if not config.enabled:
        return []
    root = (project_root / config.root).resolve()
    definitions = []
    for tool_id, spec in config.skills.items():
        if not spec.enabled:
            continue
        path = (root / spec.path).resolve()
        if not path.is_relative_to(root):
            raise ToolPolicyError(f"skills.yaml: {tool_id} resolves outside the Skill root")
        try:
            if path.name == "SKILL.md":
                frontmatter, body = parse_skillmd(path)
                if "pipeline" in frontmatter:
                    definition = {"name": frontmatter["name"], "type": "pipeline"}
                else:
                    definition = skillmd_to_definition(frontmatter, body)
            else:
                definition = read_yaml(path, section=f"Skill {tool_id}")
                if not isinstance(definition, dict):
                    raise ValueError("expected a YAML mapping")
            name = definition.get("name")
            if (not isinstance(name, str) or skill_tool_id(name) != tool_id
                    or (spec.path.suffix == ".yaml" and name != spec.path.stem)):
                raise ValueError("Skill name does not match its configured ID")
            if definition.get("type") == "instruction" and any(
                not isinstance(definition.get(field, ""), str) for field in ("description", "body")
            ):
                raise ValueError("Instruction description and body must be text")
        except (OSError, UnicodeError, YAMLError):
            raise ToolPolicyError(f"skills.yaml: {tool_id} ({spec.path}): cannot read Skill file") from None
        except ValueError as exc:
            raise ToolPolicyError(f"skills.yaml: {tool_id} ({spec.path}): {exc}") from None
        if definition.get("type", "pipeline") != "instruction":
            logger.warning("Skipping non-instruction skill: %s", spec.path)
            continue
        definitions.append({**definition, "tool_id": tool_id})
    return definitions
