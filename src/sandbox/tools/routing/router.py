from collections.abc import Sequence

from .capability import CapabilityMatcher
from .domains import (
    dependency_bundles,
    domain_profiles,
    intent_documents,
    keyword_score,
    score_domains,
    scoring_texts,
)
from .main_intents import main_intent_tools
from .models import (
    ScoredCandidate,
    SemanticRetrievalResult,
    ToolExposure,
    ToolKind,
    ToolRetrievalError,
    ToolRoutingConfigurationError,
    ToolSelectionResult,
    retrieval_failure,
)
from .policy import CandidatePolicy
from .projector import ToolSchemaProjector


class ToolRouter:
    def __init__(self, registry, semantic_retriever=None, *, mcp_config=None,
                 semantic_fetch_limit: int = 10, hint_weight: float = .6, rrf_k: int = 60):
        self._registry = registry
        self._semantic = semantic_retriever
        self._mcp_config = mcp_config
        self._fetch_limit = semantic_fetch_limit
        self._hint_weight = hint_weight
        self._rrf_k = rrf_k
        self._capability = CapabilityMatcher()
        self._policy = CandidatePolicy()
        self._projector = ToolSchemaProjector()

    async def select(self, *, query: str, hints: Sequence[str], runtime, final_limit: int,
                     main_manifests=None) -> ToolSelectionResult:
        audit = {
            "mode": "capability_semantic_v2", "final_limit": final_limit,
            "rag_enabled": self._semantic is not None, "reasons": [],
            "ordinary_candidate_count": 0, "final_tools": [], "tools": [], "tool_count": 0,
        }
        try:
            return await self._select(query=query, hints=hints, runtime=runtime, final_limit=final_limit,
                                      audit=audit, main_manifests=main_manifests)
        except Exception as exc:
            error = retrieval_failure("selection", exc)
            audit.update(status="failed", final_tools=[], tools=[], tool_count=0)
            audit["reasons"].append({"stage": error.stage, "code": error.code})
            return ToolSelectionResult((), audit, "failed", error)

    async def _retrieve(self, query, allowed, audit, **options):
        try:
            result = await self._semantic.retrieve(
                query, allowed_tool_names=allowed, limit=self._fetch_limit, **options
            )
        except Exception as exc:
            error = retrieval_failure("semantic", exc)
            result = SemanticRetrievalResult(status="degraded" if error.recoverable else "failed", error=error)
        if result.status == "failed":
            raise result.error or ToolRetrievalError("semantic", "retrieval_failed")
        if result.status == "degraded":
            if result.error is None or not result.error.recoverable:
                raise result.error or ToolRetrievalError("semantic", "invalid_degradation")
            audit["reasons"].append({"stage": result.error.stage, "code": result.error.code})
        if any(item.tool_name not in allowed for item in result.candidates):
            raise PermissionError("semantic candidate is not allowed")
        if any(item.rank <= 0 for item in result.candidates):
            raise ValueError("semantic candidate rank must be positive")
        return result

    async def _route_domains(self, query, allowed, eligible, audit):
        config = self._mcp_config
        mcp_names = frozenset(name for name in allowed if eligible[name].kind is ToolKind.MCP)
        route = audit["mcp_routing"]
        if not (query and self._semantic and config.domains and mcp_names):
            return allowed, None, [], None

        specs = {name: config.tools[name] for name in sorted(eligible)
                 if eligible[name].kind is ToolKind.MCP and name in config.tools}
        profiles = domain_profiles(config.domains)
        keyword_scores = {name: keyword_score(query, domain) for name, domain in config.domains.items()}
        try:
            vectors, similarities = await self._semantic.prepare_domain_query(query, scoring_texts(profiles, specs))
        except Exception as exc:
            error = retrieval_failure("domain_embedding", exc)
            if not error.recoverable:
                raise error
            audit["reasons"].append({"stage": error.stage, "code": error.code})
            route["mode"] = "embedding_unavailable"
            return allowed - mcp_names, None, [], error

        scores = score_domains(config.domains, profiles, specs, keyword_scores, similarities)
        route["domain_scores"] = {
            domain: {key: round(value, 4) if isinstance(value, float) else value for key, value in score.items()}
            for domain, score in scores.items()
        }
        ranked = sorted(scores, key=lambda name: (-scores[name]["combined"], name))
        matched = [domain for domain in ranked if scores[domain]["admitted"]]
        route["matched_domains"] = matched
        if not matched:
            if any(score["recognized"] for score in scores.values()):
                route["mode"] = "intent_rejected"
                return allowed - mcp_names, vectors, [], None
            route["mode"] = "global_fallback"
            return allowed, vectors, [], None

        route["mode"] = "weighted"
        cores = []
        last_error = None
        for domain in matched:
            domain_specs = {name: spec for name, spec in specs.items() if spec.domain == domain and name in mcp_names}
            candidates = []
            if domain_specs:
                result = await self._retrieve(query, frozenset(domain_specs), audit, query_vectors=vectors,
                                              intent_documents=intent_documents(domain_specs))
                candidates = result.candidates
                last_error = result.error or last_error
            route["domain_candidates"][domain] = [
                {"tool": item.tool_name, "rank": item.rank, "score": item.score} for item in candidates
            ]
            if candidates:
                cores.append(candidates[0].tool_name)
        return allowed - mcp_names, vectors, cores, last_error

    async def _select(self, *, query, hints, runtime, final_limit, audit, main_manifests=None):
        if final_limit <= 0 or self._fetch_limit <= 0 or self._rrf_k < 0:
            raise ToolRoutingConfigurationError("tool limits must be positive and rrf_k nonnegative")
        all_tools = self._registry.list_registered()
        decisions = {t.name: self._capability.evaluate(t, runtime) for t in all_tools}
        eligible = {t.name: t for t in all_tools if decisions[t.name].eligible}
        active_tools = eligible
        preferred = []
        root_schemas = {}
        if main_manifests is not None:
            intents = main_intent_tools(query, runtime.resources)
            audit["main_intents"] = intents
            native = {name for name in intents if name in eligible and eligible[name].kind is ToolKind.NATIVE}
            active_tools = {name: tool for name, tool in eligible.items()
                            if tool.kind is not ToolKind.NATIVE or name in native}
            root_schemas = {tool["function"]["name"]: tool for tool in main_manifests
                            if tool["function"]["name"] in intents}
            preferred = [name for name in intents if name in native or name in root_schemas]
        always = self._policy.select_always(active_tools.values())
        front_doors = self._policy.select_front_doors(active_tools.values())
        # Validate mandatory capacity even when retrieval is down or no query is supplied.
        self._policy.merge(always=always, front_doors=front_doors, semantic=(), final_limit=final_limit)
        allowed = frozenset(t.name for t in active_tools.values() if t.name not in preferred and
                            t.routing.exposure in {ToolExposure.SEMANTIC, ToolExposure.FRONT_DOOR})
        fused: dict[str, float] = {}
        raw: list[ScoredCandidate] = []
        queries = [(query, 1.0)] if query else []
        queries.extend((hint, self._hint_weight) for hint in hints if hint)
        status = "success" if always or allowed or preferred else "no_eligible_tools"
        last_error = None
        vectors = None
        cores: list[str] = []
        bundles = {}
        skipped: dict[str, str] = {}
        if self._mcp_config is not None:
            audit["mcp_routing"] = {"mode": "not_applied", "matched_domains": [], "domain_scores": {},
                                    "domain_candidates": {}, "skipped_bundles": skipped}
            bundles = dependency_bundles(self._mcp_config.tools, eligible)
            allowed, vectors, cores, last_error = await self._route_domains(query, allowed, eligible, audit)
            if last_error is not None:
                status = "degraded"
        query_failed = last_error is not None and last_error.stage == "domain_embedding"
        fallback = self._semantic is None or not queries or query_failed
        if self._semantic is not None and allowed:
            for source_query, weight in queries:
                if query_failed and source_query == query:
                    continue
                options = {"query_vectors": vectors} if vectors is not None and source_query == query else {}
                result = await self._retrieve(source_query, allowed, audit, **options)
                if result.status == "degraded":
                    status, last_error = "degraded", result.error
                    # A reranker failure retains valid Chroma ranking. Other dependency
                    # failures use the current allowed set, merged by the same policy.
                    if not result.candidates:
                        fallback = True
                for item in result.candidates:
                    raw.append(item)
                    fused[item.tool_name] = fused.get(item.tool_name, 0.0) + weight / (self._rrf_k + item.rank)
        if fallback:
            raw = [ScoredCandidate(name, 0.0, rank, query) for rank, name in enumerate(sorted(allowed), 1)]
            fused = {item.tool_name: 1 / (self._rrf_k + item.rank) for item in raw}
        semantic = tuple(ScoredCandidate(name, max((x.score for x in raw if x.tool_name == name), default=0.0), rank, "fused", score) for rank, (name, score) in enumerate(sorted(fused.items(), key=lambda x: (-x[1], x[0])), 1))
        selected = self._policy.merge(always=always, front_doors=front_doors, semantic=semantic, final_limit=final_limit,
                                      domain_cores=cores, bundles=bundles, skipped_bundles=skipped, preferred=preferred)
        if self._mcp_config is not None:
            audit["mcp_routing"].update(
                core_tools=cores, selected_cores=[name for name in cores if name in selected],
                dependencies={name: bundles[name] for name in selected if name in bundles},
            )
        audit.update({
            "status": status,
            "runtime": {"surface": runtime.surface, "has_workspace": runtime.has_workspace, "has_run_file_scope": runtime.has_run_file_scope,
                "resources": [{"logical_name": r.logical_name, "scope": r.scope.value, "media_type": r.media_type, "extension": r.extension, "direction": r.direction} for r in runtime.resources]},
            "eligibility": {name: {"eligible": d.eligible, **({"reason": d.reason} if d.reason else {})} for name, d in decisions.items()},
            "always_candidates": always, "front_door_candidates": front_doors,
            "semantic_candidates": [{"tool": c.tool_name, "rank": c.rank, "score": c.score, "fused_score": c.fused_score} for c in semantic],
            "ordinary_candidate_count": len(selected),
            "final_tools": selected, "tools": selected, "tool_count": len(selected), "queries": [q for q, _ in queries][:5],
        })
        schemas = tuple(root_schemas[name] if name in root_schemas
                        else self._projector.project(self._registry.require(name)) for name in selected)
        return ToolSelectionResult(schemas, audit, status, last_error)
