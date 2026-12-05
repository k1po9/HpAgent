# 工具发现、授权与执行

[worker_dependencies.py](../../src/bootstrap/worker_dependencies.py) 负责加载工具来源，[SandboxManager](../../src/sandbox/sandbox_manager.py) 为具体 Execution 绑定可执行工具，[ActionRuntime](../../src/actions/runtime.py) 组织选择、执行和结果投影。角色允许、资源可用与工具已注册分别由策略、当前资源和 Registry 判定。

## L2 工具目录与 Execution 注册

~~~mermaid
flowchart TD
    Config["Native / MCP / Skill / Rules YAML + Server 连接"] --> Load["统一加载与校验"]
    Load --> Sources["启用的工厂 / MCP 白名单与发现 / 已加载的 Instruction Skill"]
    Load --> Policy["ToolPolicy 角色与 exposure"]
    Sources --> Catalog["Worker ToolDefinitionCatalog"]
    Catalog --> Index["可选向量索引"]
    Sources --> Bind["SandboxManager 绑定 Execution"]
    Policy --> Bind
    Bind --> Registry["Execution ToolRegistry"]
    Resources["当前资源与分支范围"] --> Router["ToolRouter"]
    Registry --> Router
    Index -. "只对合法名字排序" .-> Router
    Router --> Manifest["CandidatePolicy / ActionRuntime / 本轮模型清单"]
    Policy --> Root["根执行工具的发现与授权"]
    Root --> Manifest
    Manifest --> Activity["Tool Workflow / Activity"]
    Activity --> Registry
    Policy --> Activity
~~~

## 声明、选择与执行授权

[统一加载入口](../../src/application/tool_policy.py)把三类来源的开关和 [Rules](../../config/tools/rules.yaml) 的分组、角色与 exposure 编入 ToolPolicy。Worker 声明目录只接收已启用且可加载的工具。不同角色由各 Execution 的 SandboxManager 按 ID 授权和注册。根执行的联网、专业能力、成果处理、委派与 Main 回答动作在各自入口读取同一策略。关闭工具会从目录、执行注册、检索候选和模型清单中排除。本地 Native、Web Run 文件工具、MCP 与 Instruction Skill 各自按配置及运行条件注册，可以在同一个 Execution 中共存。工具执行继续检查服务、渠道、文件范围、分支授权和预算。

[MCP Adapter](../../src/sandbox/tools/adapters/mcp.py) 连接全局与 Server 均开启的来源，将 `tools/list` 与配置的 `server`／`remote_name` 逐项匹配。进入目录与执行注册表的是稳定的内部 ID，远端调用使用真实名称。同名远端工具可以由不同 Server 提供，分别使用自己的描述增强、副作用分类和返回变换。连接失败或启用项缺失会标记来源不完整。已断开的连接在执行注册表的查询和调用入口都不可用。

只读子 agent 的 `grant=parent_read_only_subset` 是执行约束：父侧从当轮已登记且本角色允许的只读工具中选择 `branches[].tool_names`，服务器检查父侧清单并固定到子 Execution 的 `resource_scope`；子注册表在检索前再取父侧名单、子角色工具组和可信只读元数据的交集。工具执行仍检查分支范围与当前资源权限。共享 `web_search/web_fetch` 当前只支持根执行，不在可委派清单中；Research/HTML/规划/评估模型没有自主工具列表，不能通过修改配置赋予工具循环。

