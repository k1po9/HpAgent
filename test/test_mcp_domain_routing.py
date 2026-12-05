"""Exercise Main MCP routing with the real policy loader, router and retrieval pipeline."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool
from support.tool_config import default_config, install_policy

from application.tool_policy import McpDomain, McpTools
from resources.reranker import RerankResult
from sandbox.sandbox_manager import SandboxManager
from sandbox.tools.retriever import ToolRetriever
from sandbox.tools.routing.domains import (
    domain_profiles,
    keyword_score,
    score_domains,
    scoring_texts,
)
from sandbox.tools.routing.models import ScoredCandidate
from sandbox.tools.routing.policy import CandidatePolicy

RAIL = "mcp__12306__"
MAP = "mcp__amap_maps__"
DIRECT = RAIL + "get_tickets"
TRANSFER = RAIL + "get_interline_tickets"
STATION = RAIL + "get_station_code_by_names"
DATE = RAIL + "get_current_date"
DRIVING = MAP + "maps_direction_driving"
GEOCODE = MAP + "maps_geo"
NEWS = "mcp__real_time_news__weibo_news"


class Embedding:
    def __init__(self):
        self.calls = []

    async def embed(self, texts):
        self.calls.append(texts)
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text):
        if text.startswith("通过铁路 12306"):
            return [0.75, 0., 0., (1 - 0.75 ** 2) ** 0.5, 0.]
        if "小说" in text:
            return [0., 0., 0., 1., 0.]
        if "热榜" in text and "驾车" in text:
            return [0., 0.60, 0.80, 0., 0.]
        if any(term in text for term in ("地理坐标", "地理编码")):
            return [0., 0., 0., 0., -1.]
        if any(term in text for term in ("驾车", "开车", "高德")):
            return [0., 1., 0., 0., 0.]
        if any(term in text for term in ("高铁", "铁路", "站码", "火车", "12306", "A to B by express")):
            return [1., 0., 0., 0., 0.]
        if any(term in text for term in ("新闻", "热榜", "热搜")):
            return [0., 0., 1., 0., 0.]
        return [0., 0., 0., 0., 1.] if text == "这里怎么弄" else [0., 0., 0., 0., -1.]


class Index:
    def __init__(self):
        self.pools = []

    async def query(self, _embedding, _vectors, *, n_results, where):
        pool = where["tool_name"]["$in"]
        self.pools.append(set(pool))
        order = [TRANSFER, DIRECT, NEWS, DRIVING, GEOCODE]
        names = sorted(pool, key=lambda name: order.index(name) if name in order else len(order))[:n_results]
        return {"ids": [names], "distances": [[0.4] * len(names)], "documents": [names]}


class Ranker:
    async def rerank(self, query, documents, *, top_n):
        preferred = TRANSFER if "中转" in query else DIRECT
        preferred_tools = {preferred, DRIVING, NEWS}
        assert any("业务能力：" in doc for doc in documents)
        if any(doc.startswith(DIRECT) for doc in documents):
            assert any(doc.startswith(DIRECT) and "适用请求：" in doc for doc in documents)
        indices = sorted(range(len(documents)),
                         key=lambda i: documents[i].splitlines()[0] not in preferred_tools)
        return [RerankResult(i, 0.8 if documents[i].splitlines()[0] in preferred_tools else 0.1)
                for i in indices[:top_n]]


async def configured_manager(tmp_path, monkeypatch, *, dependency_status="enabled", sign_on=True):
    config = default_config()
    config["mcp"]["enabled"] = True
    tool_ids = (DIRECT, TRANSFER, STATION, DATE, DRIVING, GEOCODE, NEWS)
    for name in tool_ids:
        server = config["mcp"]["tools"][name]["server"]
        config["servers"]["servers"][server]["enabled"] = True
    if dependency_status == "disabled":
        config["mcp"]["tools"][STATION]["enabled"] = False
    if dependency_status == "unauthorized":
        config["rules"]["groups"]["mcp"]["tools"].remove(STATION)
        config["rules"]["groups"]["delegation"]["tools"].append(STATION)
    policy = install_policy(tmp_path, monkeypatch, config)

    def placeholder():
        return "offline tool"

    tools = [StructuredTool.from_function(placeholder, name=name, description=name)
             for name in tool_ids]
    mcp = SimpleNamespace(get_cached_tools=lambda: tools,
                          is_tool_available=lambda name: sign_on or name != STATION)
    embedding = Embedding()
    index = Index()
    retriever = ToolRetriever(index, embedding, Ranker())
    tools_for_cache = {name: spec for name, spec in policy.mcp.tools.items() if policy.allows("main", name)}
    await retriever.warm_domain_profiles(scoring_texts(domain_profiles(policy.mcp.domains), tools_for_cache))
    embedding.calls.clear()
    manager = SandboxManager(
        native_tools_enabled=False, file_tools_enabled=True, nsjail_enabled=False,
        mcp_manager=mcp, retriever=retriever,
    )
    manager.create_execution_sandbox("test", str(tmp_path), session_context={
        "source_kind": "chat", "channel_type": "web",
    })
    return manager, index, embedding


@pytest.mark.parametrize(("request_text", "domains", "tools"), [
    ("查北京到上海的直达高铁票", ["transport.rail"], [DIRECT, STATION, DATE]),
    ("北京到上海的高铁请查中转换乘", ["transport.rail"], [TRANSFER, STATION, DATE]),
    ("北京南到上海虹桥明天高铁余票", ["transport.rail"], [DIRECT, STATION, DATE]),
    ("用高德查驾车路线", ["maps.routes"], [DRIVING, GEOCODE]),
    ("先查新闻热榜再用高德查驾车路线", ["news.trending", "maps.routes"], [NEWS, DRIVING, GEOCODE]),
    ("A to B by express", ["transport.rail"], [DIRECT, STATION, DATE]),
])
async def test_main_domain_manifest(tmp_path, monkeypatch, request_text, domains, tools):
    manager, index, embedding = await configured_manager(tmp_path, monkeypatch)
    try:
        sandbox = manager.get_sandbox_for_execution("test")
        result = await sandbox.select_tools(request_text, top_k=3)
        assert result.status == "success"
        assert [schema["function"]["name"] for schema in result.tool_schemas] == tools
        assert result.audit["mcp_routing"]["matched_domains"] == domains
        assert len(embedding.calls) == 1
        assert embedding.calls == [[request_text]]
        assert result.audit["mcp_routing"]["mode"] == "weighted"
        if domains == ["maps.routes"]:
            assert index.pools == [{DRIVING}]
        if "transport.rail" in domains:
            assert index.pools == [{DIRECT, TRANSFER, STATION, DATE}]
    finally:
        manager.close()


@pytest.mark.parametrize(("state", "connected", "limit", "reason"), [
    ("disabled", True, 3, "dependency_unavailable"),
    ("unauthorized", True, 3, "dependency_unavailable"),
    ("enabled", False, 3, "dependency_unavailable"),
    ("enabled", True, 2, "manifest_limit"),
])
async def test_incomplete_bundle_never_exposes_core(tmp_path, monkeypatch, state, connected, limit, reason):
    manager, _, _ = await configured_manager(tmp_path, monkeypatch, dependency_status=state, sign_on=connected)
    try:
        sandbox = manager.get_sandbox_for_execution("test")
        result = await sandbox.select_tools("查北京到上海的直达高铁票", top_k=limit)
        assert result.audit["tools"] == []
        assert result.audit["mcp_routing"]["skipped_bundles"] == {DIRECT: reason}
    finally:
        manager.close()


async def test_ambiguous_request_uses_global_candidates_with_complete_bundle(tmp_path, monkeypatch):
    manager, index, _ = await configured_manager(tmp_path, monkeypatch)
    try:
        sandbox = manager.get_sandbox_for_execution("test")
        result = await sandbox.select_tools("这里怎么弄", top_k=3)
        assert result.audit["mcp_routing"]["mode"] == "global_fallback"
        assert index.pools == [{DIRECT, TRANSFER, STATION, DATE, DRIVING, GEOCODE, NEWS}]
        assert result.audit["tools"] == [TRANSFER, STATION, DATE]
    finally:
        manager.close()


@pytest.mark.parametrize(("query", "keyword"), [
    ("以高铁为背景写小说", 0.3),
    ("把列车作为小说背景", 0.0),
    ("写一段以高铁为背景的小说，不需要查询车票", 0.3),
])
async def test_topic_without_tool_intent_does_not_enter_global_fallback(tmp_path, monkeypatch, query, keyword):
    manager, index, embedding = await configured_manager(tmp_path, monkeypatch)
    try:
        result = await manager.get_sandbox_for_execution("test").select_tools(query, top_k=3)
        route = result.audit["mcp_routing"]
        assert route["mode"] == "intent_rejected"
        assert route["domain_scores"]["transport.rail"]["keyword"] == keyword
        assert route["domain_scores"]["transport.rail"]["intent"] == 0
        assert route["domain_scores"]["transport.rail"]["recognized"]
        assert not result.tool_schemas
        assert index.pools == []
        assert embedding.calls == [[query]]
    finally:
        manager.close()


async def test_unavailable_scoring_does_not_retry_request_vector_or_reintroduce_mcp(tmp_path, monkeypatch):
    manager, index, embedding = await configured_manager(tmp_path, monkeypatch)

    async def fail_embed(texts):
        embedding.calls.append(texts)
        raise ConnectionError("test")

    monkeypatch.setattr(embedding, "embed", fail_embed)
    try:
        result = await manager.get_sandbox_for_execution("test").select_tools("查高铁余票", top_k=3)
        assert result.status == "degraded"
        assert result.audit["mcp_routing"]["mode"] == "embedding_unavailable"
        assert not result.tool_schemas and not index.pools
        assert embedding.calls == [["查高铁余票"]]
    finally:
        manager.close()


def test_weighted_keywords_use_strongest_match_and_validate_patterns():
    domain = McpDomain.model_validate({
        "name": "铁路", "description": "查询余票", "keywords": ["铁路", {"text": "余票", "weight": 0.7}],
        "keyword_patterns": [{"pattern": "查.*余票", "weight": 1}],
    })
    assert keyword_score("铁路", domain) == 0.3
    assert keyword_score("铁路余票余票", domain) == 0.7
    assert keyword_score("查铁路余票", domain) == 1
    for pattern, weight in [("(", 0.5), ("查", 1.1), ("查", -0.1)]:
        with pytest.raises(ValueError):
            McpDomain.model_validate({
                "name": "铁路", "description": "查询余票",
                "keyword_patterns": [{"pattern": pattern, "weight": weight}],
            })


def test_weighted_score_uses_best_example_and_best_eligible_tool():
    domains = {"rail": McpDomain(name="Rail", description="profile")}
    profiles = domain_profiles(domains)
    tools = McpTools.model_validate({
        "enabled": True, "domains": domains, "tools": {
            "first": {"enabled": True, "server": "x", "remote_name": "a", "domain": "rail",
                      "capability": "first capability", "intent_examples": ["low", "high"]},
            "second": {"enabled": True, "server": "x", "remote_name": "b", "domain": "rail",
                       "capability": "second capability"},
        },
    }).tools
    vectors = {"profile": 0.7, "first capability": 0.4, "second capability": 0.74, "low": 0.1, "high": 0.9}
    scores = score_domains(domains, profiles, tools, {"rail": 0.4}, vectors)["rail"]
    assert scores["intent"] == pytest.approx(0.74)  # No examples uses the second capability in full.
    assert scores["combined"] == pytest.approx(0.658)
    assert scores["admitted"]
    scores = score_domains(domains, profiles, {"first": tools["first"]}, {"rail": 0.4}, vectors)["rail"]
    assert scores["intent"] == pytest.approx(0.7)
    vectors.update(profile=1, low=0.34, high=0.34)
    scores = score_domains(domains, profiles, {"first": tools["first"]}, {"rail": 1}, vectors)["rail"]
    assert scores["intent"] == pytest.approx(0.364)
    assert scores["admitted"]
    vectors["first capability"] = 0.34
    scores = score_domains(domains, profiles, {"first": tools["first"]}, {"rail": 1}, vectors)["rail"]
    assert scores["combined"] >= 0.62 and scores["intent"] < 0.35
    assert not scores["admitted"]
    vectors.update({"profile": 0.75, "second capability": 0.35})
    scores = score_domains(domains, profiles, {"second": tools["second"]}, {"rail": 1}, vectors)["rail"]
    assert scores["combined"] == pytest.approx(0.62) and scores["admitted"]


async def test_scoring_cache_embeds_profiles_before_requests_and_only_once():
    embedding = Embedding()
    retriever = ToolRetriever(Index(), embedding)
    await retriever.warm_domain_profiles(["通过铁路 12306", "铁路工具"])
    for query in ("A to B by express", "高铁余票"):
        vectors, scores = await retriever.prepare_domain_query(query, ["通过铁路 12306", "铁路工具"])
        assert vectors == [[1, 0, 0, 0, 0]]
        assert scores == pytest.approx({"通过铁路 12306": 0.75, "铁路工具": 1.0})
    assert embedding.calls == [["通过铁路 12306", "铁路工具"], ["A to B by express"], ["高铁余票"]]


async def test_work_keeps_existing_global_route(tmp_path, monkeypatch):
    manager, index, _ = await configured_manager(tmp_path, monkeypatch)
    try:
        manager.create_execution_sandbox("work", str(tmp_path), session_context={"source_kind": "work"})
        sandbox = manager.get_sandbox_for_execution("work")
        result = await sandbox.select_tools("查北京到上海的直达高铁票", top_k=3)
        assert "mcp_routing" not in result.audit
        assert result.audit["tools"] == [TRANSFER, DIRECT, NEWS]
        assert index.pools == [{DIRECT, TRANSFER, STATION, DATE, DRIVING, GEOCODE, NEWS}]
    finally:
        manager.close()


@pytest.mark.parametrize("dependencies", [["missing"], ["child", "child"], ["core"]])
def test_invalid_dependency_config_is_rejected(dependencies):
    base = {"enabled": True, "server": "fixture", "remote_name": "fixture"}
    with pytest.raises(ValueError, match="dependencies|duplicate|cycle"):
        McpTools.model_validate({"enabled": True, "tools": {
            "core": {**base, "depends_on": dependencies}, "child": base,
        }})


def test_transitive_cycle_is_rejected():
    base = {"enabled": True, "server": "fixture", "remote_name": "fixture"}
    with pytest.raises(ValueError, match="cycle"):
        McpTools.model_validate({"enabled": True, "tools": {
            "one": {**base, "depends_on": ["two"]}, "two": {**base, "depends_on": ["one"]},
        }})


@pytest.mark.parametrize(("changes", "message"), [
    ({"domain": "missing", "capability": "a"}, "unknown MCP domain"),
    ({"domain": "known"}, "requires capability"),
])
def test_domain_config_is_validated(changes, message):
    with pytest.raises(ValueError, match=message):
        McpTools.model_validate({"enabled": True, "domains": {
            "known": {"name": "Known", "description": "Known domain"},
        }, "tools": {"core": {"enabled": True, "server": "fixture", "remote_name": "fixture", **changes}}})


def test_recursive_shared_dependency_and_manifest_priority():
    from sandbox.tools.routing.domains import dependency_bundles

    specs = {name: SimpleNamespace(depends_on=deps) for name, deps in {
        "one": ("middle",), "two": ("leaf",), "middle": ("leaf",), "leaf": (),
    }.items()}
    bundles = dependency_bundles(specs, set(specs))
    assert bundles == {"one": ("middle", "leaf"), "two": ("leaf",), "middle": ("leaf",)}
    assert CandidatePolicy.merge(
        always=["fixed"], front_doors=["entry"], domain_cores=["one", "two"], bundles=bundles,
        semantic=(ScoredCandidate("ordinary", 1, 1, ""),), final_limit=7,
    ) == ["fixed", "entry", "one", "two", "middle", "leaf", "ordinary"]
