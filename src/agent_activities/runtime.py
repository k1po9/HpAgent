"""Model/tool/context capability Activities for durable Agent workflows."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NoReturn, cast
from uuid import UUID

from temporalio import activity
from temporalio.exceptions import ApplicationError

from actions.contracts import (
    ActionCapability,
    ActionRequest,
    ActionResult,
    iter_result_json,
    result_preview,
    result_references,
)
from actions.runtime import ActionRuntime
from agent_workflows.contracts import (
    AGENT_SCHEMA_VERSION,
    ApprovalStatusInput,
    ApprovalStatusResult,
    CompactToolCall,
    ContextBootstrapInput,
    ContextBootstrapResult,
    FinalizeResultInput,
    ModelDecisionInput,
    ModelDecisionResult,
    PlanEvaluationInput,
    PlanEvaluationResult,
    PlanningInput,
    PlanningResult,
    PlanStep,
    ToolExecutionInput,
    ToolExecutionResult,
)
from application.execution_contracts import StableExecutionFailure
from application.main_response import RESPOND
from application.prompt_catalog import agent_prompt
from application.prompt_clock import current_time_line
from application.time_context import format_time_context
from application.tool_policy import ToolPolicyError, agent_role, tool_policy
from brain.contracts import BrainCapability
from common.agent_policy import AgentPolicy
from common.logging import exception_fields, log_event
from resources.model_budget_context import model_budget_scope
from resources.model_governance_errors import classify_model_governance_failure
from resources.run_budget import RunBudgetExhausted
from run_domain.execution import StaleFencingToken, TranscriptVersionConflict
from sandbox.tools.routing.models import ToolRetrievalError, ToolRoutingConfigurationError
from tracing import (
    model_observation_metadata,
    trace_end,
    trace_node_id,
    trace_start,
)

from .context_contracts import ExecutionContextBindings
from .fencing import fenced_activity
from .side_effects import (
    FaultInjector,
    NoopFaultInjector,
    ReconcileOutcome,
    ToolSideEffectReconciler,
    UnsupportedToolSideEffectReconciler,
    normalize_side_effect_class,
)
from .store import AgentDataStore

context_logger = logging.getLogger("HpAgent.AgentContextActivity")
model_logger = logging.getLogger("HpAgent.ModelDecisionActivity")
tool_logger = logging.getLogger("HpAgent.ToolExecutionActivity")
plan_logger = logging.getLogger("HpAgent.PlanningActivity")


class DurableAgentActivities:
    """Dependency-injected Activity collection; instances never cross History."""

    def __init__(
        self,
        *,
        store: AgentDataStore,
        loader: Any,
        brain: BrainCapability,
        actions: ActionCapability,
        event_factory: Any,
        resource_prep: Any,
        lifecycle: Any,
        run_budget: Any = None,
        output_publisher: Any = None,
        capabilities: Any = None,
        web_tools: Any = None,
        reconciler: ToolSideEffectReconciler | None = None,
        fault_injector: FaultInjector | None = None,
        approval_service: Any = None,
        context_bindings: ExecutionContextBindings,
        default_timezone: str = AgentPolicy.default_timezone,
    ) -> None:
        self.context_bindings = context_bindings
        from zoneinfo import ZoneInfo

        ZoneInfo(default_timezone)
        self.default_timezone = default_timezone
        self.store = store
        self.loader = loader
        self.brain = brain
        self.actions = actions
        self.event_factory = event_factory
        self.resource_prep = resource_prep
        self.lifecycle = lifecycle
        self.run_budget = run_budget
        self.output_publisher = output_publisher
        self.capabilities = capabilities
        self.web_tools = web_tools
        self.reconciler = reconciler or UnsupportedToolSideEffectReconciler()
        self.fault_injector = fault_injector or NoopFaultInjector()
        self.approval_service = approval_service

    def _publish_tool_raw(self, request, raw, size):
        """Reuse immutable Run outputs, under the Activity's existing fence."""
        from storage.tenant_file_store import FileTooLarge
        from workspace.file_scope import RunFileScope

        self.store.validate_and_renew_lease(request.account_id, request.run_id, request.lease_token)
        if size > self.output_publisher.store.max_bytes:
            raise FileTooLarge()
        identity = hashlib.sha256(request.operation_id.encode()).hexdigest()
        operation = f'tool-raw:{identity}'
        name = f'tool-result-{identity}.json'
        amounts = {'bytes_written': size, 'output_file_bytes': size}
        self.run_budget.reserve(UUID(request.run_id), operation, amounts, enforce_limits=True)
        try:
            with TemporaryDirectory(prefix='hpagent-tool-result-') as root:
                base = Path(root)
                for directory in ('inputs', 'scratch', 'outputs'):
                    (base / directory).mkdir()
                scope = RunFileScope(UUID(request.run_id), base / 'inputs', base / 'scratch',
                                     base / 'outputs', ())
                with (scope.outputs_root / name).open('w', encoding='utf-8') as stream:
                    stream.writelines(iter_result_json(raw))
                published = self.output_publisher.publish(
                    scope, operation, name, 'application/json', encoding='utf-8')
        except Exception:
            # Bytes may have reached the immutable store even if its ACK failed.
            # Keep conservative accounting and never repeat the executed tool.
            self.run_budget.settle(UUID(request.run_id), operation, amounts, 'estimated')
            raise
        self.run_budget.settle(UUID(request.run_id), operation, amounts, 'measured')
        return published

    @activity.defn(name="file_action_approval_status_activity")
    async def file_action_approval_status(
        self, request: ApprovalStatusInput,
    ) -> ApprovalStatusResult:
        self._check_schema(request.schema_version)
        if self.approval_service is None:
            raise ApplicationError(
                "approval service unavailable", non_retryable=True
            )
        approval = await asyncio.to_thread(
            self.approval_service.authoritative_status,
            UUID(request.account_id), UUID(request.run_id), request.operation_id,
            UUID(request.approval_id),
        )
        status = "approved" if approval.status == "consumed" else approval.status
        return ApprovalStatusResult(
            AGENT_SCHEMA_VERSION, str(approval.approval_id), approval.operation_id, status
        )

    @staticmethod
    def _attempt() -> int:
        try:
            return int(activity.info().attempt)
        except RuntimeError:
            return 1

    @staticmethod
    def _heartbeat(**details: object) -> None:
        try:
            activity.heartbeat({"schema_version": 1, **details})
        except RuntimeError:
            pass

    async def _mark_uncertain_side_effect(
        self,
        request: ToolExecutionInput,
        fields: dict[str, Any],
        *,
        original_error_code: str,
        event: str = "tool_side_effect_uncertain",
        status: str = "failed",
        reason: str = "non_idempotent_side_effect_may_have_executed",
    ) -> None:
        """Persist an uncertain non-idempotent side effect before propagating."""
        await asyncio.to_thread(
            self.store.mark_operation_uncertain,
            request.operation_id,
            "tool_side_effect_uncertain",
        )
        log_event(
            tool_logger,
            logging.ERROR,
            event,
            "tool",
            **fields,
            status=status,
            error_code="tool_side_effect_uncertain",
            original_error_code=original_error_code,
            reason=reason,
        )

    async def _raise_uncertain_side_effect(
        self,
        request: ToolExecutionInput,
        fields: dict[str, Any],
        *,
        original_error_code: str,
        cause: BaseException | None = None,
    ) -> NoReturn:
        """Persist and expose the safety failure instead of its technical cause."""
        await self._mark_uncertain_side_effect(
            request,
            fields,
            original_error_code=original_error_code,
        )
        error = ApplicationError(
            "工具副作用状态无法安全确认。",
            type="tool_side_effect_uncertain",
            non_retryable=True,
        )
        if cause is not None:
            raise error from cause
        raise error

    async def _tool_heartbeat_loop(self, request: ToolExecutionInput) -> None:
        while True:
            self._heartbeat(
                run_id=request.run_id,
                activity_kind="tool_execution",
                phase="executing",
                turn=request.turn,
                operation_id=request.operation_id,
                tool=request.tool_call.name,
                step_id=request.step_id,
            )
            await asyncio.sleep(15)

    @staticmethod
    def _check_schema(value: int) -> None:
        if value != AGENT_SCHEMA_VERSION:
            raise ApplicationError("unsupported Agent Activity schema", non_retryable=True)

    @staticmethod
    def _correlation(request: Any) -> dict[str, Any]:
        context = getattr(request, "context", None)
        chat = context.chat if context is not None else None
        return {
            "run_id": request.run_id,
            "execution_id": request.execution_id,
            "account_id": getattr(request, "account_id", None),
            "conversation_id": chat.conversation_id if chat else None,
            "session_id": chat.session_id if chat else None,
            "surface": context.surface if context else None,
            "strategy": getattr(request, "strategy", None),
            "plan_id": getattr(request, "plan_id", None),
            "plan_version": getattr(request, "plan_version", None),
            "step_id": getattr(request, "step_id", None),
            "turn": getattr(request, "turn", None),
            "operation_id": getattr(request, "operation_id", None),
            "activity_attempt": getattr(request, "execution_attempt", DurableAgentActivities._attempt()),
            "lease_token": getattr(request, "lease_token", None),
        }

    @staticmethod
    def _decision_from_payload(payload: dict[str, Any]) -> ModelDecisionResult:
        return ModelDecisionResult(
            schema_version=int(payload["schema_version"]),
            operation_id=str(payload["operation_id"]),
            decision_type=cast(Any, str(payload["decision_type"])),
            decision_ref=str(payload["decision_ref"]),
            tool_calls=tuple(CompactToolCall(**item) for item in payload.get("tool_calls", [])),
            transcript_version=int(payload["transcript_version"]),
            stop_reason=str(payload.get("stop_reason", "")),
            display_summary=str(payload.get("display_summary", "")),
        )

    @asynccontextmanager
    async def _workspace(self, request: Any):
        from agent_activities.control import TemporalActivityControl

        control = TemporalActivityControl()
        async with self.resource_prep.lease_for_run(
            __import__("uuid").UUID(request.account_id),
            __import__("uuid").UUID(request.run_id),
            control,
        ):
            yield

    @activity.defn(name="context_bootstrap_activity")
    @fenced_activity
    async def context_bootstrap(self, request: ContextBootstrapInput) -> ContextBootstrapResult:
        self._check_schema(request.schema_version)
        await asyncio.to_thread(
            self.store.validate_and_renew_lease, request.account_id, request.run_id, request.lease_token,
            request.execution_id,
        )
        started = time.monotonic()
        fields = self._correlation(request)
        events = self.event_factory.for_run(request.run_id)
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        context_node_id = trace_node_id(
            request.run_id, "context_assembly", request.operation_id
        )
        memory_node_id = trace_node_id(
            request.run_id, "memory_recall", request.operation_id
        )
        rewrite_node_id = trace_node_id(
            request.run_id, "memory_query_rewrite", request.operation_id
        )
        await trace_start(
            events,
            root_node_id,
            None,
            "AgentExecution",
            "agent",
            {"strategy": request.strategy, "surface": request.context.surface},
        )
        await trace_start(
            events,
            context_node_id,
            root_node_id,
            "ContextAssembly",
            "context",
            {"operation_id": request.operation_id},
        )
        log_event(context_logger, logging.INFO, "context_bootstrap_started", "context", **fields, status="started")
        if int(fields["activity_attempt"]) > 1:
            log_event(context_logger, logging.WARNING, "activity_retry_detected", "context", **fields, status="retrying")
        previous = await asyncio.to_thread(
            self.store.begin_operation, request.operation_id, request.run_id, "context"
        )
        if previous is not None:
            log_event(context_logger, logging.INFO, "operation_deduplicated", "context", **fields, status="deduplicated")
            await trace_end(
                events, context_node_id, "completed", {"deduplicated": True}
            )
            await events.close()
            return ContextBootstrapResult(**previous)
        try:
            policy = await asyncio.to_thread(self.store.agent_policy, request.run_id)
            loaded = await self.loader.load(request.run_id)
            self.context_bindings.validate_loaded(request, loaded)
            messages = list(loaded.context)
            memory_count = 0
            if loaded.context_provider is not None:
                await trace_start(
                    events,
                    rewrite_node_id,
                    context_node_id,
                    "MemoryQueryRewrite",
                    "llm",
                    {"model_selector": "fast"},
                )
                try:
                    with model_budget_scope(
                        request.account_id, request.run_id,
                        f"{request.operation_id}:memory-rewrite",
                        phase="memory_query_rewrite",
                        execution_attempt=request.execution_attempt,
                    ):
                        recall_query, rewrite_context = await self.brain.rewrite_recall_query(
                            user_content=loaded.user_content,
                            group_context_text=loaded.group_context_text,
                            sender_name=loaded.sender_name,
                        )
                except Exception as exc:
                    await trace_end(
                        events,
                        rewrite_node_id,
                        "failed",
                        {"error_code": type(exc).__name__},
                    )
                    raise
                await trace_end(
                    events,
                    rewrite_node_id,
                    "completed",
                    {"model_invoked": rewrite_context is not None},
                )
                await trace_start(
                    events,
                    memory_node_id,
                    context_node_id,
                    "MemoryRecall",
                    "memory",
                )
                try:
                    memories = await loaded.context_provider.recall_long_term(recall_query)
                    memory_count = len(memories)
                    messages = list(loaded.context_provider.compose(memories))
                except Exception as exc:
                    await trace_end(
                        events,
                        memory_node_id,
                        "failed",
                        {"error_code": getattr(exc, "code", type(exc).__name__)},
                    )
                    raise
                await trace_end(
                    events,
                    memory_node_id,
                    "completed",
                    {"memory_count": memory_count},
                )
            else:
                await trace_start(
                    events,
                    memory_node_id,
                    context_node_id,
                    "MemoryRecall",
                    "memory",
                )
                await trace_end(
                    events, memory_node_id, "completed", {"memory_count": 0}
                )
            started_at = await asyncio.to_thread(self.store.context_started_at, request.operation_id)
            time_context = format_time_context(
                started_at, policy.default_timezone if policy else self.default_timezone, (loaded.metadata or {}).get("trigger_created_at", "")
            )
            if messages and messages[0].get("role") == "system":
                messages[0] = {**messages[0], "content": messages[0]["content"] + "\n\n" + time_context}
            else:
                messages.insert(0, {"role": "system", "content": time_context})
            transcript_id = f"agent-transcript:{request.execution_id}"
            version = await asyncio.to_thread(
                self.store.create_transcript,
                transcript_id=transcript_id,
                run_id=request.run_id,
                account_id=request.account_id,
                **self.context_bindings.transcript_context(request),
                messages=messages,
                operation_id=request.operation_id,
            )
            result = ContextBootstrapResult(
                AGENT_SCHEMA_VERSION,
                transcript_id,
                version,
                f"transcript:{transcript_id}:{version}",
            )
            await trace_end(
                events,
                context_node_id,
                "completed",
                {"message_count": len(messages), "memory_count": memory_count},
            )
        except Exception as exc:
            governance = classify_model_governance_failure(exc)
            code = (
                governance.code
                if governance is not None
                else exc.code
                if isinstance(exc, StableExecutionFailure)
                else "context_build_failed"
            )
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, code)
            await trace_end(
                events, context_node_id, "failed", {"error_code": code}
            )
            log_event(context_logger, logging.ERROR, "context_bootstrap_failed", "context", **fields, status="failed", error_code=code)
            if isinstance(exc, ApplicationError):
                raise
            if governance is not None:
                raise ApplicationError(
                    governance.safe_message, type=governance.code, non_retryable=True
                ) from exc
            raise ApplicationError(
                "上下文构建失败。",
                type=code,
                non_retryable=isinstance(exc, StableExecutionFailure),
            ) from exc
        finally:
            await events.close()
        log_event(context_logger, logging.INFO, "context_bootstrap_completed", "context", **fields, status="success", elapsed_ms=round((time.monotonic() - started) * 1000), transcript_version=version)
        return result

    @activity.defn(name="model_decision_activity")
    @fenced_activity
    async def model_decision(self, request: ModelDecisionInput) -> ModelDecisionResult:
        self._check_schema(request.schema_version)
        started = time.monotonic()
        fields = self._correlation(request)
        events = self.event_factory.for_run(request.run_id)
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        model_node_id = trace_node_id(request.run_id, "llm_call", request.operation_id)
        model_phase = (
            "synthesis"
            if request.final_only and request.plan_id
            else "forced_final"
            if request.final_only
            else "plan_step"
            if request.plan_id and request.step_id
            else "decision"
        )
        await trace_start(
            events,
            model_node_id,
            root_node_id,
            "LLMCall",
            "llm",
            {
                "operation_id": request.operation_id,
                "turn": request.turn,
                "phase": model_phase,
                "model_selector": "chat",
            },
        )
        log_event(model_logger, logging.INFO, "model_decision_started", "model", **fields, status="started")
        if int(fields["activity_attempt"]) > 1:
            log_event(model_logger, logging.WARNING, "activity_retry_detected", "model", **fields, status="retrying")
        previous = await asyncio.to_thread(
            self.store.begin_operation, request.operation_id, request.run_id,
            "synthesis" if request.final_only and request.plan_id else "model",
        )
        if previous is not None:
            log_event(model_logger, logging.INFO, "operation_deduplicated", "model", **fields, status="deduplicated", result_ref=previous.get("decision_ref"))
            result = self._decision_from_payload(previous)
            if previous.get('response_action'):
                result = await self._main_response(request, previous)
            await trace_end(
                events,
                model_node_id,
                "completed",
                {"deduplicated": True, "stop_reason": result.stop_reason},
            )
            await events.close()
            return result
        trace_status = "failed"
        trace_metadata: dict[str, Any] = {"error_code": "model_unavailable"}
        try:
            await asyncio.to_thread(
                self.store.validate_and_renew_lease,
                request.account_id,
                request.run_id,
                request.lease_token,
            )
            messages, actual_version = await asyncio.to_thread(
                self.store.load_messages, request.transcript_id
            )
            if actual_version != request.transcript_version:
                raise TranscriptVersionConflict("model input transcript version changed")
            model_messages = list(messages)
            if request.objective:
                objective_message = {
                    "role": "system",
                    "content": agent_prompt("step_execution") + request.objective,
                }
                position = 1 if model_messages and model_messages[0].get("role") == "system" else 0
                model_messages.insert(position, objective_message)
            if request.plan_id and request.step_id:
                await events.progress("executing_step", "正在执行计划步骤。")
            elif request.plan_id and request.final_only:
                await events.progress("synthesizing", "正在汇总计划结果。")
            else:
                await events.progress("calling_model", "正在生成回复。")
            from agent_workflows.delegation_contracts import DELEGATE_MANIFEST, DELEGATE_TOOL
            from persistence.uow import UnitOfWork
            from run_domain.delegation import current_execution
            with UnitOfWork(self.store.database_url) as uow:
                self.store._assert_fence(uow)
                execution = current_execution(uow)
                is_child = execution["role"] != "root"
                row = uow.execute('SELECT input_snapshot FROM runs WHERE run_id=%s',
                                  (UUID(request.run_id),)).fetchone()
                tool_first = (not is_child and request.source.source_kind == 'chat'
                    and (row.get('input_snapshot') or {}).get('main_protocol') == 'tool_first_v1')
            delegatable_tools = []
            policy = tool_policy()
            role = agent_role(request.source.source_kind, execution["role"])
            if tool_first and not policy.allows(role, RESPOND):
                trace_metadata = {"error_code": "tool_policy_denied"}
                await asyncio.to_thread(self.store.fail_operation, request.operation_id, "tool_policy_denied")
                raise ApplicationError("Main 回答协议需要启用 respond_directly。",
                                       type="tool_policy_denied", non_retryable=True)
            async with self._workspace(request):
                await asyncio.to_thread(
                    self.store.validate_and_renew_lease, request.account_id, request.run_id, request.lease_token,
                    request.execution_id,
                )
                self.actions.reset_execution(self.context_bindings.resource_key(request), request.execution_id)
                with model_budget_scope(
                    request.account_id, request.run_id, request.operation_id,
                    phase=model_phase,
                    execution_attempt=request.execution_attempt,
                    final_response=request.final_only and not is_child,
                ):
                    if request.final_only and not tool_first:
                        decision = await self.brain.generate_final_decision(messages=model_messages)
                    else:
                        root_manifests = []
                        if not is_child and self.capabilities is not None:
                            root_manifests.extend(self.capabilities.discover(request.source.source_kind))
                        if not is_child and self.web_tools is not None:
                            from agent_activities.web_tools import discover as web_manifests

                            root_manifests.extend(tool for tool in web_manifests()
                                                  if policy.allows(role, tool["function"]["name"]))
                        options = {"main_manifests": root_manifests} if role == "main" else {}
                        selection = await self.actions.select_tools(
                            user_content=request.objective or self._last_user_content(model_messages),
                            resource_key=self.context_bindings.resource_key(request),
                            execution_id=request.execution_id,
                            **options,
                        )
                        if selection.status == "failed":
                            raise selection.error or ToolRetrievalError("selection", "selection_failed")
                        tools = list(selection.tool_schemas)
                        def tool_name(tool):
                            return tool.get("function", tool).get("name", "")
                        category_for = getattr(self.actions, "tool_category", lambda *_: None)
                        delegatable_tools = [tool_name(tool) for tool in tools
                            if self.actions.side_effect_class(self.context_bindings.resource_key(request), tool_name(tool)) == "read_only"
                            and policy.allows("subagent", tool_name(tool), category_for(
                                self.context_bindings.resource_key(request), tool_name(tool))) ]
                        if is_child:
                            allowed = execution["resource_scope"]["tool_names"]
                            tools = [tool for tool in tools if tool_name(tool) in allowed
                                and tool_name(tool) in delegatable_tools and tool_name(tool) != DELEGATE_TOOL]
                        elif request.source.source_kind == "work":
                            if policy.allows(role, DELEGATE_TOOL):
                                tools = [*tools, DELEGATE_MANIFEST]
                            root_names = {tool_name(tool) for tool in root_manifests}
                            tools = [tool for tool in tools if tool_name(tool) not in root_names]
                            tools.extend(root_manifests)
                        if tool_first:
                            from application.main_response import MANIFEST
                            from resources.model_budget_context import current_model_call
                            tools = [MANIFEST] if request.final_only else [*tools, MANIFEST]
                            current_model_call().tool_choice_required = True
                            model_messages.insert(0, {'role': 'system', 'content':
                                'Main 每轮必须调用且仅调用一个真实工具动作。普通回答和最终收尾用 respond_directly；'
                                '其他动作执行后继续根据真实回执决策。操作成功必须引用本轮真实返回的 command_receipt.command_id。'
                                '不得用普通文本或伪工具文本结束。respond_directly 的回执只证明回答结束，不证明任何业务操作成功。'})
                        log_event(model_logger, logging.INFO, "tool_manifest_selected", "tools",
                                  **fields, status=selection.status,
                                  ordinary_candidate_count=len(selection.tool_schemas),
                                  manifest_tool_count=len(tools),
                                  tools=[tool_name(tool) for tool in tools],
                                  main_intents=selection.audit.get("main_intents"),
                                  reasons=selection.audit.get("reasons", []))
                        model_messages.insert(1 if model_messages and model_messages[0].get("role") == "system" else 0, {
                            "role": "system",
                            "content": agent_prompt("tool_availability") + "\n" + json.dumps({
                                "role": role,
                                "tools": [tool_name(tool) for tool in tools],
                                "delegatable_tools": delegatable_tools if not is_child and any(
                                    tool_name(tool) == DELEGATE_TOOL for tool in tools
                                ) else [],
                            }, ensure_ascii=False),
                        })
                        model_messages.insert(0, {
                            "role": "system", "content": current_time_line(),
                        })
                        decision = await self.brain.generate_chat_decision(
                            messages=model_messages,
                            tools=tools or None,
                        )
            result_ref = f"agent-decision:{request.operation_id}"
            calls = tuple(
                CompactToolCall(item.id, item.name, f"{result_ref}#{item.id}")
                for item in decision.action_requests
            )
            invalid_action = tool_first and (len(calls) != 1 or
                calls[0].name not in {tool_name(t) for t in tools} or
                (request.final_only and calls[0].name != RESPOND))
            if invalid_action:
                if request.final_only:
                    raise ApplicationError('Main did not select a terminal tool action',
                        type='main_tool_protocol_invalid', non_retryable=True)
                # Reject the whole invalid batch before effects; do not leave pending tool calls.
                calls = ()
                content = '本轮没有执行任何动作：Main 必须选择一个结构化工具；回答请调用 respond_directly。'
            else:
                content = self._safe_final_content(decision.content) if not calls else decision.content
            message: dict[str, Any] = {"role": "assistant", "content": content}
            if calls:
                message["tool_calls"] = [
                    {
                        "id": item.id,
                        "name": item.name,
                        "arguments": dict(item.arguments),
                    }
                    for item in decision.action_requests
                ]
            payload = {
                "schema_version": AGENT_SCHEMA_VERSION,
                "operation_id": request.operation_id,
                "decision_type": "tool_calls" if calls or tool_first else "final",
                "decision_ref": result_ref,
                "tool_calls": [asdict(item) for item in calls],
                "delegatable_tools": delegatable_tools,
                "tool_call_arguments": {
                    item.id: dict(item.arguments)
                    for item in decision.action_requests
                },
                "transcript_version": request.transcript_version,
                "stop_reason": str(getattr(decision, "stop_reason", "")),
                "display_summary": content[:240],
                "content": content,
            }
            if tool_first and calls and calls[0].name == RESPOND:
                payload['response_action'] = True
            version = await asyncio.to_thread(
                self.store.complete_operation_with_event,
                transcript_id=request.transcript_id,
                expected_version=request.transcript_version,
                event_type="model_decision",
                operation_id=request.operation_id,
                event_payload={"message": message, "stop_reason": payload["stop_reason"]},
                result_ref=result_ref,
                result_payload=payload,
            )
            payload["transcript_version"] = version
            result = self._decision_from_payload(payload)
            if payload.get('response_action'):
                result = await self._main_response(request, payload)
            input_context = getattr(decision, "input_context", None) or {}
            trace_status = "completed"
            trace_metadata = {
                "stop_reason": result.stop_reason,
                "tool_count": len(result.tool_calls),
                "estimated_input_tokens": input_context.get("estimated_tokens"),
                **model_observation_metadata(decision),
            }
        except StaleFencingToken as exc:
            trace_metadata = {"error_code": exc.code}
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, exc.code)
            log_event(model_logger, logging.ERROR, "execution_fenced", "model", **fields, status="rejected", error_code=exc.code)
            raise ApplicationError("执行租约已失效。", type=exc.code, non_retryable=True) from exc
        except TranscriptVersionConflict as exc:
            trace_metadata = {"error_code": exc.code}
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, exc.code)
            raise ApplicationError("Agent transcript 版本冲突。", type=exc.code, non_retryable=True) from exc
        except (ToolRetrievalError, ToolRoutingConfigurationError) as exc:
            code = exc.code if isinstance(exc, ToolRetrievalError) else "tool_retrieval_configuration_invalid"
            trace_metadata = {"error_code": code}
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, code)
            raise ApplicationError("工具选择失败，模型请求未发送。", type=code,
                                   non_retryable=True) from exc
        except Exception as exc:
            governance = classify_model_governance_failure(exc)
            if governance is not None:
                trace_metadata = {"error_code": governance.code}
                await asyncio.to_thread(self.store.fail_operation, request.operation_id, governance.code)
                raise ApplicationError(
                    governance.safe_message, type=governance.code, non_retryable=True
                ) from exc
            if isinstance(exc, RunBudgetExhausted):
                trace_metadata = {"error_code": exc.code}
                await asyncio.to_thread(
                    self.store.fail_operation, request.operation_id, exc.code
                )
                raise ApplicationError(
                    "Run 执行预算已耗尽。", type=exc.code, non_retryable=True
                ) from exc
            if isinstance(exc, ApplicationError):
                raise
            if isinstance(exc, ToolPolicyError):
                trace_metadata = {"error_code": "tool_policy_invalid"}
                await asyncio.to_thread(self.store.fail_operation, request.operation_id, "tool_policy_invalid")
                raise ApplicationError(str(exc), type="tool_policy_invalid", non_retryable=True) from exc
            from resources.model_failures import classify_model_failure
            failure = classify_model_failure(exc)
            trace_metadata = {"error_code": failure.code, "http_status": failure.http_status,
                              "error_category": failure.category}
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, failure.code)
            log_event(model_logger, logging.ERROR, "model_decision_failed", "model", **fields,
                      status="failed", error_code=failure.code, error_category=failure.category,
                      http_status=failure.http_status, retryable=failure.retryable,
                      elapsed_ms=round((time.monotonic() - started) * 1000))
            raise ApplicationError(failure.safe_message, type=failure.code,
                                   non_retryable=not failure.retryable) from exc
        finally:
            self.actions.clear_execution(self.context_bindings.resource_key(request), request.execution_id)
            await trace_end(events, model_node_id, trace_status, trace_metadata)
            await events.close()
        log_event(model_logger, logging.INFO, "model_decision_completed", "model", **fields, status="success", elapsed_ms=round((time.monotonic() - started) * 1000), stop_reason=result.stop_reason, tool_count=len(result.tool_calls), result_ref=result.decision_ref)
        return result

    async def _main_response(self, request, payload):
        from application.main_response import execute_response
        operation = request.operation_id + ':respond'
        budget = self.run_budget if tool_policy().allows("main", RESPOND) else None
        if budget is not None:
            await asyncio.to_thread(budget.reserve, request.run_id, operation, {'tool_calls': 1})
        try:
            result = await asyncio.to_thread(execute_response, self.store, request, payload)
        except ToolPolicyError as exc:
            raise ApplicationError(str(exc), type="tool_policy_denied", non_retryable=True) from exc
        if budget is not None:
            await asyncio.to_thread(budget.settle, request.run_id, operation, {'tool_calls': 1}, 'measured')
        if request.final_only and result.decision_type != 'final':
            raise ApplicationError('Main terminal action was rejected',
                type='main_tool_protocol_invalid', non_retryable=True)
        return result

    @activity.defn(name="tool_execution_activity")
    @fenced_activity
    async def tool_execution(self, request: ToolExecutionInput) -> ToolExecutionResult:
        self._check_schema(request.schema_version)
        from persistence.uow import UnitOfWork
        from run_domain.delegation import current_execution
        with UnitOfWork(self.store.database_url) as uow:
            self.store._assert_fence(uow)
            execution = current_execution(uow)
            if execution["role"] != "root" and request.tool_call.name not in execution["resource_scope"]["tool_names"]:
                raise ApplicationError("Tool is outside branch manifest", type="delegation_scope_denied", non_retryable=True)
        started = time.monotonic()
        fields = {
            **self._correlation(request),
            "tool_call_id": request.tool_call.tool_call_id,
            "tool": request.tool_call.name,
        }
        events = self.event_factory.for_run(request.run_id)
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        tool_node_id = trace_node_id(request.run_id, "tool_execution", request.operation_id)
        await trace_start(
            events,
            tool_node_id,
            root_node_id,
            "ToolExecution",
            "tool",
            {
                "operation_id": request.operation_id,
                "tool_name": request.tool_call.name,
                "tool_call_id": request.tool_call.tool_call_id,
                "turn": request.turn,
            },
        )
        log_event(tool_logger, logging.INFO, "tool_execution_started", "tool", **fields, status="started")
        if int(fields["activity_attempt"]) > 1:
            log_event(tool_logger, logging.WARNING, "activity_retry_detected", "tool", **fields, status="retrying")
        operation = await asyncio.to_thread(
            self.store.begin_tool_operation, request.operation_id, request.run_id
        )
        if operation.status == "completed":
            previous = operation.result_payload or {}
            log_event(tool_logger, logging.INFO, "tool_execution_deduplicated", "tool", **fields, status="deduplicated", result_ref=previous.get("result_ref"))
            result = ToolExecutionResult(**previous)
            await trace_end(
                events, tool_node_id, "completed", {"deduplicated": True}
            )
            await events.close()
            return result
        heartbeat_task: asyncio.Task[None] | None = None
        file_node_name = {
            "inspect_file": "FileInspect",
            "search_file": "FileSearch",
            "count_matches": "FileCount",
            "text_stats": "FileInspect",
            "create_docx": "FileTransform",
            "create_workbook": "FileTransform",
            "create_presentation": "FileTransform",
            "convert_file_to_pdf": "FileTransform",
            "replace_docx_text": "FileTransform",
            "append_docx_section": "FileTransform",
            "write_sheet_range": "FileTransform",
            "replace_slide": "FileTransform",
        }.get(request.tool_call.name)
        file_node_id = (
            trace_node_id(request.run_id, "file_tool", request.operation_id)
            if file_node_name
            else None
        )
        file_trace_metadata: dict[str, Any] = (
            {"query_mode": "literal"}
            if file_node_name == "FileSearch"
            else {}
        )
        if file_node_id is not None and file_node_name is not None:
            await trace_start(
                events,
                file_node_id,
                tool_node_id,
                file_node_name,
                "file",
                dict(file_trace_metadata),
            )
        side_effect_class = "unknown"
        persisted_side_effect_class = normalize_side_effect_class(
            str((operation.result_payload or {}).get("side_effect_class", "unknown"))
        )
        non_idempotent_may_have_executed = (
            operation.status in {"intent_recorded", "uncertain"}
            and persisted_side_effect_class == "non_idempotent_write"
        )
        trace_status = "failed"
        trace_metadata: dict[str, Any] = {"error_code": "tool_failed"}
        try:
            await asyncio.to_thread(
                self.store.validate_and_renew_lease,
                request.account_id,
                request.run_id,
                request.lease_token,
            )
            _, actual_version = await asyncio.to_thread(
                self.store.load_messages, request.transcript_id
            )
            if actual_version != request.transcript_version:
                raise TranscriptVersionConflict("tool input transcript version changed")
            policy = tool_policy()
            name = request.tool_call.name
            if name in policy.tools and not policy.is_enabled(name):
                raise ApplicationError(f"工具 {name} 已关闭", type="tool_policy_denied", non_retryable=True)
            self._heartbeat(
                run_id=request.run_id,
                activity_kind="tool_execution",
                phase="executing",
                turn=request.turn,
                operation_id=request.operation_id,
                tool=request.tool_call.name,
                step_id=request.step_id,
            )
            await events.progress("executing_tool", f"正在执行 {request.tool_call.name}。")
            async with self._workspace(request):
                # The first check happened before potentially waiting on the
                # in-process account lock. Renew again after workspace recovery
                # and immediately before entering the side-effect window.
                await asyncio.to_thread(
                    self.store.validate_and_renew_lease,
                    request.account_id,
                    request.run_id,
                    request.lease_token,
                )
                heartbeat_task = asyncio.create_task(
                    self._tool_heartbeat_loop(request)
                )
                from agent_activities.result_tools import NAMES as RESULT_TOOLS
                from agent_activities.web_tools import NAMES as WEB_TOOLS

                web_tool = self.web_tools is not None and request.tool_call.name in WEB_TOOLS
                if web_tool and execution['role'] != 'root':
                    raise ApplicationError('Web tools require the root Execution',
                                           type='delegation_scope_denied', non_retryable=True)
                if request.tool_call.name in WEB_TOOLS | RESULT_TOOLS:
                    try:
                        policy.require(agent_role(request.source.source_kind, execution["role"]), name)
                    except ToolPolicyError as exc:
                        raise ApplicationError(str(exc), type="tool_policy_denied", non_retryable=True) from exc
                parent_result_tool = self.capabilities is not None and request.tool_call.name in RESULT_TOOLS
                side_effect_class = "read_only" if web_tool else "idempotent_write" if parent_result_tool else normalize_side_effect_class(str(
                    self.actions.side_effect_class(self.context_bindings.resource_key(request), request.tool_call.name)
                ))
                if execution["role"] != "root" and side_effect_class != "read_only":
                    raise ApplicationError("Subagent tools must be read-only", type="delegation_scope_denied", non_retryable=True)
                if side_effect_class == "unknown":
                    raise ApplicationError(
                        "工具副作用分类未知。",
                        type="side_effect_class_unknown",
                        non_retryable=True,
                    )
                arguments = await asyncio.to_thread(
                    self.store.tool_call_arguments,
                    request.tool_call.arguments_ref,
                    request.tool_call.tool_call_id,
                )
                arguments_hash = hashlib.sha256(
                    json.dumps(
                        arguments,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    ).encode("utf-8")
                ).hexdigest()
                intent = operation.result_payload or {
                        "schema_version": 1,
                        "tool_call_id": request.tool_call.tool_call_id,
                        "tool": request.tool_call.name,
                        "arguments_hash": arguments_hash,
                        "side_effect_class": side_effect_class,
                        "fencing_token": request.lease_token,
                        "idempotency_key": request.operation_id,
                    }
                if operation.status in {"intent_recorded", "uncertain"}:
                    if intent.get("arguments_hash") != arguments_hash or intent.get("tool") != request.tool_call.name:
                        raise ApplicationError("工具恢复标识不一致。", type="side_effect_reconciliation_failed", non_retryable=True)
                    recovered_side_effect_class = normalize_side_effect_class(
                        str(intent.get("side_effect_class", "unknown"))
                    )
                    if recovered_side_effect_class != side_effect_class:
                        raise ApplicationError(
                            "工具副作用分类与持久化 intent 不一致。",
                            type="side_effect_reconciliation_failed",
                            non_retryable=True,
                        )
                    side_effect_class = recovered_side_effect_class
                    if side_effect_class == "non_idempotent_write":
                        log_event(tool_logger, logging.WARNING, "tool_side_effect_reconcile_started", "tool", **fields, status="started")
                        reconciled = await self.reconciler.reconcile(
                            operation_id=request.operation_id,
                            tool_name=request.tool_call.name,
                            arguments_hash=arguments_hash,
                            intent=intent,
                        )
                        log_event(tool_logger, logging.WARNING, "tool_side_effect_reconcile_completed", "tool", **fields, status=reconciled.outcome.value)
                        if reconciled.outcome == ReconcileOutcome.CONFIRMED_COMPLETED:
                            result_value = reconciled.result
                            if result_value is None:
                                raise ApplicationError("副作用已完成但结果不可恢复。", type="side_effect_reconciliation_failed", non_retryable=True)
                        elif reconciled.outcome != ReconcileOutcome.CONFIRMED_NOT_EXECUTED:
                            await self._raise_uncertain_side_effect(
                                request,
                                fields,
                                original_error_code="side_effect_reconciliation_unsupported",
                            )
                        else:
                            result_value = None
                    else:
                        result_value = None
                else:
                    await asyncio.to_thread(
                        self.store.record_operation_intent,
                        request.operation_id,
                        intent,
                    )
                    log_event(tool_logger, logging.INFO, "tool_side_effect_intent_recorded", "tool", **fields, status="success", side_effect_class=side_effect_class)
                    result_value = None
                action = ActionRequest(
                    request.tool_call.tool_call_id,
                    request.tool_call.name,
                    arguments,
                )
                if result_value is None:
                    # Reconciliation and intent persistence may themselves
                    # take time. Fence once more at the last possible point.
                    await asyncio.to_thread(
                        self.store.validate_and_renew_lease,
                        request.account_id,
                        request.run_id,
                        request.lease_token,
                    )
                    policy = (await asyncio.to_thread(self.store.agent_policy, request.run_id)
                              if not web_tool and not parent_result_tool else None)
                    reservation = {"tool_calls": 1}
                    if self.run_budget is not None and not parent_result_tool and not web_tool:
                        reservation = self.actions.budget_reservation(
                            self.context_bindings.resource_key(request), request.tool_call.name
                        )
                        try:
                            await asyncio.to_thread(
                                self.run_budget.reserve,
                                request.run_id,
                                request.operation_id,
                                reservation,
                            )
                        except RunBudgetExhausted as exc:
                            raise ApplicationError(
                                "Run 执行预算已耗尽。",
                                type=exc.code,
                                non_retryable=True,
                            ) from exc
                    if self.run_budget is not None and parent_result_tool:
                        await asyncio.to_thread(self.run_budget.reserve, request.run_id, request.operation_id, reservation)
                    tool_dispatched = False
                    try:
                        with model_budget_scope(
                            request.account_id, request.run_id,
                            f"{request.operation_id}:tool-summary",
                            phase="tool_result_summary",
                            execution_attempt=request.execution_attempt,
                        ):
                            from resources.capacity import CapacityService
                            async with CapacityService(self.store.database_url).slot(request.run_id, 'tool'):
                                await asyncio.to_thread(self.store.validate_and_renew_lease,request.account_id,request.run_id,request.lease_token)
                                tool_dispatched = True
                                if side_effect_class == 'non_idempotent_write':
                                    non_idempotent_may_have_executed = True
                                if web_tool:
                                    result_value = await self.web_tools.execute(action, request)
                                elif parent_result_tool:
                                    from agent_activities.result_tools import execute
                                    result_value = await asyncio.to_thread(execute, self.store.database_url, self.capabilities.facts, action, request.operation_id)
                                else:
                                    result_value = await self.actions.execute_request(
                                        action,
                                        resource_key=self.context_bindings.resource_key(request),
                                        execution_id=request.execution_id,
                                        user_query="",
                                        idempotency_key=request.operation_id,
                                        **({"agent_policy": policy} if policy is not None else {}),
                                    )
                    except BaseException:
                        if self.run_budget is not None and not web_tool:
                            if tool_dispatched:
                                await asyncio.to_thread(self.run_budget.settle,request.run_id,request.operation_id,reservation,'estimated')
                            else:
                                await asyncio.to_thread(self.run_budget.release,request.run_id,request.operation_id)
                        raise
                    result_value = cast(ActionResult, result_value)
                    if self.run_budget is not None and not web_tool:
                        measured = {dimension: 0 for dimension in reservation}
                        measured["tool_calls"] = 1
                        raw_usage = (result_value.metadata or {}).get("budget_usage")
                        if isinstance(raw_usage, dict):
                            for dimension in measured:
                                amount = raw_usage.get(dimension)
                                if isinstance(amount, int) and not isinstance(amount, bool):
                                    measured[dimension] = max(0, amount)
                        await asyncio.to_thread(
                            self.run_budget.settle,
                            request.run_id,
                            request.operation_id,
                            measured,
                            "measured",
                        )
                    budget_usage = (result_value.metadata or {}).get("budget_usage")
                    if isinstance(budget_usage, dict):
                        file_trace_metadata.update({
                            "scanned_bytes": budget_usage.get("bytes_scanned", 0),
                            "returned_bytes": budget_usage.get(
                                "bytes_returned_to_model", 0
                            ),
                        })
                    result_trace = (result_value.metadata or {}).get("trace_metadata")
                    if isinstance(result_trace, dict):
                        file_trace_metadata.update(result_trace)
                    if (
                        side_effect_class == "non_idempotent_write"
                        and result_value.failed
                    ):
                        await self._raise_uncertain_side_effect(
                            request,
                            fields,
                            original_error_code="action_result_error",
                        )
                    self.fault_injector.hit("tool_side_effect_succeeded_before_ack")
            # Preparation has no tool retries. Root output publication requires
            # the already-configured publisher and budget; branches stay read-only.
            publish_raw = (
                lambda raw, size: self._publish_tool_raw(request, raw, size)
            ) if execution['role'] == 'root' and self.output_publisher is not None and self.run_budget is not None else None
            result_value = cast(ActionResult, await asyncio.to_thread(
                ActionRuntime.prepare_result, result_value, publish_raw))
            result_ref = f"agent-tool-result:{request.operation_id}"
            observation_content = result_value.to_observation(
                receipt_ref=result_ref if request.source.source_kind == 'work' and not result_value.failed else '')
            if result_value.failed:
                display_text = (
                    f"Tool {request.tool_call.name} failed: "
                    f"{result_preview(result_value.error or 'tool execution failed', 240)}"
                )
            else:
                display_text = result_preview(result_value.display_result, 240)
            payload = {
                "schema_version": AGENT_SCHEMA_VERSION,
                "operation_id": request.operation_id,
                "result_ref": result_ref,
                "transcript_version": request.transcript_version,
                "display_summary": display_text[:240],
                "tool_success": not result_value.failed,
            }
            version = await asyncio.to_thread(
                self.store.complete_operation_with_event,
                transcript_id=request.transcript_id,
                expected_version=request.transcript_version,
                event_type="tool_result",
                operation_id=request.operation_id,
                event_payload={
                    "message": {
                        "role": "tool",
                        "tool_call_id": request.tool_call.tool_call_id,
                        "name": request.tool_call.name,
                        "content": observation_content,
                    },
                    "raw_result": result_value.raw,
                    "side_effect_class": side_effect_class,
                },
                result_ref=result_ref,
                result_payload=payload,
            )
            payload["transcript_version"] = version
            result = ToolExecutionResult(**payload)
            trace_status = "completed"
            trace_metadata = {
                "side_effect_class": side_effect_class,
                "result_ref": result.result_ref,
            }
        except asyncio.CancelledError:
            trace_status = "cancelled"
            trace_metadata = {"error_code": "activity_cancelled"}
            if non_idempotent_may_have_executed:
                await self._mark_uncertain_side_effect(
                    request,
                    fields,
                    original_error_code="activity_cancelled",
                    event="tool_execution_cancelled",
                    status="cancelled",
                    reason="cancelled_after_non_idempotent_side_effect_window",
                )
            else:
                await asyncio.to_thread(
                    self.store.fail_operation,
                    request.operation_id,
                    "activity_cancelled",
                )
                log_event(
                    tool_logger,
                    logging.WARNING,
                    "tool_execution_cancelled",
                    "tool",
                    **fields,
                    status="cancelled",
                    error_code="activity_cancelled",
                    reason="cancelled_before_non_idempotent_side_effect_window",
                    side_effect_class=side_effect_class,
                )
            raise
        except StaleFencingToken as exc:
            trace_metadata = {"error_code": exc.code}
            if non_idempotent_may_have_executed:
                await self._raise_uncertain_side_effect(
                    request,
                    fields,
                    original_error_code=exc.code,
                    cause=exc,
                )
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, exc.code)
            log_event(tool_logger, logging.ERROR, "tool_execution_fenced", "tool", **fields, status="rejected", error_code=exc.code, fencing_token=request.lease_token)
            raise ApplicationError("执行租约已失效。", type=exc.code, non_retryable=True) from exc
        except TranscriptVersionConflict as exc:
            trace_metadata = {"error_code": exc.code}
            if non_idempotent_may_have_executed:
                await self._raise_uncertain_side_effect(
                    request,
                    fields,
                    original_error_code=exc.code,
                    cause=exc,
                )
            await asyncio.to_thread(self.store.fail_operation, request.operation_id, exc.code)
            raise ApplicationError("Agent transcript 版本冲突。", type=exc.code, non_retryable=True) from exc
        except Exception as exc:
            governance = classify_model_governance_failure(exc)
            code = (
                governance.code if governance is not None
                else getattr(exc, "type", None) or "tool_failed"
            )
            trace_metadata = {"error_code": str(code)}
            if str(code) == "tool_side_effect_uncertain":
                pass
            elif non_idempotent_may_have_executed:
                await self._raise_uncertain_side_effect(
                    request,
                    fields,
                    original_error_code=str(code),
                    cause=exc,
                )
            else:
                await asyncio.to_thread(self.store.fail_operation, request.operation_id, str(code))
            log_event(tool_logger, logging.ERROR, "tool_execution_failed", "tool", **fields, status="failed", error_code=code, elapsed_ms=round((time.monotonic() - started) * 1000), **exception_fields(exc))
            if isinstance(exc, ApplicationError):
                raise
            if governance is not None:
                raise ApplicationError(
                    governance.safe_message, type=governance.code, non_retryable=True
                ) from exc
            raise ApplicationError("工具执行失败。", type="tool_failed", non_retryable=True) from exc
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                await asyncio.gather(heartbeat_task, return_exceptions=True)
            self.actions.clear_execution(self.context_bindings.resource_key(request), request.execution_id)
            if file_node_id is not None:
                await trace_end(
                    events, file_node_id, trace_status, file_trace_metadata
                )
            await trace_end(events, tool_node_id, trace_status, trace_metadata)
            await events.close()
        log_event(
            tool_logger,
            logging.INFO,
            "tool_execution_completed",
            "tool",
            **fields,
            status="success",
            elapsed_ms=round((time.monotonic() - started) * 1000),
            result_ref=result.result_ref,
            fencing_token=request.lease_token,
            side_effect_class=side_effect_class,
            tool_success=result.tool_success,
            raw_json_bytes=result_value.metadata["result_processing"].get("raw_json_bytes"),
            raw_available=result_value.metadata["result_processing"].get("raw_available"),
            raw_location=result_value.metadata["result_processing"].get("raw_location"),
            summary_status=result_value.metadata["result_processing"].get("summary_status"),
            processing_error=result_value.metadata["result_processing"].get("processing_error"),
            observation_bytes=len(observation_content.encode("utf-8")),
            file_ids=self._result_file_ids(result_value),
        )
        return result

    @staticmethod
    def _result_file_ids(result: ActionResult) -> list[str]:
        """Log only file identities from existing result/publication references."""
        references = result_references(result.output)
        candidates = [references.get("file_id"),
                      result.metadata.get("result_processing", {}).get("raw_file_id")]
        file_ids = references.get("file_ids")
        if isinstance(file_ids, list):
            candidates.extend(file_ids)
        outputs = references.get("outputs")
        if isinstance(outputs, list):
            candidates.extend(item.get("file_id") for item in outputs if isinstance(item, dict))
        valid = set()
        for candidate in candidates:
            if isinstance(candidate, str):
                try:
                    value = UUID(candidate)
                except ValueError:
                    continue
                if value.int:
                    valid.add(str(value))
        return sorted(valid)

    @activity.defn(name="planning_activity")
    @fenced_activity
    async def planning(self, request: PlanningInput) -> PlanningResult:
        self._check_schema(request.schema_version)
        fields = self._correlation(request)
        log_event(plan_logger, logging.INFO, "planning_started", "planning", **fields, status="started")
        events = self.event_factory.for_run(request.run_id)
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        model_node_id = trace_node_id(request.run_id, "llm_call", request.operation_id)
        await trace_start(
            events,
            model_node_id,
            root_node_id,
            "LLMCall",
            "llm",
            {
                "operation_id": request.operation_id,
                "phase": "replanning" if request.plan_version > 1 else "planning",
                "model_selector": "chat",
                "plan_id": request.plan_id,
                "plan_version": request.plan_version,
            },
        )
        await events.progress(
            "replanning" if request.plan_version > 1 else "planning",
            "正在调整执行计划。" if request.plan_version > 1 else "正在制定执行计划。",
        )
        previous = await asyncio.to_thread(
            self.store.begin_operation, request.operation_id, request.run_id, "planning"
        )
        if previous is not None:
            result = PlanningResult(
                schema_version=int(previous["schema_version"]),
                operation_id=str(previous["operation_id"]),
                plan_id=str(previous["plan_id"]),
                plan_version=int(previous["plan_version"]),
                steps=tuple(PlanStep(**item) for item in previous["steps"]),
                transcript_version=int(previous["transcript_version"]),
            )
            await events.progress("plan_ready", f"计划已恢复，共 {len(result.steps)} 步。")
            await trace_end(
                events,
                model_node_id,
                "completed",
                {"deduplicated": True, "step_count": len(result.steps)},
            )
            await events.close()
            return result
        try:
            await asyncio.to_thread(
                self.store.validate_and_renew_lease,
                request.account_id,
                request.run_id,
                request.lease_token,
            )
            messages, actual_version = await asyncio.to_thread(
                self.store.load_messages, request.transcript_id
            )
            if actual_version != request.transcript_version:
                raise TranscriptVersionConflict("planning transcript version changed")
            planning_messages = list(messages)
            planning_instruction = {
                "role": "system",
                "content": (
                    agent_prompt("planning")
                    + f" previous_plan_ref={request.previous_plan_ref!r};"
                    f" previous_plan_version={request.previous_plan_version!r};"
                    f" completed_step_refs={list(request.completed_step_refs)!r};"
                    f" trigger_step_id={request.trigger_step_id!r};"
                    f" evaluation_reason={request.evaluation_reason!r}."
                ),
            }
            position = 1 if planning_messages and planning_messages[0].get("role") == "system" else 0
            planning_messages.insert(position, planning_instruction)
            with model_budget_scope(
                request.account_id, request.run_id, request.operation_id,
                phase="planning",
                execution_attempt=request.execution_attempt,
            ):
                decision = await self.brain.generate_final_decision(
                    messages=planning_messages
                )
            raw_steps = self._parse_plan(
                decision.content, self._last_user_content(messages)
            )
            steps = tuple(
                PlanStep(f"step-{index}", index, title, objective)
                for index, (title, objective) in enumerate(raw_steps, 1)
            )
            result_ref = f"agent-plan:{request.plan_id}:v{request.plan_version}"
            payload = {
                "schema_version": AGENT_SCHEMA_VERSION,
                "operation_id": request.operation_id,
                "plan_id": request.plan_id,
                "plan_version": request.plan_version,
                "steps": [asdict(item) for item in steps],
                "transcript_version": request.transcript_version,
            }
            version = await asyncio.to_thread(
                self.store.complete_operation_with_event,
                transcript_id=request.transcript_id,
                expected_version=request.transcript_version,
                event_type="plan",
                operation_id=request.operation_id,
                event_payload={
                    "plan_id": request.plan_id,
                    "plan_version": request.plan_version,
                    "steps": payload["steps"],
                    "previous_plan_ref": request.previous_plan_ref,
                    "previous_plan_version": request.previous_plan_version,
                    "completed_step_refs": list(request.completed_step_refs),
                    "trigger_step_id": request.trigger_step_id,
                    "evaluation_reason": request.evaluation_reason,
                },
                result_ref=result_ref,
                result_payload=payload,
            )
            payload["transcript_version"] = version
            result = PlanningResult(
                AGENT_SCHEMA_VERSION,
                request.operation_id,
                request.plan_id,
                request.plan_version,
                steps,
                version,
            )
        except Exception as exc:
            governance = classify_model_governance_failure(exc)
            failure_code = (
                governance.code if governance is not None else
                exc.code if isinstance(exc, RunBudgetExhausted) else "planning_failed"
            )
            await asyncio.to_thread(
                self.store.fail_operation, request.operation_id, failure_code
            )
            await trace_end(
                events,
                model_node_id,
                "failed",
                {"error_code": getattr(exc, "type", None) or failure_code},
            )
            await events.close()
            if isinstance(exc, ApplicationError):
                raise
            if governance is not None:
                raise ApplicationError(
                    governance.safe_message, type=governance.code, non_retryable=True
                ) from exc
            if isinstance(exc, RunBudgetExhausted):
                raise ApplicationError(
                    "Run 执行预算已耗尽。", type=exc.code, non_retryable=True
                ) from exc
            raise ApplicationError("计划生成失败。", type="planning_failed") from exc
        log_event(
            plan_logger,
            logging.INFO,
            "planning_completed",
            "planning",
            **fields,
            status="success",
            step_count=len(result.steps),
        )
        await events.progress("plan_ready", f"计划已生成，共 {len(result.steps)} 步。")
        await trace_end(
            events,
            model_node_id,
            "completed",
            {
                "step_count": len(result.steps),
                "stop_reason": getattr(decision, "stop_reason", ""),
                **model_observation_metadata(decision),
            },
        )
        await events.close()
        return result

    @activity.defn(name="evaluate_plan_activity")
    @fenced_activity
    async def evaluate_plan(
        self, request: PlanEvaluationInput
    ) -> PlanEvaluationResult:
        self._check_schema(request.schema_version)
        fields = self._correlation(request)
        log_event(
            plan_logger,
            logging.INFO,
            "plan_evaluation_started",
            "planning",
            **fields,
            step_index=request.step_index,
            step_count=request.step_count,
            status="started",
        )
        previous = await asyncio.to_thread(
            self.store.begin_operation,
            request.operation_id,
            request.run_id,
            "planning",
        )
        if previous is not None:
            return PlanEvaluationResult(**previous)
        await asyncio.to_thread(
            self.store.validate_and_renew_lease,
            request.account_id,
            request.run_id,
            request.lease_token,
        )
        messages, actual_version = await asyncio.to_thread(
            self.store.load_messages, request.transcript_id
        )
        if actual_version != request.transcript_version:
            raise ApplicationError(
                "Agent transcript 版本冲突。",
                type="transcript_version_conflict",
                non_retryable=True,
            )
        default_decision = (
            "complete" if request.step_index >= request.step_count else "continue"
        )
        evaluation_messages = list(messages)
        instruction = {
            "role": "system",
            "content": (
                agent_prompt("evaluation")
                + f"当前是第 {request.step_index}/{request.step_count} 步。"
            ),
        }
        position = (
            1
            if evaluation_messages
            and evaluation_messages[0].get("role") == "system"
            else 0
        )
        evaluation_messages.insert(position, instruction)
        events = self.event_factory.for_run(request.run_id)
        await events.progress("evaluating_step", "正在评估计划进度。")
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        model_node_id = trace_node_id(request.run_id, "llm_call", request.operation_id)
        await trace_start(
            events,
            model_node_id,
            root_node_id,
            "LLMCall",
            "llm",
            {
                "operation_id": request.operation_id,
                "phase": "plan_evaluation",
                "model_selector": "chat",
                "plan_id": request.plan_id,
                "plan_version": request.plan_version,
                "step_id": request.step_id,
            },
        )
        try:
            with model_budget_scope(
                request.account_id, request.run_id, request.operation_id,
                phase="plan_evaluation",
                execution_attempt=request.execution_attempt,
            ):
                model_result = await self.brain.generate_final_decision(
                    messages=evaluation_messages
                )
        except Exception as exc:
            governance = classify_model_governance_failure(exc)
            await trace_end(
                events,
                model_node_id,
                "failed",
                {"error_code": getattr(exc, "type", None) or "model_unavailable"},
            )
            await events.close()
            if isinstance(exc, RunBudgetExhausted):
                raise ApplicationError(
                    "Run 执行预算已耗尽。", type=exc.code, non_retryable=True
                ) from exc
            if governance is not None:
                raise ApplicationError(
                    governance.safe_message, type=governance.code, non_retryable=True
                ) from exc
            raise
        await trace_end(
            events,
            model_node_id,
            "completed",
            {
                "stop_reason": getattr(model_result, "stop_reason", ""),
                **model_observation_metadata(model_result),
            },
        )
        decision, reason = self._parse_evaluation(
            model_result.content, default_decision
        )
        result = PlanEvaluationResult(
            AGENT_SCHEMA_VERSION,
            request.operation_id,
            cast(Any, decision),
            reason,
        )
        payload = asdict(result)
        await asyncio.to_thread(
            self.store.complete_operation,
            request.operation_id,
            f"agent-plan-evaluation:{request.operation_id}",
            payload,
        )
        await events.close()
        log_event(
            plan_logger,
            logging.INFO,
            "plan_evaluation_completed",
            "planning",
            **fields,
            status="success",
            decision=decision,
        )
        return result

    @activity.defn(name="finalize_agent_result_activity")
    async def finalize_agent_result(self, request: FinalizeResultInput) -> dict[str, str]:
        self._check_schema(request.schema_version)
        events = self.event_factory.for_run(request.run_id)
        root_node_id = trace_node_id(request.run_id, "agent_execution")
        final_node_id = trace_node_id(request.run_id, "final_response")
        await trace_start(
            events,
            final_node_id,
            root_node_id,
            "FinalResponse",
            "final",
            {"result_ref": request.result_ref},
        )
        try:
            content = await asyncio.to_thread(self.store.result_content, request.result_ref, request.run_id)
            authority = await asyncio.to_thread(
                self.lifecycle.complete, __import__("uuid").UUID(request.run_id), content, request.result_ref
            )
            await trace_end(
                events,
                final_node_id,
                "completed",
                {"content_length": len(content)},
            )
            await trace_end(events, root_node_id, "completed")
            return {"run_id": authority.run_id, "status": authority.status}
        except Exception as exc:
            await trace_end(
                events,
                final_node_id,
                "failed",
                {"error_code": getattr(exc, "type", None) or type(exc).__name__},
            )
            governance = classify_model_governance_failure(exc)
            if governance is not None:
                raise ApplicationError(governance.safe_message, type=governance.code, non_retryable=True) from exc
            raise
        finally:
            await events.close()

    @staticmethod
    def _last_user_content(messages: list[dict[str, Any]]) -> str:
        for message in reversed(messages):
            if message.get("role") == "user":
                return str(message.get("content") or "")
        return ""

    @staticmethod
    def _safe_final_content(content: str | None) -> str:
        value = content or ""
        if "<tool_call>" in value:
            value = re.sub(r"<tool_call>.*?</tool_call>", "", value, flags=re.DOTALL).strip()
        return value or "抱歉，我暂时无法处理这个消息，请稍后重试。"

    @staticmethod
    def _parse_plan(
        content: str, fallback_objective: str = ""
    ) -> list[tuple[str, str]]:
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
        try:
            value = json.loads(text)
            items = value.get("steps", []) if isinstance(value, dict) else []
            parsed = []
            for item in items[:8]:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "执行步骤").strip()[:160]
                objective = str(item.get("objective") or title).strip()[:4000]
                if objective:
                    parsed.append((title, objective))
            if parsed:
                return parsed
        except (TypeError, ValueError):
            pass
        fallback = fallback_objective.strip()[:4000] or "完成用户请求"
        return [("完成目标", fallback)]

    @staticmethod
    def _parse_evaluation(
        content: str, default_decision: str
    ) -> tuple[str, str]:
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(
                r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE
            )
        try:
            value = json.loads(text)
            decision = str(value.get("decision", ""))
            if decision in {"continue", "replan", "complete", "fail"}:
                return decision, str(value.get("reason") or "model_evaluation")[:500]
        except (AttributeError, TypeError, ValueError):
            pass
        return default_decision, "evaluation_contract_fallback"
