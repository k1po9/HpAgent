# PostgreSQL 数据与写入责任

PostgreSQL 维护业务行、事务状态与授权。Temporal 历史、Redis 状态、Hindsight 语义索引和文件字节的分工见[总览](../architecture/overview.md)。

## L2 核心关系

~~~mermaid
erDiagram
    ACCOUNT ||--o{ CONVERSATION : owns
    ACCOUNT ||--o{ WORK : owns
    ACCOUNT ||--o{ RUN : owns
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION o|--o{ RUN : chat_source
    WORK o|--o{ RUN : work_source
    WORK ||--|{ WORK_REQUIREMENT : revisions
    WORK_REQUIREMENT o|--o{ RUN : freezes
    RUN ||--|{ RUN_EXECUTION : contains
    RUN o|--o{ OUTBOX_EVENT : optional_run_link
~~~

Chat Run 有 Conversation 来源，Work Run 引用固定 Work requirement revision。数据库触发器为新 Run 建立唯一 root Execution，可在同 Run 下另建分支。Outbox 也可记录不属于某个 Run 的事件。

## 事务与主要写入者

| 事实 | 编排与写入 |
| --- | --- |
| Account、绑定、会话、消息、幂等 | [注册](../../src/account/registration_service.py)处理账户、凭据与权益。Chat、QQ 和 Artifact 应用用例持有事务，借用[会话、消息、Run 与幂等仓储](../../src/persistence/)。QQ 在同一外层 UoW 保留 receipt，用 savepoint 隔离拒绝。 |
| Work、需求、调度、唤醒 | [Work 应用层](../../src/application/work/)协调窄仓储的 works、requirements、schedules、occurrences、wakeups、events。调度评估与分发各自提交。事件、通知和 Outbox 在同一调用方事务。 |
| Run、Execution、回执 | [RunRepository](../../src/persistence/runs.py)分别插入 Chat 与 Work。[执行与结果规则](../../src/run_domain/)和 [AgentDataStore](../../src/agent_activities/store.py)写 segment、attempt、fence、操作、回执与 transcript。[RunLifecycleService](../../src/run_domain/lifecycle.py)提交终态。 |
| Outbox、远端执行观察 | 应用或领域追加 Outbox。[OutboxService](../../src/web_domain/outbox.py)拥有认领和回收短事务，[WorkflowExecutionStore](../../src/web_domain/workflow_execution.py)保存启动准备及远端观察。外部 RPC 在提交后执行。 |
| 候选、文件、版本与成果 | [ResourcePolicy](../../src/workspace/resources.py)写 grant 与冻结范围，[WorkspaceCatalog](../../src/workspace/catalog.py)写入口、版本与保存，[OutputPublisher](../../src/file_runtime/output.py)登记发布。Artifact 版本、能力结果、父侧采用有独立写入者。 |
| 预算、容量、发送 | 准入创建预算。[预算协调器](../../src/resources/model_budget_coordinator.py)维护跨 Account/Work/Run 账本，快照与 dispatch 分开。[容量票据](../../src/resources/capacity.py)不承载 Execution 租约。 |
| Memory 与投递 | [记忆治理](../../src/application/memory_governance.py)和 [MemoryStore](../../src/persistence/memory.py)写来源、epoch/generation 与治理记录。[Delivery](../../src/delivery/service.py)写目标、分片回执、决议。 |

[UnitOfWork](../../src/persistence/uow.py)持有连接和提交权。传入现有 UoW 可用同一连接和 savepoint，内层退出不会独立提交外层事务。Repository 借用 UoW。应用、领域和 adapter 内仍有直接 SQL，改约束应检查所有写入路径。

## 约束与迁移

- Schema 用账号过滤和复合归属约束隔离资源。对话、Work、运行、结果和文件关联均要验证账号归属。聊天单 active 槽、Work revision、root Execution、租约与 CAS 有各自的保护点。
- [角色初始化](../../persistence/docker-init/01-roles.sql)和[迁移链](../../persistence/migrations/)向 API、Worker 授最小权限。业务角色与迁移角色分开。
- [迁移器](../../src/persistence/migrate.py)按序执行 SQL，持有 advisory lock，记录 SHA-256。API/Worker 启动验证迁移及 checksum。已应用迁移保持原样。空库初始化、历史库升级和物理恢复分别处理。
- 改写入行为应检查[持久化测试](../../test/web_persistence/)与[隔离要求](../development/testing.md)。部署和恢复见[部署](../operations/deployment.md)与[备份恢复](../operations/backup-restore.md)。
