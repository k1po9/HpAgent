"""Trusted capability discovery and short transactional Harness boundaries."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any, Callable
from uuid import UUID

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from psycopg.types.json import Jsonb
from temporalio import activity
from temporalio.exceptions import ApplicationError

from agent_workflows.capability_contracts import (
    CAPABILITY_TOOL_PREFIX,
    CapabilityCall,
    CapabilityClose,
    CapabilityExecutionInput,
    CapabilityFinish,
    CapabilityPrepared,
)
from agent_workflows.contracts import AGENT_SCHEMA_VERSION, ToolExecutionResult
from application.tool_policy import ToolPolicy, agent_role, tool_policy
from common.runtime_config import CapacityConfig
from persistence.uow import UnitOfWork, retryable_transaction
from run_domain.capabilities import CapabilityFacts
from run_domain.capability_contracts import (
    CapabilityObservation,
    CapabilityRegistry,
    normalize_inputs,
    resource_scope,
)
from run_domain.execution import (
    StaleFencingToken,
    TranscriptVersionConflict,
    assert_execution_fence,
    lock_execution,
)
from run_domain.execution_context import execution_fence
from run_domain.lifecycle import RunLifecycleService
from run_domain.results import ResultReceiptService, complete_operation
from workspace.resources import ResourceDenied

from .fencing import fenced_activity


def input_validation_error(error: ValidationError) -> str:
    """Explain the trusted schema rule without echoing supplied values."""
    path = '/' + '/'.join(str(item) for item in error.absolute_schema_path)
    detail = f"capability input schema validation failed at schema {path[:160]}: {error.validator}"
    schema = error.schema if isinstance(error.schema, dict) else {}
    if error.validator in {'maxLength', 'minLength', 'type', 'required', 'format'}:
        detail += ' expected ' + json.dumps(error.validator_value, ensure_ascii=False)
    if schema.get('properties'):
        detail += '; allowed fields: ' + ', '.join(schema['properties'])
    if error.validator == 'oneOf':
        choices = [item.get('required', []) for item in schema.get('oneOf', [])]
        detail += '; choose exactly one input form: ' + json.dumps(choices)
        if isinstance(error.instance, dict):
            for form in schema.get('oneOf', []):
                kind = form.get('properties', {}).get('kind', {}).get('const')
                if kind is None or error.instance.get('kind') != kind:
                    continue
                missing = [name for name in form.get('required', []) if name not in error.instance]
                forbidden = [name for rule in form.get('not', {}).get('anyOf', [])
                             for name in rule.get('required', []) if name in error.instance]
                detail += '; ' + kind + ' missing fields: ' + ', '.join(missing)
                detail += '; set inapplicable fields to null: ' + ', '.join(forbidden)
                break
    return detail[:700]


def parent_input_schema(definition, *, model_facing=False):
    """Default parent adapter preserves the frozen business input schema."""
    return deepcopy(definition['input_schema'])


def admit_inputs(uow, run, inputs):
    """Default adapters add no domain-specific admission checks."""


def exact_definition(frozen, current):
    return frozen == current


def empty_scope(inputs):
    return dict(schema_version=1, node_ids=[], file_ids=[], tool_names=[], result_ids=[])


@dataclass(frozen=True)
class CapabilityBinding:
    key: str
    contract_version: int
    workflow_name: str
    scope: Callable[[dict[str, Any]], dict[str, Any]] = empty_scope
    input_schema: Callable[..., dict[str, Any]] = parent_input_schema
    admit: Callable[..., None] = admit_inputs
    compatible_definition: Callable[[dict, dict], bool] = exact_definition
    description_suffix: str = ""

    @property
    def tool_name(self):
        # Include the contract version and use an injective encoding of key punctuation.
        encoded = self.key.replace("_", "_u").replace(".", "_d").replace("-", "_h")
        return f"{CAPABILITY_TOOL_PREFIX}{encoded}__v{self.contract_version}"


class CapabilityActivities:
    def __init__(self, store, facts: CapabilityFacts, bindings: tuple[CapabilityBinding, ...] = (), *, policy: ToolPolicy | None = None):
        self.store = store
        self.facts = facts
        self.tool_policy = policy if policy is not None else tool_policy()
        self.bindings = {b.tool_name: b for b in bindings}
        if len(self.bindings) != len(bindings):
            raise ValueError("duplicate capability tool")
        required = {
            (d['key'], d['contract_version']) for d in facts.registry.definitions()
            if d['execution_mode'] == 'isolated_execution'
        }
        if required != {(b.key, b.contract_version) for b in bindings}:
            raise ValueError("isolated capability definitions require exactly one binding")
        for binding in bindings:
            definition = facts.registry.get(binding.key, binding.contract_version)
            if definition["execution_mode"] != "isolated_execution" or not binding.workflow_name:
                raise ValueError("capability binding requires an isolated Workflow")
            if len(binding.tool_name) > 64:
                raise ValueError("capability tool name exceeds provider limit")

    def binding_for(self, key, contract_version):
        for binding in self.bindings.values():
            if (binding.key, binding.contract_version) == (key, contract_version):
                return binding
        raise ValueError('unregistered capability binding')

    def child_input(self, invocation):
        """Shared fixed/Harness adapter; execution limits come from frozen facts."""
        definition = invocation['descriptor']['definition']
        binding = self.binding_for(invocation['capability_key'], invocation['contract_version'])
        return CapabilityExecutionInput(
            str(invocation['account_id']), str(invocation['run_id']),
            str(invocation['child_execution_id']), invocation['invocation_id'],
            binding.workflow_name, invocation['descriptor']['limits']['max_duration_seconds'],
            definition['retry_policy']['max_attempts'], invocation['invocation_id'] + ':produce',
        )

    def discover(self, surface):
        if surface not in {"chat", "work"}:
            return []
        role = agent_role(surface)
        available = {
            (d["key"], d["contract_version"]): d
            for d in self.facts.registry.discover(surface, set(self.facts.services))
        }
        from agent_activities.result_tools import discover
        manifests = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": d["description"] + b.description_suffix,
                    "parameters": b.input_schema(d, model_facing=True),
                },
            }
            for name, b in self.bindings.items()
            if self.tool_policy.allows(role, name)
            and (d := available.get((b.key, b.contract_version))) is not None
        ]
        if available:
            manifests.extend(tool for tool in discover() if self.tool_policy.allows(role, tool["function"]["name"]))
        return manifests

    @activity.defn(name="prepare_capability_activity")
    @fenced_activity
    async def prepare(self, request: CapabilityCall) -> CapabilityPrepared:
        if request.tool.schema_version != AGENT_SCHEMA_VERSION or (
            request.account_id,
            request.run_id,
            request.execution_id,
            request.operation_id,
        ) != (
            request.tool.account_id,
            request.tool.run_id,
            request.tool.execution_id,
            request.tool.operation_id,
        ):
            raise ApplicationError("invalid capability call schema", non_retryable=True)
        prior = await asyncio.to_thread(
            self.store.begin_tool_operation, request.operation_id, request.run_id
        )
        if prior.status == "completed":
            reason = await asyncio.to_thread(self.protection, request.account_id, request.run_id)
            if reason:
                raise ApplicationError(reason, type=reason, non_retryable=True)
            return CapabilityPrepared(
                replay=ToolExecutionResult(
                    **{
                        k: v
                        for k, v in prior.result_payload.items()
                        if k in ToolExecutionResult.__dataclass_fields__
                    }
                )
            )
        if prior.status in {"uncertain", "intent_recorded"}:
            raise ApplicationError("capability caller has unresolved effect", non_retryable=True)
        try:
            return await asyncio.to_thread(self._prepare, request)
        except ValidationError as exc:
            return CapabilityPrepared(error=input_validation_error(exc))
        except (ValueError, PermissionError, ResourceDenied) as exc:
            # An immutable identity conflict must never overwrite the in-flight invocation.
            with UnitOfWork(self.store.database_url) as uow:
                assert_execution_fence(uow)
                if uow.execute(
                    "SELECT 1 FROM capability_invocations WHERE invocation_id=%s",
                    (request.operation_id,),
                ).fetchone():
                    raise ApplicationError(
                        "capability invocation recovery conflict",
                        type="capability_identity_conflict",
                        non_retryable=True,
                    ) from exc
            return CapabilityPrepared(error=str(exc)[:500])

    @retryable_transaction
    def _prepare(self, request):
        binding = self.bindings.get(request.tool.tool_call.name)
        if binding is None:
            raise ResourceDenied("capability is not registered")
        inputs = self.store.tool_call_arguments(
            request.tool.tool_call.arguments_ref, request.tool.tool_call.tool_call_id
        )
        definition = self.facts.registry.get(binding.key, binding.contract_version)
        with UnitOfWork(self.store.database_url) as uow:
            run, parent = self.facts._context(uow)
            if str(parent["execution_id"]) != request.tool.execution_id:
                raise ResourceDenied("caller identity mismatch")
            existing = uow.execute("SELECT * FROM capability_invocations WHERE invocation_id=%s", (request.operation_id,)).fetchone()
            if existing:
                definition = existing['descriptor']['definition']
            inputs = normalize_inputs(inputs, definition['input_schema'])
            if not existing:
                self.tool_policy.require(agent_role(run["source_kind"], parent["role"]), request.tool.tool_call.name)
                Draft202012Validator(binding.input_schema(definition)).validate(inputs)
                binding.admit(uow, run, inputs)
            self.admit_in_uow(uow, run, parent, definition, request.operation_id)
            if existing:
                if (existing['account_id'] != run['account_id'] or existing['run_id'] != run['run_id']
                        or existing['caller_execution_id'] != parent['execution_id']
                        or existing['capability_key'] != binding.key
                        or existing['contract_version'] != binding.contract_version
                        or existing['descriptor']['inputs'] != inputs
                        or existing['descriptor']['resource_scope'] != resource_scope(binding.scope(inputs))):
                    raise ValueError('invocation identity input conflict')
                invocation = existing
            else:
                invocation = self.facts.create(
                    uow,
                    operation_id=request.operation_id,
                    capability_key=binding.key,
                    contract_version=binding.contract_version,
                    inputs=inputs,
                    scope=binding.scope(inputs),
                    invocation_limits=definition["limits"],
                )
            committed = uow.execute(
                "SELECT 1 FROM capability_results WHERE invocation_id=%s", (request.operation_id,)
            ).fetchone()
            child = self.child_input(invocation)
            return CapabilityPrepared(child=child, result_committed=bool(committed))

    def admit_in_uow(self, uow, run, parent, definition, operation_id):
        """Shared bounded admission for the Harness and fixed parent adapters."""
        if run['source_kind'] == 'work':
            from work_domain.progress import ProgressBlocked, blocked_reason
            work = RunLifecycleService.check_work(uow, run)
            reason = blocked_reason(uow, work)
            if reason:
                raise ProgressBlocked(reason)
        # Serialize cross-process admission; no physical ticket survives this transaction.
        uow.execute("SELECT pg_advisory_xact_lock(4830020601)")
        prior = uow.execute(
            "SELECT 1 FROM capability_invocations WHERE invocation_id=%s",
            (operation_id,),
        ).fetchone()
        if not prior:
            binding = self.binding_for(definition["key"], definition["contract_version"])
            if not self.tool_policy.is_enabled(binding.tool_name):
                raise ResourceDenied(f"工具 {binding.tool_name} 已关闭")
            counts = uow.execute(
                "SELECT count(*) AS total,count(*) FILTER(WHERE account_id=%s) AS account,"
                "count(*) FILTER(WHERE parent_execution_id=%s) AS parent FROM run_executions "
                "WHERE role='capability' AND status IN ('queued','running','cancelling')",
                (run["account_id"], parent["execution_id"]),
            ).fetchone()
            limits = CapacityConfig.from_environment()
            if (
                counts["parent"]
                or counts["total"] >= limits.capability_global_executions
                or counts["account"] >= limits.capability_account_executions
            ):
                raise ResourceDenied("capability capacity exhausted")
            # Admission is only a headroom check. Implementations still reserve every real
            # model/tool call in the existing account/day + Work + Run ledger.
            if (
                definition["limits"]["max_model_calls"]
                or definition["limits"]["max_tool_calls"]
            ):
                for table, column, value in (
                    ("run_budgets", "run_id", run["run_id"]),
                    ("work_budgets", "work_id", run["work_id"]),
                ):
                    if value is None:
                        continue
                    budget = uow.execute(
                        f"SELECT limits,used,reserved FROM {table} WHERE {column}=%s", (value,)
                    ).fetchone()
                    dimensions = []
                    if definition["limits"]["max_model_calls"]:
                        dimensions.extend(
                            [
                                "model_calls",
                                "model_total_tokens",
                                "model_input_tokens",
                                "model_output_tokens",
                            ]
                        )
                    if definition["limits"]["max_tool_calls"]:
                        dimensions.append("tool_calls")
                    if not budget or any(
                        budget["limits"].get(d, 0)
                        - budget["used"].get(d, 0)
                        - budget["reserved"].get(d, 0)
                        <= 0
                        for d in dimensions
                    ):
                        from resources.run_budget import RunBudgetExhausted
                        from resources.work_budget import WorkBudgetExhausted
                        error = WorkBudgetExhausted if table == 'work_budgets' else RunBudgetExhausted
                        raise error("aggregate invocation budget exhausted")

    def invocation_context(self, uow, request):
        """Trusted implementations load inputs under their own current segment fence."""
        run, execution = self.facts._context(uow)
        if execution["role"] != "capability" or execution["invocation_id"] != request.invocation_id:
            raise ResourceDenied("invocation is outside producer Execution")
        invocation = uow.execute(
            "SELECT * FROM capability_invocations WHERE account_id=%s AND invocation_id=%s",
            (run["account_id"], request.invocation_id),
        ).fetchone()
        descriptor = invocation["descriptor"]
        current = self.facts.registry.get(invocation['capability_key'], invocation['contract_version'])
        if current != descriptor['definition']:
            binding = self.binding_for(invocation['capability_key'], invocation['contract_version'])
            if not binding.compatible_definition(descriptor['definition'], current):
                raise ResourceDenied('registered capability implementation changed')
        self._authorize_scope(uow, run, descriptor)
        return descriptor

    def _authorize_scope(self, uow, run, descriptor):
        from workspace.resources import ResourcePolicy

        policy = ResourcePolicy(uow)
        scope = descriptor["resource_scope"]
        for ref in scope["result_ids"]:
            self.facts.read_ref(uow, UUID(ref))
        for file in scope["file_ids"]:
            if not policy._file_authorized_in_uow(
                uow, run["account_id"], run["run_id"], UUID(file)
            ):
                raise ResourceDenied("capability file permission revoked")
        for node in scope["node_ids"]:
            snapshot = uow.execute(
                "SELECT * FROM run_resource_snapshots WHERE account_id=%s AND run_id=%s AND status='ready'",
                (run["account_id"], run["run_id"]),
            ).fetchone()
            if not snapshot or any(
                not policy._grants(
                    uow,
                    run["account_id"],
                    snapshot["subject_kind"],
                    snapshot["subject_id"],
                    UUID(node),
                    action,
                )
                for action in descriptor["definition"]["resource_operations"]
            ):
                raise ResourceDenied("capability node permission revoked")

    def commit_result(self, request, result, *, usage=None):
        """Commit a typed producer result and optional usage settlement atomically.

        The stage must already have registered its Operation and reserved real usage.
        A stale attempt retains only its own receipt; it never publishes under a new fence.
        """
        if usage is not None and any(dimension.startswith("model_") for dimension in usage):
            raise ValueError("model usage must settle through ModelBudgetCoordinator")
        try:
            return self._commit_result(request, result, usage)
        except StaleFencingToken:
            payload = result.to_dict()
            payload["provenance"] = dict(
                schema_version=1,
                invocation_id=request.invocation_id,
                execution_id=request.execution_id,
                operation_id=request.operation_id,
            )
            ResultReceiptService(self.store.database_url).receive(
                request.account_id,
                request.run_id,
                request.execution_id,
                request.operation_id,
                request.lease_token,
                payload,
            )
            raise

    @retryable_transaction
    def _commit_result(self, request, result, usage):
        with UnitOfWork(self.store.database_url) as uow:
            self.invocation_context(uow, request)
            self.facts.publish_result(
                uow,
                invocation_id=request.invocation_id,
                producing_operation_id=request.operation_id,
                result=result,
            )
            if usage is not None:
                from resources.run_budget import RunBudgetService

                RunBudgetService(self.store.database_url).settle_in_uow(
                    uow, UUID(request.run_id), request.operation_id, usage, "measured"
                )
        return f"capability-result:{request.invocation_id}"

    @activity.defn(name="observe_capability_activity")
    @fenced_activity
    async def observe(self, request: CapabilityFinish) -> ToolExecutionResult:
        response = await asyncio.to_thread(self._observe, request)
        # Observation is committed before raising the control condition. Retrying cannot
        # duplicate the sample or transcript; no further model call is needed to stop.
        reason = await asyncio.to_thread(self.protection, request.account_id, request.run_id)
        if reason:
            raise ApplicationError(reason, type=reason, non_retryable=True)
        return response

    def protection(self, account_id, run_id):
        from work_domain.progress import blocked_reason
        with UnitOfWork(self.store.database_url) as uow:
            run = RunLifecycleService.lock(uow, UUID(account_id), UUID(run_id))
            if run['source_kind'] == 'work':
                work = RunLifecycleService.check_work(uow, run)
                return blocked_reason(uow, work)
        return None

    @retryable_transaction
    def _observe(self, request):
        tool = request.call.tool
        with UnitOfWork(self.store.database_url) as uow:
            assert_execution_fence(uow)
            self.store._owned_record(uow, "agent_transcripts", "transcript_id", tool.transcript_id)
            operation = uow.execute(
                "SELECT * FROM execution_operations WHERE operation_id=%s FOR UPDATE",
                (request.operation_id,),
            ).fetchone()
            self.store._owned_record(
                uow, "execution_operations", "operation_id", request.operation_id
            )
            if operation["status"] == "completed":
                return ToolExecutionResult(
                    **{
                        k: v
                        for k, v in operation["result_payload"].items()
                        if k in ToolExecutionResult.__dataclass_fields__
                    }
                )
            if not request.error:
                run, _ = self.facts._context(uow)
                invocation = uow.execute(
                    "SELECT descriptor FROM capability_invocations WHERE account_id=%s AND invocation_id=%s",
                    (run["account_id"], request.operation_id),
                ).fetchone()
                self._authorize_scope(uow, run, invocation["descriptor"])
            result = (
                self.facts.read_result(uow, request.operation_id)
                if not request.error
                else dict(outcome="failed", summary=request.error, error="admission_denied")
            )
            # uncertain is a control condition, never ordinary successful tool feedback.
            if result["outcome"] in {"uncertain", "cancelled"}:
                raise ApplicationError(
                    "capability requires reconciliation or cancellation",
                    type="capability_" + result["outcome"],
                    non_retryable=True,
                )
            transcript = uow.execute(
                "SELECT version FROM agent_transcripts WHERE transcript_id=%s FOR UPDATE",
                (tool.transcript_id,),
            ).fetchone()
            if transcript["version"] != tool.transcript_version:
                raise TranscriptVersionConflict("capability observation transcript changed")
            sequence = transcript["version"] + 1
            pointer = None
            if not request.error:
                pointer = CapabilityObservation(
                    request.operation_id,
                    result["provenance"]["operation_id"],
                    f"capability-result:{request.operation_id}",
                ).to_dict()
            reference = f"capability-observation:{request.operation_id}"
            response = ToolExecutionResult(
                AGENT_SCHEMA_VERSION,
                request.operation_id,
                reference,
                sequence,
                result["summary"],
                tool_success=result["outcome"] == "succeeded",
            )
            payload = asdict(response)
            event = {
                "message": {
                    "role": "tool",
                    "tool_call_id": tool.tool_call.tool_call_id,
                    "name": tool.tool_call.name,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            }
            if pointer:
                payload["capability_observation"] = pointer
                event["capability_observation"] = pointer
                from work_domain.output_evidence import register_text_output

                evidence = register_text_output(uow, self.facts, request.operation_id, result)
                if evidence:
                    event["output_exists_evidence"] = evidence
                    event["message"]["content"] = json.dumps(
                        {**result, "acceptance_evidence": evidence}, ensure_ascii=False,
                    )
            uow.execute(
                "INSERT INTO agent_transcript_events(transcript_id,sequence,event_type,operation_id,payload) "
                "VALUES (%s,%s,'tool_result',%s,%s)",
                (tool.transcript_id, sequence, request.operation_id, Jsonb(event)),
            )
            uow.execute(
                "UPDATE agent_transcripts SET version=%s,updated_at=now() WHERE transcript_id=%s",
                (sequence, tool.transcript_id),
            )
            fence = execution_fence.get()
            if not uow.execute(
                "SELECT 1 FROM execution_operation_attempts WHERE operation_id=%s AND fencing_token=%s",
                (request.operation_id, fence[3]),
            ).fetchone():
                uow.execute(
                    "UPDATE execution_operations SET attempt_count=attempt_count+1 WHERE operation_id=%s",
                    (request.operation_id,),
                )
            ResultReceiptService.register_attempt(uow, request.operation_id, fence)
            complete_operation(uow, request.operation_id, reference, payload)
            if pointer:
                self.facts.record_observation(
                    uow,
                    invocation_id=request.operation_id,
                    producing_operation_id=pointer["producing_operation_id"],
                    transcript_id=tool.transcript_id,
                    sequence=sequence,
                )
            return response

    @activity.defn(name="close_capability_activity")
    async def close(self, request: CapabilityClose) -> None:
        await asyncio.to_thread(self._close, request)

    @retryable_transaction
    def _close(self, request):
        child = request.child
        with UnitOfWork(self.store.database_url) as uow:
            run = RunLifecycleService.lock(uow, UUID(child.account_id), UUID(child.run_id))
            row = lock_execution(uow, child.account_id, child.run_id, child.execution_id)
            if row["role"] != "capability" or row["invocation_id"] != child.invocation_id:
                raise ValueError("invalid capability closure")
            if row["status"] in {"succeeded", "failed", "cancelled"}:
                return
            status = request.status
            if run["status"] not in {"queued", "running"} or row["status"] == "cancelling":
                status = "cancelled"
            if (
                status == "succeeded"
                and not uow.execute(
                    "SELECT 1 FROM capability_results WHERE invocation_id=%s",
                    (child.invocation_id,),
                ).fetchone()
            ):
                raise ValueError("Workflow return is not a committed capability result")
            uow.execute(
                "UPDATE run_executions SET status=%s,updated_at=now() WHERE execution_id=%s",
                (status, row["execution_id"]),
            )
            uow.execute(
                "UPDATE execution_attempt_leases SET lease_expires_at=NULL,owner_segment_id=NULL,"
                "fencing_token=fencing_token+1 WHERE execution_id=%s",
                (row["execution_id"],),
            )


def empty_capabilities(store):
    return CapabilityActivities(store, CapabilityFacts(CapabilityRegistry()))
