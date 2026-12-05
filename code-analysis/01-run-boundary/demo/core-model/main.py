"""有限 Run 与策略冻结的教学模型。

本文件保留三件生产中分开发生的事：

1. 命令在一次提交里写下 Run 和启动事实，先返回“已接收”。
2. ``StrategyRegistry`` 只承认已注册的执行器，恢复时再核对冻结字段。
3. 生命周期按冻结快照选择分支；工作流返回值不代替 Run 状态。

数据库、Temporal、Outbox 租约和真实活动都被换成内存对象。对照生产类的断言放在文末。
"""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class StrategySnapshot:
    """一次执行器选择的不可变快照。字段与生产 ``StrategySnapshot`` 相同。"""

    strategy_kind: str
    executor_key: str
    executor_version: int = 1
    strategy_policy_version: int = 1

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class StrategyRegistry:
    """服务端注册表。未注册的能力直接拒绝，不挑一个相近执行器。"""

    _strategies = {
        "artifact_build": StrategySnapshot("fixed_workflow", "artifact_html"),
        "reminder": StrategySnapshot("deterministic", "reminder"),
        "research_report": StrategySnapshot("fixed_workflow", "research_report"),
        "generic_work": StrategySnapshot("generic_agent", "work_agent"),
    }

    def plan(self, requirement: dict[str, object]) -> StrategySnapshot:
        """Work 准入时按 capability_key 取快照。聊天不走这个方法。"""

        capability = requirement["capability_key"]
        if capability not in self._strategies:
            raise ValueError("unsupported capability")
        return self._strategies[capability]

    def validate_run(self, run: dict[str, object]) -> StrategySnapshot:
        """恢复时重算期望快照，任一冻结字段不符就拒绝。"""

        if run["source_kind"] == "chat":
            expected = (
                self._strategies["artifact_build"]
                if run["executor_key"] == "artifact_html"
                else StrategySnapshot("generic_agent", "chat_agent")
            )
        else:
            expected = next(
                (
                    item
                    for item in self._strategies.values()
                    if item.executor_key == run["executor_key"]
                ),
                None,
            )
        if expected is None or any(run[key] != value for key, value in expected.to_dict().items()):
            raise ValueError("unsupported frozen execution strategy")
        return expected


def admit_work(requirement: dict[str, object]) -> dict[str, object]:
    """模仿 Work 准入写下的策略列，不写数据库。

    ``generic_agent`` 才保存 reasoning_mode，缺省为 react。其他执行器的
    agent_strategy 留空，因为它们不进入 AgentRunWorkflow。
    """

    decision = StrategyRegistry().plan(requirement)
    agent_strategy = None
    if decision.strategy_kind == "generic_agent":
        spec = requirement.get("spec")
        mode = spec.get("reasoning_mode", "react") if isinstance(spec, dict) else "react"
        if mode not in {"react", "plan_and_execute"}:
            raise ValueError("unsupported agent strategy")
        agent_strategy = mode
    return {
        "source_kind": "work",
        "status": "queued",
        "strategy_kind": decision.strategy_kind,
        "executor_key": decision.executor_key,
        "executor_version": decision.executor_version,
        "strategy_policy_version": decision.strategy_policy_version,
        "agent_strategy": agent_strategy,
        "accepted": True,
    }


def admit_chat(agent_strategy: str = "react", *, fixed_html: bool = False) -> dict[str, object]:
    """模仿聊天 Run 插入。执行器在这里写死，不查询 Work 注册表。"""

    if fixed_html:
        return {
            "source_kind": "chat",
            "status": "queued",
            "strategy_kind": "fixed_workflow",
            "executor_key": "artifact_html",
            "executor_version": 1,
            "strategy_policy_version": 1,
            "agent_strategy": None,
            "accepted": True,
        }
    if agent_strategy not in {"react", "plan_and_execute"}:
        raise ValueError("unsupported agent strategy")
    return {
        "source_kind": "chat",
        "status": "queued",
        "strategy_kind": "generic_agent",
        "executor_key": "chat_agent",
        "executor_version": 1,
        "strategy_policy_version": 1,
        "agent_strategy": agent_strategy,
        "accepted": True,
    }


def should_start(run: dict[str, object], *, execution_exists: bool, temporal_run_id: str | None) -> bool:
    """模仿 prepare_start 的启动许可，不连接 Temporal。

    已有执行记录时，只有 Temporal Run ID 仍为空且 Run 还在排队或运行，才用同一个
    Workflow ID 重试。没有执行记录时，只有 queued 才插入并允许启动。
    """

    if execution_exists:
        return temporal_run_id is None and run["status"] in {"queued", "running"}
    return run["status"] == "queued"


def choose_branch(snapshot: StrategySnapshot) -> str:
    """模仿 AgentLifecycleWorkflow 在加载快照之后的分支名。

    研究父图是在当前生命周期里直接调用的。它内部仍会启动能力子工作流。
    HTML 则由生命周期自己启动能力子工作流。两条都不是“没有子工作流”。
    """

    if snapshot.strategy_kind == "fixed_workflow":
        if snapshot.executor_key == "artifact_html":
            return "html_capability_child"
        return "research_parent_inline"
    if snapshot.strategy_kind == "deterministic":
        return "reminder_activity"
    return "generic_agent_child"


