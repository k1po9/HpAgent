# 执行、状态与恢复

[Chat 应用命令](../../src/application/chat/)和 [Work 准入](../../src/application/work/admit_work_run.py)把输入转为有限 Run，并在同一数据库事务提交业务状态与 Outbox。Chat 在 Conversation 锁下占用唯一 active 槽，写入用户消息和助手占位。Work 只写自身关联，细节归 [Work](work.md)。QQ 外层事务用 savepoint 保护接收回执，显式 HTML 命令在 Artifact/Version 事务内借用 SendMessage。独立应用用例拥有 UoW 和有限事务重试，`execute_in_uow` 只借用调用方事务。

## L2 执行接手与恢复

~~~mermaid
flowchart TD
    Command["Chat / Work 准入"] --> Fact["提交 Run + Outbox"]
    Fact --> Claim["Dispatcher 认领事件"]
    Claim --> Prepare["PG 准备启动事实"]
    Prepare --> Temporal["启动或确认稳定 Workflow ID"]
    Temporal --> Route["Lifecycle 加载冻结策略"]
    Route --> Activity["Activity 执行与持久回执"]
    Activity --> Terminal["PG 提交业务终态"]
    Claim -. "租约失效回收" .-> Fact
    Temporal --> Reconcile["Reconciler 查询远端事实"]
    Reconcile --> Recovery["按 PG 状态补偿或标记异常"]
    Terminal --> Projection["查询、通知与 SSE"]
~~~

[OutboxService](../../src/web_domain/outbox.py) 和 [WorkflowExecutionStore](../../src/web_domain/workflow_execution.py) 分别拥有短事务。Temporal RPC 在认领和启动准备提交后进行。[Dispatcher](../../src/orchestration/web_dispatcher.py) 使用 `hpagent-web-run-{run_id}`，同 ID 恢复启动事实。[Reconciler](../../src/orchestration/web_reconciler.py) 观察远端并处理缺失终态，Workflow 成功本身不证明业务成功。[Lifecycle](../../src/orchestration/agent_lifecycle_workflow.py) 按 [StrategyRegistry](../../src/run_domain/strategy.py) 办理确定性提醒、固定 Research/HTML 父流程或通用 Agent。通用 Agent 的稳定子 Workflow ID 为 `hpagent-agent-run-{run_id}`，执行 ReAct 或 Plan-and-Execute。业务终态及 Chat、Work 的后续事实由 [RunLifecycleService](../../src/run_domain/lifecycle.py) 在数据库写入。

## L3 Chat 命令到业务终态

~~~mermaid
sequenceDiagram
    participant C as Web 客户端
    participant S as SendMessage
    participant P as PostgreSQL
    participant D as Dispatcher
    participant T as Lifecycle
    participant A as Activity
    C->>S: 发送消息与幂等键
    S->>P: 锁 Conversation，提交 Message、Run、Outbox
    alt 命令响应未知
        C->>P: 通过 API 查询权威状态
        C->>S: 必要时重放原键与原 payload
        S->>P: 读取原命令结果
    else 响应可见
        S-->>C: 业务已接收
    end
    D->>P: 认领并登记启动准备
    D->>T: 稳定 Workflow ID 启动
    T->>A: 加载策略、执行并提交
    A->>P: 终态、Chat 投影、后续事件
    C->>P: 通过 API 读取终态快照
~~~

## 执行权与恢复

- Work 协调权、[Execution attempt/segment](../../src/run_domain/execution.py) 租约与 fence、显式资源锁、[跨进程容量](../../src/resources/capacity.py)分别核验。串行规划步骤复用 Execution，只读并行子执行有独立身份。旧 attempt 的迟到回执可留下原生产事实，不能推进新 revision 或写新 transcript。
- [Operation 与生产回执](../../src/run_domain/results.py)依赖稳定操作键、attempt、payload 与提交 fence。审批等待可释放 segment，恢复重新取得执行权。工具副作用未知保持待决，见[工具](tools.md)。使用冻结资源仍复验当前授权，见 [Workspace](workspace.md)。
- 新 Agent Run 在准入时冻结 Agent 策略。同 Run 的恢复用原快照，新 Run 读取当前策略。历史缺失字段走明确兼容规则，非法或未知快照不退回当前配置。命令响应未知先查询，继续使用原幂等键和原 payload。
- 取消 Run、停止 Work、文件发布、Workspace 保存、渠道 accepted 与用户验收是独立事实。已发送的外部操作没有可验证回执时保留不确定状态。QQ 超时通知和投递见[交互](web-ui.md#qq-入站与投递)。

## 模型请求与费用

[模型客户端](../../src/resources/model_client.py)按 entitlement/tier 选择端点并规范化请求，包括检查 tool-call/result 配对。[快照](../../src/resources/model_input_snapshot.py)冻结确定的请求后，[预算协调器](../../src/resources/model_budget_coordinator.py)在同一事务按 Account UTC 日、Work（如适用）、Run 顺序预留。发送前重新检查 fence、账号权限和原预留，再登记唯一 dispatch 资格并发送。快照证明准备完成，dispatch 表示可能发送，回执和用量另行提交。

未取得发送资格的原预留可释放，已登记发送而无回执按估算收敛。Run 终态事务处理遗留账本，保留绑定的原 UTC 日，迟到实测不能覆写已结算记录。预算结算不代为决议工具或投递的未知副作用。模型分类与自动重试见 [model_failures.py](../../src/resources/model_failures.py)。独立 Artifact 命令仍显式采用自己的原预算默认值，详见[构造入口](../../src/application/artifacts/commands.py)。

## Temporal 注册与兼容

| 队列 | 运行入口与职责 |
| --- | --- |
| `hpagent-web-lifecycle` | 主 Worker 的 [Lifecycle 和 NormalizeDocument Workflow](../../src/orchestration/web_workers.py)，承载策略加载、终态及部分专业 Activity。 |
| `hpagent-web-agent` | 主 Worker 的 Agent、ReAct、Plan-and-Execute、步骤、工具、委派、能力 Harness 与静态子 Workflow。 |
| `hpagent-task-queue` | 主 Worker 默认指标/旧反思队列。Reflect Workflow 保持注册，启动删除旧反思 Schedule，并尝试创建每 30 分钟的指标 Schedule。 |
| `hpagent-document` | [独立 Document Worker](../../src/orchestration/document_worker.py)注册重型规范化 Activity。产品路由见 [Workspace](workspace.md#文档转换)。 |

Work 到期评估走 PostgreSQL，[记忆指标调度](../../src/orchestration/memory_schedules.py)走 Temporal。Workflow 只编排，数据库、模型、网络、文件和工具 I/O 在 Activity/Adapter 中。保留已录制的 Workflow 名称、队列、输入和活动契约。修改前检查间接导入，见[选测](../development/testing.md#执行注册与回放)。API 就绪、Worker 就绪和真实服务可用分别验证。

当前 Outbox 的 ack 依赖 worker ID 与状态，复用同 ID 后迟到 ack 的风险需要专门复现。Dispatcher 日志中的 processed 也不能替代数据库确认。发现队列或投影异常时按[运行手册](../operations/runbook.md)查权威事实。
