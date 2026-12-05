# 测试与验证

## 分层和环境

| 层 | 入口 | 范围与副作用 |
| --- | --- | --- |
| 文档/脚本隔离测试 | `make docs-check scripts-test` | 不访问业务库或模型；脚本测试使用独立文件和本机隔离HTTP服务。 |
| 架构/接入离线门禁 | `make architecture-check` | 捕获真实 Worker 组装，校验目录/绑定/工具配置/队列/重复注册、全部注册 Workflow sandbox 与共用接入契约；不连接 PG、Redis、Temporal 或 Provider。报告含具体边界，非零表示拒绝。 |
| Python静态/单元 | `make lint typecheck test-unit` | 先安装requirements-dev；单元集排除postgres与temporal标记，`test-existing`是兼容入口。 |
| PG领域契约 | `make test-db` | 收集全部postgres且非temporal测试，排除web_api；包括Work、Conversation、持久化与权限。fixture可能TRUNCATE，必须专用可丢弃库。 |
| API契约 | `make test-api` | web_api中postgres且非temporal测试；需要专用PG，部分用例还需Redis。 |
| Temporal/replay/SIGKILL | `make test-temporal`；回放fixture在单元集中 | 按temporal标记收集全部目录，包括Work、Research、Document与Worker终止恢复；使用独立PG/Redis和专用Temporal，不对共享业务环境执行kill harness。 |
| 前端静态/单元 | `make ci-web` | ESLint/Prettier、TypeScript、Vitest和构建；不是浏览器或真实Provider证明。 |
| 构建产物合同浏览器 | `make e2e-contract` | `playwright.entry.config.ts`，API/Auth路由夹具；不访问PG/Redis/模型。 |
| 源码夹具浏览器 | `cd web && npm run test:e2e:fixtures` | 本地组件 harness / 路由夹具；无后端，默认5312，可用 `HPAGENT_FIXTURE_PORT` 覆盖。 |
| 正式API浏览器 | `make e2e` / `make e2e-canonical` | 真实API/PG/Redis/File Store，Fake执行器；会迁移、注册账户并写业务夹具。 |
| 发布/真实链路 | [脚本索引](../../scripts/README.md)中的release/model/benchmark入口 | 可能构建/启动服务、调用真实模型或对外请求，不作为安全日常测试运行。 |

## 后端环境

宿主安装 `requirements-dev.txt`，从仓库根执行。三个DSN应指向同一**专用测试库**的migration/API/worker角色；Redis、文件目录、Temporal namespace与端口也要隔离。

```bash
export MIGRATION_DATABASE_URL='postgresql://MIGRATION_ROLE:PASSWORD@localhost:5434/hpagent_test'
export APP_DATABASE_URL='postgresql://API_ROLE:PASSWORD@localhost:5434/hpagent_test'
export WORKER_DATABASE_URL='postgresql://WORKER_ROLE:PASSWORD@localhost:5434/hpagent_test'
export HPAGENT_MIGRATIONS_DIR="$PWD/persistence/migrations"
export REDIS_URL='redis://localhost:6379/15'
# 测试数据库及角色由操作员预先建立；不从业务库复制未经脱敏的数据。
make migrate
make test-db test-api
```

四个入口与CI共用同一选择规则；支持`PYTEST_ARGS='-x --junitxml=/tmp/results.xml'`追加pytest参数。基础设施入口使用`--require-test-services`，在任何fixture执行前检查被选中测试所需的三个DSN、Temporal地址/namespace与Redis配置，缺失时失败。使用数据库fixture的测试必须标记postgres，真实Temporal测试必须标记temporal。收集用例可以直接执行`python3 -m pytest --collect-only -m temporal test`，不会运行fixture或要求服务在线。

Makefile 向测试及其子进程导出当前仓库、`src` 与 `test` 的绝对导入路径，已有
`PYTHONPATH` 保留在其后；直接调用 pytest 执行 SIGKILL 用例时仍须自行设置这些路径。
Artifact 持久化测试通过显式 `file_store_root` fixture 使用每例临时目录，不依赖业务
`FILE_STORE_ROOT` 或共享文件存储。

Temporal验收还需显式设置`TEMPORAL_HOST`指向独立测试服务，设置`TEMPORAL_NAMESPACE`与`TEMPORAL_TEST_NAMESPACE`为该服务上已创建的同一测试namespace（独立自动初始化服务可使用default），再运行`make test-temporal`。该入口包含会启动并终止测试Worker的用例，子进程须能访问同一专用PG/Redis。缺少服务配置不算测试跳过或通过。