def finish_lifecycle(branch: str) -> dict[str, str]:
    """记下工作流返回值和 Run 状态由谁写入。Work 完成保持不动。"""

    if branch == "research_parent_inline":
        workflow_return = "report_ready"
        writer = "complete_research_activity"
    elif branch == "reminder_activity":
        workflow_return = "completed"
        writer = "execute_reminder_activity"
    elif branch == "html_capability_child":
        workflow_return = "completed"
        writer = "complete_artifact_build_activity"
    else:
        workflow_return = "completed"
        writer = "finalize_agent_result_activity"
    return {
        "run_status_writer": writer,
        "workflow_return": workflow_return,
        "work_completed": "unchanged",
    }


def reject_tampered(run: dict[str, object]) -> None:
    """冻结字段被改掉时，注册表必须拒绝，不能按新值继续。"""

    tampered = dict(run)
    tampered["executor_key"] = "chat_agent" if run["executor_key"] != "chat_agent" else "work_agent"
    try:
        StrategyRegistry().validate_run(tampered)
    except ValueError as exc:
        if str(exc) != "unsupported frozen execution strategy":
            raise
        return
    raise AssertionError("tampered run was accepted")


def compare_with_production() -> None:
    """用生产 StrategyRegistry 核对教学副本的四条计划。"""

    here = Path(__file__).resolve()
    root = next(
        candidate
        for candidate in here.parents
        if (candidate / "src/run_domain/strategy.py").is_file()
    )
    sys.path.insert(0, str(root / "src"))
    from run_domain.strategy import StrategyRegistry as ProductionRegistry

    teaching = StrategyRegistry()
    production = ProductionRegistry()
    for key in ("artifact_build", "reminder", "research_report", "generic_work"):
        left = teaching.plan({"capability_key": key}).to_dict()
        right = production.plan({"capability_key": key}).to_dict()
        if left != right:
            raise AssertionError(f"plan mismatch for {key}: {left} != {right}")
    try:
        production.plan({"capability_key": "not_registered"})
    except ValueError as exc:
        if str(exc) != "unsupported capability":
            raise
    else:
        raise AssertionError("production registry accepted an unknown capability")


def main() -> None:
    reminder = admit_work({"capability_key": "reminder", "spec": {"content": "开会"}})
    research = admit_work({"capability_key": "research_report", "spec": {}})
    generic = admit_work({"capability_key": "generic_work", "spec": {}})
    planned = admit_work(
        {"capability_key": "generic_work", "spec": {"reasoning_mode": "plan_and_execute"}}
    )
    chat = admit_chat()
    html = admit_chat(fixed_html=True)

    if reminder["agent_strategy"] is not None or reminder["executor_key"] != "reminder":
        raise AssertionError(reminder)
    if research["strategy_kind"] != "fixed_workflow" or research["agent_strategy"] is not None:
        raise AssertionError(research)
    if generic["agent_strategy"] != "react" or generic["executor_key"] != "work_agent":
        raise AssertionError(generic)
    if planned["agent_strategy"] != "plan_and_execute":
        raise AssertionError(planned)
    if chat["executor_key"] != "chat_agent" or chat["agent_strategy"] != "react":
        raise AssertionError(chat)
    if html["executor_key"] != "artifact_html" or html["agent_strategy"] is not None:
        raise AssertionError(html)
    if not chat["accepted"] or chat["status"] != "queued":
        raise AssertionError("chat admission must stay queued")

    for run in (reminder, research, generic, chat, html):
        snapshot = StrategyRegistry().validate_run(run)
        if choose_branch(snapshot) not in {
            "html_capability_child",
            "research_parent_inline",
            "reminder_activity",
            "generic_agent_child",
        }:
            raise AssertionError(snapshot)
        reject_tampered(run)

    if choose_branch(StrategyRegistry().validate_run(research)) != "research_parent_inline":
        raise AssertionError("research parent must be called inside the lifecycle")
    if choose_branch(StrategyRegistry().validate_run(html)) != "html_capability_child":
        raise AssertionError("html must be the capability child branch")
    if choose_branch(StrategyRegistry().validate_run(chat)) != "generic_agent_child":
        raise AssertionError("chat must enter the generic agent child")

    if should_start(chat, execution_exists=False, temporal_run_id=None) is not True:
        raise AssertionError("queued run without execution should start")
    if should_start(chat, execution_exists=True, temporal_run_id=None) is not True:
        raise AssertionError("missing Temporal id should retry the same workflow")
    running = dict(chat)
    running["status"] = "running"
    if should_start(running, execution_exists=True, temporal_run_id="already") is not False:
        raise AssertionError("started workflow must not start again")
    if should_start({**chat, "status": "succeeded"}, execution_exists=False, temporal_run_id=None):
        raise AssertionError("terminal run must not start")

    done = finish_lifecycle("generic_agent_child")
    research_done = finish_lifecycle("research_parent_inline")
    if done["workflow_return"] == done["work_completed"]:
        raise AssertionError("workflow return must stay distinct from work completion")
    if done["run_status_writer"] != "finalize_agent_result_activity":
        raise AssertionError(done)
    if research_done["workflow_return"] != "report_ready":
        raise AssertionError(research_done)
    if research_done["work_completed"] != "unchanged":
        raise AssertionError("research workflow return must not complete the Work")

    try:
        admit_work({"capability_key": "dream", "spec": {}})
    except ValueError as exc:
        if str(exc) != "unsupported capability":
            raise
    else:
        raise AssertionError("unknown capability was planned")

    compare_with_production()
    print("run-boundary demo: 6 admissions, 5 validations, start gate, terminal split")


if __name__ == "__main__":
    main()