本轮模型输入附带服务器计算的实际工具名与 `delegatable_tools`，后者仅在提供 `delegate_work` 时展示。角色提示词中的工具指导不代表本轮可用；工具描述和参数 schema 仍来自可信注册定义，不从 YAML 接受任意实现或 Workflow 名称。配置操作与生效边界见[配置参考](../reference/configuration.md#agent-工具分配)。

Actions 通过统一调用契约暴露本地工具和已配置的 MCP Server。Tool Retrieval 选择数量受限的相关工具，仓库模型配置取 12。关闭语义检索后上限仍生效。配置上限容不下当前保留入口时，工具选择会在模型分发前报错。Side-effect Metadata、稳定 Operation ID、Budget 和 Reconciliation 共同保护可重试执行。Shell 类操作仍由获授权的执行角色在原隔离条件下使用。

Main 把用户请求和当前 Run 文件类型交给[意图选择](../../src/sandbox/tools/routing/main_intents.py)。Work 管理、文件发现／读取／分析／生成／修改／转换、Web 搜索与读取、Research、HTML 和成果动作均按意图暴露。变更 Work 时可用同一条路由提供查找任务和读取版本所需的入口。Capability Discovery 和 Web 可用性仍由 Activity 注入，选择结果与注册表工具共用上限。`respond_directly` 继续由 Main 协议附加，强制收尾轮只发送该工具。Code 和 Shell 移出 Main 的角色授权。Generic Work 和子执行继续使用原有工具选择与权限边界。

Main 启用 Tool RAG 时，[Router](../../src/sandbox/tools/routing/router.py) 对每个配置领域同时计算关键词分 K、领域语义分 E 和工具意图分 I。按 `0.20 × K + 0.35 × E + 0.45 × I` 计算综合分 S。S 至少为 0.62 且 I 至少为 0.35 的领域按 S 降序进入召回，同分按领域 ID 排序。请求已与配置领域关联但没有领域准入时，保留普通非 MCP 候选。只有无法关联到配置领域时才回退到全局 MCP 语义检索。命中后每个领域只对本领域已获授权且可运行的 MCP 工具召回和重排，重排输入补充能力和意图示例。本地意图筛选与 MCP 领域评分独立。

Worker 启动时预计算并在进程内缓存领域描述和示例、工具能力及工具意图示例的向量。每轮请求向量复用到 E、I 和后续召回，原有工具 hint 仍按各自文本检索。可恢复的请求向量故障会记录降级。此时 MCP 评分无法完成，普通候选可沿授权集合降级。

[候选合并](../../src/sandbox/tools/routing/policy.py)先保留 ALWAYS 和 FRONT_DOOR，再为每个命中的领域考虑一个核心工具。核心工具与递归依赖使用同一个名额分配决策，共享依赖只占一个名额。依赖不可用或剩余名额不足时跳过整组，剩余名额给普通语义候选。Main 全局回退中的 MCP 候选也遵守依赖完整性。领域识别、排序、核心、依赖和跳过原因进入工具选择日志，模型调用日志保留最终清单。依赖只影响暴露，实际调用仍由模型按工具回执决定。

Sandbox 按 `execution_id:lease_token` 绑定实例；不同 attempt 不共享 Registry 或 hints。Manager 的创建、销毁、空闲清理与关闭仍为无 await 的同步操作，由同一 `threading.RLock` 保护关闭检查、存在性检查、完整本地构造与登记。创建失败销毁本次实例并移除残留映射，不关闭 Worker 共享依赖；关闭后拒绝迟到创建。锁不跨工具执行、lease yield 或 await，不承担 Task 间的异步互斥。

Worker 在接活前从现有工厂、已连接 MCP 缓存与 Instruction Skill 投影 `ToolDefinitionCatalog`，只保存声明，不持有执行闭包或运行身份。内置声明取已启用工具的并集，实际授权仍由各 Execution 的 Registry、角色和当前资源范围决定；Sandbox 创建、销毁不再同步全局索引。MCP 来源不完整时，索引只保留仍配置启用且来源匹配的旧声明。关闭或移出配置的工具 ID 从新活动索引移除。即使保留了可复用的向量，检索也只接收当前 Execution Registry 内已授权且可用的工具名。首次启动没有可用索引且目录不完整时拒绝启动。

工具索引按包含 routing 的定义 hash 复用不变向量；Embedding 故障、数量/维度错误、非有限值和全零向量均拒绝。更新写入临时 Chroma Collection，核验名称、声明 hash、数量、文档和维度后，以临时文件、fsync 和原子替换发布索引目录下的 `active.json`。指针及 Collection 记录非秘密的模型身份、维度和格式；新模型向量不能查询旧模型索引。失败保留旧活动索引，重启验证当前/上一个集合；不可恢复选择错误通过 `ToolRetrievalError` 在模型分发前终止。可恢复依赖故障按下面的授权候选规则降级。启用 RAG 后初始化失败也不静默关闭 RAG。

每个索引目录只允许一个 Worker 写入。正常保留当前和上一个可用 Collection；更早集合只在同步安全点确认没有活动查询、且没有外借 Collection 句柄时清理，否则记录延迟清理并暂留。外借句柄无法证明释放时，本进程持续保留，到下一次启动再核对。ToolVectorStore 由 Worker 原有 AsyncExitStack 管理异步初始化、正常关闭和启动失败清理。PersistentClient 初始化、Collection 读写/元数据与指针文件 I/O 均经 Store 内专用 ThreadPoolExecutor（单线程），最多容纳 8 个运行或排队的底层任务；满额通过 ToolRetrievalError（tool_retrieval_pool_saturated）标记可恢复依赖故障，由选择层降级。Embedding/Reranker 网络调用继续 await 原客户端。容量只在底层 future 完成时释放；取消 awaiter 不提前释放物理查询引用或同步写保护，已开始的写入继续完成验证、发布或失败清理。关闭拒绝新提交、取消未开始的任务，并异步等待运行任务结束；已经关闭后完成的 Embedding 不再提交写入。

选择结果沿现有 `SemanticRetrievalResult` → `ToolSelectionResult` → Sandbox → ActionRuntime → Activity 传递，区分 `success`、`degraded`、`no_eligible_tools` 与 `failed`。`no_eligible_tools` 表示当前没有可暴露的合法普通工具，检索正常但无命中仍是 `success`。Embedding/Chroma 的超时、连接故障、限流等明确可恢复依赖故障，从当前 eligible/allowed 集合按稳定名称顺序回退；Reranker 的可恢复故障优先沿用有效 Chroma 排序。所有路径复用 CandidatePolicy 保留 ALWAYS/FRONT_DOOR、去重及普通候选数量上限，保留集合超限明确失败。权限、配置、索引模型不匹配、响应契约和程序错误不会降级；取消继续传播。`failed` 在模型分发前以工具选择错误阻断，不计作模型 Provider 故障。

主动关闭 RAG 记为 `rag_enabled=false` 并走有上限的合法候选选择；启用后的初始化失败继续阻止 Worker 启动，不能冒充关闭。每次选择重新读取 hints、上下文与权限事实，不缓存工具清单。结构化日志记录选择状态、阶段/错误码、Execution 身份、Main 命中的工具意图和最终 manifest。完整选择 audit 随结果返回，进程日志不包含查询或资源正文。Generic Work 的 root 工具和分支的父清单／只读交集继续沿原路径处理。工具执行时复验权限。

## L3 工具执行与重放

~~~mermaid
sequenceDiagram
    participant W as ToolExecutionWorkflow
    participant A as Tool Activity
    participant P as PG Operation / Receipt
    participant S as ActionRuntime / Sandbox
    W->>A: 稳定 Operation ID 与调用
    A->>P: 检查 fence、预算与调用事实
    alt 已有可用回执
        P-->>A: 复用原结果
    else 具有本次执行资格
        A->>S: 复验工具开关、角色、当前资源与实际工具
        S-->>A: 工具结果
        A->>P: 完成 Operation 与观察
    else 外部副作用未知
        A->>P: 保留 uncertain，等待原操作对账
    end
    A-->>W: 结果或稳定失败
~~~

[工具 Workflow](../../src/agent_workflows/tool_execution.py)负责审批、等待和调用 Activity。[执行 Activity](../../src/agent_activities/runtime.py)依据冻结 Agent 策略、Operation、当前授权和生产 attempt 决定是否执行或重用。写工具需声明可信副作用类别。非幂等写入已经开始却缺少可靠回执时，保留原操作及不确定状态。新 attempt 仍复验 fence、角色和资源，旧回执不能据此覆盖当前 transcript。

[ActionRuntime](../../src/actions/runtime.py)分别处理原始结果和模型观察。可内联的原始结果写持久 transcript，较大结果可按既有文件发布能力生成引用，发布失败记录可用性与处理原因。模型观察独立限制长度并可用摘要，不能据摘要推断原始字节可读。诊断记录执行身份、选择状态、耗时及结果处理计数，不公开查询或资源正文。

Worker 按 Skill 配置读取已启用文件，只注册 Instruction，包括显式 instruction YAML 和未声明 pipeline 的 [SKILL.md](../../tools/skills/pdf-processing/SKILL.md)。Pipeline 引擎保留兼容实现，现行加载、注册和构建入口都将它排除。配置优先级见[配置参考](../reference/configuration.md)，能力注册见[扩展指南](../development/extending.md)。