使用完整迁移链和原checksum；旧业务库门禁见[部署](../operations/deployment.md)。`make db-up`只启动Compose所配置的数据库，不能据此认为它就是专用测试库。`make test`包括基础设施集合，运行前必须检查fixture要求。

静态检查范围：Ruff覆盖Conversation、Web、Work、Run、Application、Bootstrap、Agent Workflow/Activity、Orchestration、Research及全部test；mypy覆盖Conversation、Web、Persistence、Web API、Work、Run与Agent Workflow。OneBot11、共享发送回执及 Delivery 已纳入 Ruff；其他通用能力/渠道适配包尚未全部纳入，不以这两个命令证明全仓库静态检查通过。

## 业务命令与持久化选测

先沿[当前应用入口](../reference/repository-layout.md)确定实际改动，再从已有测试选择受影响路径。下面是选测索引，不是每次修改必须全部执行的清单。

| 实际改动 | 优先复用的现有测试与行为断言 |
| --- | --- |
| Chat 发送、重试、共享取消 | `test/web_persistence/test_conversation_commands.py`、`test_command_service.py`、`test_outbox_and_lifecycle.py`：跨实例幂等、同 Conversation 单槽、唯一直接 retry child、Outbox 失败整组回滚 |
| HTTP 组合根与响应 | `test/web_api/test_phase_b_api.py`、`test_work_foundation.py`：原响应、重放、busy、Work revision/control 和跨账号可见性 |
| QQ 身份、绑定与 receipt | `test/web_persistence/test_qq_canonical_ingress.py`：稳定消息键、重投、busy receipt、撤销身份、外层失败回滚 |
| Artifact 与资源撤权 | `test/web_persistence/test_web_artifacts.py`、`test_workspace_v41_p2.py`：Version/Run 原子创建、HTML retry 冻结输入、撤权后的读/retry 拒绝与取消 |
| Work 接受、推进、调度与终态 | `test/work_domain/test_foundation.py`、`test_time_policy.py`、`test_execution_strategy.py`、`test_progress.py`、`test/web_persistence/test_durable_review_regressions.py`：接受不建 Run、当前协调权/revision、wakeup 去重、逐 Work 失败隔离及后续恢复 |
| 预算、保存门禁与完成证据 | `test/work_domain/test_save_admission.py`、`test_completion_contract.py`、`test/web_api/test_work_save_admission.py`：门禁拒绝不提前准入，当前证据与保存事实分别核验 |
| import、注册与 Workflow sandbox | `make architecture-check`；涉及真实 Workflow 行为再按改动选 `make test-temporal` 中的 replay/恢复用例 |

例如，仅修改 Chat 接收接缝时，在准备好上述显式专用数据库后执行：

```bash
PYTHONPATH="$PWD:$PWD/src:$PWD/test" python3 -m pytest --require-test-services \
  -m 'postgres and not temporal' test/web_persistence/test_conversation_commands.py
```

复用原有业务结果断言；只有改动引入的风险无法从已有结果观察时才最小补测。API TestClient、Mock 连接清理、隔离 PG、Temporal 契约和真实外部链路的证据应分别报告；skip、deselected、服务缺失均不算通过。一次性选测 runner、日志及 JUnit 留在仓库外或忽略目录，不升级为正式工具或提交阶段报告。

`test/test_memory_quality_config.py::test_snapshot_tracks_model_selection_but_not_main_recall_instruction` 有已知环境依赖：继承进程中的 `HINDSIGHT_API_LLM_MODEL` 可覆盖测试改变的 `MINIMAX_STANDARD_MODEL`，导致预期变化的配置 hash 不变。配置回归前检查覆盖变量的来源，不打印凭据；遇到此失败应如实单列，不能通过修改业务配置、跳过测试或把其他套件通过当作它通过。

## 执行注册与回放

运行 `make architecture-check` 核对组合目录、队列注册、Workflow sandbox 及相关契约。仅验证历史兼容可从仓库根用 `PYTHONPATH=src:test python3 -m pytest -q test/test_agent_segment_replay.py`，读取[现行 Phase 5 夹具](../../test/fixtures/phase5/README.md)。重录与 SIGKILL 需要独立 PostgreSQL、Redis、Temporal namespace、File Store；用例只能中断自己启动的测试进程。

## 工具、记忆与渠道选测

