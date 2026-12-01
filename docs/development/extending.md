# 扩展 HpAgent

先判断改动属于一次普通工具、一个可恢复的专业调用，还是整个有限 Run 的顶层策略。三者的执行与结果边界见[能力架构](../architecture/capabilities.md)。

## 添加普通工具

1. 在[工具来源](../../src/sandbox/tools/)声明可信 Pydantic 参数、名称、结果与副作用类别。原生工具看[工厂映射](../../src/sandbox/tools/local/__init__.py)和[路由约定](../../src/sandbox/tools/routing/contracts.py)。文件工具从当前 Run 的候选、操作权限与输出发布入口取资源。
2. 核对 [Worker 声明目录](../../src/bootstrap/worker_dependencies.py)和 [SandboxManager](../../src/sandbox/sandbox_manager.py)的 Execution 实例注册。在 [agent_tools.yaml](../../config/agent_tools.yaml) 的 `tools` 中声明一次开关和归属组，再核对目标角色是否允许该组。描述与参数 schema 由可信实现提供，角色配置不授予资源权限。
3. 检查无资源、越权、选择降级和正常结果。写入型工具应验证原 Operation 重放、取消与未知副作用。参考[工具契约](../architecture/tools.md)和[现有注册测试](../../test/test_tool_registration_contract.py)。

## 添加 MCP 或 Instruction Skill

MCP 在[服务配置](../../config/mcp/servers.yaml)声明连接和启用状态，凭据由环境传入。[MCP Adapter](../../src/sandbox/tools/adapters/mcp.py)归一工具 schema 与结果，可信副作用仍由实现决定。检查连接发现、角色分配和执行注册。真实 MCP 健康检查可能连接目标服务，按[脚本入口](../../scripts/README.md)执行。

Instruction Skill 按 [SKILL.md 解析器](../../src/sandbox/tools/skills/skillmd.py)的规则提供元数据与正文，并通过 [Worker 加载](../../src/bootstrap/worker_dependencies.py)与角色分配。当前加载入口只接收 Instruction；执行说明见[工具架构](../architecture/tools.md)。

## 添加可组合能力

1. 对照 [CapabilityDefinition](../../src/run_domain/capability_contracts.py)声明版本、输入、服务、结果与约束。从现有 [Text](../../src/agent_activities/text_result.py) 或 [HTML](../../src/web_artifacts/local.py)找最贴近的实现。
2. 在[静态组合目录](../../src/agent_activities/composition.py)登记 definition、binding、Workflow、Activity 和队列。由[组合根](../../src/bootstrap/durable_runtime.py)注入实现，在工具配置声明开关与归属组，再检查组的角色分配。检查未配置服务也能注册兼容历史，准入仍应拒绝不可运行的调用。
3. 使用共享 invocation、segment 和 Operation 边界。父侧通过准确 ResultRef 采用、保存和登记证据。覆盖取消、重复响应、过期 fence 和父 revision。[能力结果契约](../architecture/capabilities.md#父侧采用与验收)

## 修改顶层策略、应用命令或 Workflow

- 顶层策略沿 [StrategyRegistry](../../src/run_domain/strategy.py)、[Work 准入](../../src/application/work/admit_work_run.py)和 [Lifecycle](../../src/orchestration/agent_lifecycle_workflow.py)变化。验证需求输入、策略冻结、终态与 Work 完成证据。
- 独立应用命令拥有 UoW 和有限事务重试，事务内入口借用调用方 UoW。Repository 写指定表。提交前协调状态、事件和 Outbox，提交后才执行外部 RPC。[持久化参考](../reference/persistence.md)
- Workflow 只编排。明确 Activity 队列、超时、重试与永久失败码，体现在当前配置、调用方及 API。保护旧 History 的名称、输入和序列，执行[注册与回放检查](testing.md#执行注册与回放)。
- 测试按能力入口选择现有行为断言。完成后依[文档影响矩阵](../README.md#变更影响矩阵)核查受影响页面和图。
