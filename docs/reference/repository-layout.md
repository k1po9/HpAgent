# 按修改任务找代码

从[架构总览](../architecture/overview.md)挑出所属领域。下面指向现行组合与业务入口，详细的表写入归[持久化参考](persistence.md)，配置按[实际消费者](configuration.md)查找。

| 修改范围 | 从这里开始 |
| --- | --- |
| FastAPI、认证、请求依赖 | [应用工厂](../../src/web_api/app.py)、[lifespan](../../src/web_api/lifespan.py)、[routes](../../src/web_api/routes/)、[dependencies](../../src/web_api/dependencies.py)、[账号](../../src/account/) |
| 主 Worker、注册与后台任务 | [main](../../src/main.py)、[worker](../../src/orchestration/worker.py)、[worker_dependencies](../../src/bootstrap/worker_dependencies.py)、[durable_runtime](../../src/bootstrap/durable_runtime.py)、[web_workers](../../src/orchestration/web_workers.py)、[worker_tasks](../../src/orchestration/worker_tasks.py) |
| Chat 接收、重试、取消 | [Chat](../../src/application/chat/)、[共享取消](../../src/application/run/)、[RunRepository](../../src/persistence/runs.py) |
| QQ 收发和接收回执 | [OneBot11](../../src/channels/onebot11.py)、[Ingress](../../src/application/ingress.py)、[QQ 外层命令](../../src/application/surfaces/conversation.py)、[Delivery](../../src/delivery/service.py)、[发送适配](../../src/application/qq_delivery.py) |
| Work 需求、控制、调度 | [应用入口](../../src/application/work/)、[领域规则](../../src/work_domain/)、[调度进程循环](../../src/orchestration/work_schedule.py) |
| Run 执行与恢复 | [Outbox 分发](../../src/orchestration/web_dispatcher.py)、[对账](../../src/orchestration/web_reconciler.py)、[生命周期](../../src/orchestration/agent_lifecycle_workflow.py)、[Run 事实](../../src/run_domain/)、[Agent Workflow](../../src/agent_workflows/)和[Activities](../../src/agent_activities/) |
| 模型、工具、能力与记忆 | [模型资源](../../src/resources/)、[ActionRuntime](../../src/actions/runtime.py)、[Sandbox](../../src/sandbox/)、[能力组合](../../src/agent_activities/composition.py)、[Context Assembly](../../src/application/context_assembly.py)、[Memory](../../src/memory/) |
| 文件、授权、成果 | [Workspace](../../src/workspace/)、[文件路由与发布](../../src/file_runtime/)、[Artifact 命令](../../src/application/artifacts/)、[结果采用](../../src/run_domain/acceptance.py)、[文件清理](../../src/web_domain/file_cleanup.py) |
| Web 会话、交互与恢复 | [App](../../web/src/App.tsx)、[store](../../web/src/store/)、[run/feed](../../web/src/sse/)、[API 客户端](../../web/src/api/)、[组件](../../web/src/components/) |
| 部署与验证 | [Compose](../../docker-compose.yaml)、[Makefile](../../Makefile)、[CI](../../.github/workflows/ci.yml)、[脚本索引](../../scripts/README.md)、[测试选择](../development/testing.md) |

## 推荐的调用链

1. 从 [SendMessage](../../src/application/chat/send_message.py)看命令接收、调用方 UoW、Chat Run 和 Outbox，再对照 [Chat 测试](../../test/web_persistence/test_conversation_commands.py)。
2. 对照 [AcceptWork](../../src/application/work/accept_work.py)、[AdvanceWork](../../src/application/work/advance_work.py)和 [AdmitWorkRun](../../src/application/work/admit_work_run.py)，区分委托、调度和有限执行。
3. 顺着 [WorkflowExecutionStore](../../src/web_domain/workflow_execution.py)、[Run 生命周期](../../src/run_domain/lifecycle.py)与查询端投影，核对业务终态和远端观察的边界。

前端组件与样式入口见[前端地图](frontend-map.md)。