| 改动 | 测试证据 |
| --- | --- |
| 逐工具禁用与角色授权 | [工具策略](../../test/test_agent_tool_policy.py)、[执行与最终清单](../../test/test_durable_agent_hardening.py)、[隔离 PG 的准入与恢复](../../test/work_domain/test_agent_tool_policy_pg.py) |
| Web 文件工具与 Native／MCP／Instruction Skill 共存、关闭项与角色授权、MCP 发现白名单及同名隔离 | [离线注册测试](../../test/test_tool_registration_contract.py)、[MCP 检活脚本测试](../../test/test_mcp_health_script.py) |
| Main MCP 加权与准入边界、请求向量复用、已识别主题隔离、全局回退、领域内重排和依赖权限 | [MCP 领域路由测试](../../test/test_mcp_domain_routing.py) |
| Main 按意图暴露、Code／Shell 角色边界、最终模型请求工具清单和回答协议 | [模型请求清单测试](../../test/test_durable_agent_hardening.py) |
| 声明目录、索引、角色与降级 | [工具注册](../../test/test_tool_registration_contract.py)、[向量索引](../../test/test_tool_vector_store.py)、[ToolRouter](../../test/test_tool_router.py)、[工具策略](../../test/test_agent_tool_policy.py) |
| 文件 Grant、CAS、发布与回收 | [隔离 PG](../../test/web_persistence/)、[Workspace API](../../test/web_api/)、[文件安全](../../test/test_file_workspace_security.py) |
| OneBot11、群窗口、模型背景 | [传输](../../test/test_onebot11_transport.py)、[群窗口](../../test/test_group_context_v2.py)、[组装](../../test/test_group_context_assembly_v2.py)与[接收/投递](../../test/test_group_context_flow_v2.py)。真实 Redis 用例需要显式专用 GROUP_CONTEXT_TEST_REDIS_URL。 |
| Memory 权限、保留与配置 | [质量配置](../../test/test_memory_quality_config.py)、[治理持久化](../../test/web_persistence/test_memory_governance.py)、[Retention](../../test/web_persistence/test_memory_retention.py)。真实 Hindsight 单独验证。 |

MCP 离线夹具关闭全局和真实 Server 开关，连接测试按需启用模拟 Server。真实端点使用 [MCP 检活脚本](../reference/configuration.md#mcp)核对。

## 前端与浏览器

先运行 `make ci-web`。正式构建不包含所有 E2E 文件，完整 TypeScript 检查保留。按风险选 `make e2e-contract` 验证生产构建交互合同，或选 `make e2e-canonical` 验证真实 API 与 Fake 执行器。真实 API 套件使用明确隔离的三个数据库角色、Redis、文件和端口。端口、启动策略及检查见 [Playwright 共用配置](../../web/e2e/config/shared.ts)和 [web/package.json](../../web/package.json)。测试发现、夹具通过、真实系统通过分别记账。

## 真实浏览器全链路

自然语言委托到 Markdown 下载的验证在固定 checkout 中执行。为该 checkout 单独准备 PostgreSQL、Redis、Temporal namespace、File Store 和端口，按[配置参考](../reference/configuration.md#web-retriever-与-research)打开实际检索。真实模型或外部搜索按任务授权运行。

1. 登录网页，从聊天输入框提交普通中文后台请求，页面显示真实任务身份；核对同一原消息只建立一个 Work。
2. 确认接受后关闭标签页或浏览器，断开聊天/SSE，停止前端轮询；后台应自行推进。不要点击 advance 或由脚本补建任务。
3. 稍后重新打开网页，必要时重新登录，从原聊天或任务列表找回同一个 Work，看到权威完成状态。
4. 在本人 inbox 查看完成通知，点击「查看任务」进入对应任务；刷新后无重复完成通知。
5. 在「成果与执行」展开输出文件并下载 Markdown；检查非空中文正文、真实来源链接、准确文件身份，以及登录失效/换账号后的拒绝。当前无普通 Markdown 的页内正文预览。
6. 单独按需要检查目标环境 Worker/API 重建、文件卷权限、网络直连与重启后可读性；不要把隔离短 lease 或夹具恢复结果视为实际部署恢复证明。

保留原消息、Work/revision、后台 Run、工具调用/观察、准确成果/完成证据、通知与接受记录的关联。浏览器截图和 trace 写忽略目录或仓库外。专业报告评分、HTML、长期保存和 QQ 外发不属于此简单文字旅程的门槛。单样例成功不证明任意任务的长期自主能力。

真实 Provider 与 QQ 必须留独立证据。浏览器截屏、日志和 trace 放仓库外或忽略目录。选测中跳过、未执行或仅收集的用例按实际结果报告。
