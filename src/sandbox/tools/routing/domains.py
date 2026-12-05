"""Main MCP domain matching and manifest dependencies over eligible tools."""

import re
import unicodedata
from collections import deque
from collections.abc import Mapping, Set
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from application.tool_policy import McpDomain, McpTool


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


DOMAIN_THRESHOLD = 0.62
INTENT_THRESHOLD = 0.35
DEFAULT_KEYWORD_WEIGHT = 0.30


class DomainScore(TypedDict):
    keyword: float
    semantic: float
    intent: float
    combined: float
    admitted: bool
    recognized: bool


def keyword_score(query: str, domain: "McpDomain") -> float:
    text = _normalized(query)
    score = 0.0
    for keyword in domain.keywords:
        phrase, weight = (keyword, DEFAULT_KEYWORD_WEIGHT) if isinstance(keyword, str) else (
            keyword.text, keyword.weight
        )
        value = _normalized(phrase)
        if not value:
            continue
        matched = (re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text)
                   if value.isascii() else value in text)
        if matched:
            score = max(score, weight)
    for rule in domain.keyword_patterns:
        if re.search(rule.pattern, text, re.IGNORECASE):
            score = max(score, rule.weight)
    return score


def domain_profiles(domains: Mapping[str, "McpDomain"]) -> dict[str, str]:
    return {name: "\n".join((domain.description, *domain.examples)) for name, domain in domains.items()}


def scoring_texts(profiles: Mapping[str, str], tools: Mapping[str, "McpTool"]) -> list[str]:
    return list(dict.fromkeys([
        *profiles.values(),
        *(text for tool in tools.values() if tool.domain and tool.capability
          for text in (tool.capability, *tool.intent_examples)),
    ]))


def score_domains(
    domains: Mapping[str, "McpDomain"], profiles: Mapping[str, str], tools: Mapping[str, "McpTool"],
    keyword_scores: Mapping[str, float], similarities: Mapping[str, float],
) -> dict[str, DomainScore]:
    intents = dict.fromkeys(domains, 0.0)
    for tool in tools.values():
        if not tool.domain or not tool.capability:
            continue
        capability = similarities[tool.capability]
        intent = capability
        if tool.intent_examples:
            best_example = max(similarities[example] for example in tool.intent_examples)
            intent = 0.40 * capability + 0.60 * best_example
        intents[tool.domain] = max(intents[tool.domain], intent)

    result: dict[str, DomainScore] = {}
    for domain in domains:
        k, e, i = keyword_scores[domain], similarities[profiles[domain]], intents[domain]
        combined = 0.20 * k + 0.35 * e + 0.45 * i
        result[domain] = {
            "keyword": k, "semantic": e, "intent": i, "combined": combined,
            "admitted": combined >= DOMAIN_THRESHOLD and i >= INTENT_THRESHOLD,
            "recognized": k > 0 or max(e, i) >= DOMAIN_THRESHOLD,
        }
    return result


def dependency_bundles(tools: Mapping[str, "McpTool"], eligible: Set[str]) -> dict[str, tuple[str, ...] | None]:
    bundles: dict[str, tuple[str, ...] | None] = {}
    for name, tool in tools.items():
        if name not in eligible or not tool.depends_on:
            continue
        pending = deque(tool.depends_on)
        dependencies: dict[str, None] = {}
        while pending:
            dependency = pending.popleft()
            if dependency not in eligible:
                bundles[name] = None
                break
            if dependency not in dependencies:
                dependencies[dependency] = None
                pending.extend(tools[dependency].depends_on)
        else:
            bundles[name] = tuple(dependencies)
    return bundles


def intent_documents(tools: Mapping[str, "McpTool"]) -> dict[str, str]:
    return {
        name: "\n".join((f"业务能力：{tool.capability}", *(f"适用请求：{example}" for example in tool.intent_examples)))
        for name, tool in tools.items()
    }
