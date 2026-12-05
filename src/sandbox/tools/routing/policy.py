from collections.abc import Mapping, Sequence

from .models import (
    RegisteredTool,
    ScoredCandidate,
    ToolExposure,
    ToolRoutingConfigurationError,
)


class CandidatePolicy:
    @staticmethod
    def select_always(tools):
        return sorted(t.name for t in tools if t.routing.exposure is ToolExposure.ALWAYS)

    @staticmethod
    def select_front_doors(tools):
        families: dict[str, RegisteredTool] = {}
        for tool in tools:
            if tool.routing.exposure is not ToolExposure.FRONT_DOOR:
                continue
            family = tool.routing.front_door_family or tool.name
            current = families.get(family)
            if current is None or (
                (-tool.routing.front_door_priority, tool.name)
                < (-current.routing.front_door_priority, current.name)
            ):
                families[family] = tool
        selected = families.items()
        return [
            tool.name for family, tool in sorted(
                selected,
                key=lambda item: (-item[1].routing.front_door_priority, item[0], item[1].name),
            )
        ]

    @staticmethod
    def merge(*, always: list[str], front_doors: list[str], semantic: tuple[ScoredCandidate, ...], final_limit: int,
              domain_cores: Sequence[str] = (), bundles: Mapping[str, tuple[str, ...] | None] | None = None,
              skipped_bundles: dict[str, str] | None = None, preferred: Sequence[str] = ()) -> list[str]:
        reserved = list(dict.fromkeys([*always, *front_doors]))
        if len(reserved) > final_limit:
            raise ToolRoutingConfigurationError(
                "always/front-door reserved tools exceed final tool limit"
            )
        selected = dict.fromkeys(reserved)
        core_names = set(domain_cores)
        dependencies: dict[str, None] = {}
        ordinary: dict[str, None] = {}
        for name in (*domain_cores, *preferred, *(candidate.tool_name for candidate in semantic)):
            if name in selected:
                continue
            required = bundles.get(name, ()) if bundles is not None else ()
            additions = {} if required is None else dict.fromkeys(
                tool for tool in (name, *required) if tool not in selected
            )
            if required is None or len(selected) + len(additions) > final_limit:
                if skipped_bundles is not None and (name in core_names or required != ()):
                    skipped_bundles[name] = "dependency_unavailable" if required is None else "manifest_limit"
                continue
            selected.update(additions)
            if name in core_names:
                dependencies.update(dict.fromkeys(tool for tool in additions if tool != name))
            else:
                ordinary.update(additions)
        cores = [name for name in domain_cores if name in selected and name not in reserved]
        return list(dict.fromkeys([*reserved, *cores, *dependencies, *ordinary]))
