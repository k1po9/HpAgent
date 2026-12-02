# 前端代码地图

本文供前端开发与 UI 重构定位代码，描述当前职责和调用关系。后续登录后的业务页面以当前登录页 Identity Terminal 的样式为参考；现有工作台主题、布局和动效不构成固定约束。路径和组件名用于查找实现，不要求沿用其组件结构。

## 最短阅读路径

1. [Web 修改指南](../../web/AGENTS.md)：账户隔离、命令恢复、草稿与资源生命周期。
2. 本文：先按功能找到组件、状态、请求和测试入口。
3. [UI 表现层与登录页样式参考](frontend-presentation.md)：正式页改造先了解登录页的设计理念、布局、视觉参数，三个正式页的审美基础，以及当前作用域和样式接入点。
4. [Web 业务与数据契约](../architecture/web-ui.md)：理解必须保持的业务语义；需要时再读 [HTTP API](api.md)。
5. 只读目标功能及其相邻测试，再沿 import 跟踪依赖。无需通读整个前端或后端。

正式页改造从已实现的登录页提取色彩、字体、线条、面板和反馈语言，再按对话、文件、Work 与诊断的阅读和操作需求决定布局、断点、导航及动效。登录页是样式参考，具体参数可调整；旧工作台 CSS、截图及外观测试不构成新设计要求。权限、真实状态、未知命令恢复、输入保护和可访问性仍须保留。

## 技术与启动入口

| 入口 | 当前职责 |
| --- | --- |
| [package.json](../../web/package.json)、[package-lock.json](../../web/package-lock.json) | 依赖和脚本事实。React 19、TypeScript、Vite、Zustand；现有界面同时使用 assistant-ui、Radix Themes、Lobe UI；图标、Markdown 和动效依赖按实际 import 定位。 |
| [index.html](../../web/index.html) → [main.tsx](../../web/src/main.tsx) | React 根、StrictMode、主题 Provider、全局 CSS 和 LobeBoundary。修改全局主题需检查此处的 Provider 和样式导入。 |
| [App.tsx](../../web/src/App.tsx) | 身份恢复与登录/业务内容挂载边界，导入 sessionLifecycle；含登录进入过程的表现逻辑。 |
| [AppShell.tsx](../../web/src/components/shell/AppShell.tsx) | 当前各业务界面、对象详情、账户及操作弹窗的组装入口；同时协调路由恢复、草稿保护与页面可见性。 |
| [vite.config.ts](../../web/vite.config.ts) | `/api`、`/auth` 同源代理，`HPAGENT_API_TARGET`，Vitest/jsdom 配置。开发默认 5173，后端目标默认 8000；真实环境按配置确认。 |
| [tsconfig.build.json](../../web/tsconfig.build.json)、[tsconfig.e2e.json](../../web/tsconfig.e2e.json)、[eslint.config.js](../../web/eslint.config.js) | 生产源码、E2E/harness 类型检查与 lint 的边界。 |

## 功能 → 组件 → 状态 → 验证

下面的目录均位于 `web/src/`。一个功能通常跨组件、store、API 与相邻测试，不能只改 JSX。

| 要查什么 | 组件与适配层 | 状态/规则入口 | 浏览器入口（`web/e2e/`） |
| --- | --- | --- | --- |
| 登录、注册、恢复、QQ 绑定、退出 | [LoginForm](../../web/src/components/LoginForm.tsx)、[identity](../../web/src/components/identity/)、[QQBindingPanel](../../web/src/components/QQBindingPanel.tsx)、[RegistrationQqGate](../../web/src/components/RegistrationQqGate.tsx)、[entry](../../web/src/components/entry/)；账户操作也在 AppShell | [auth.ts](../../web/src/store/auth.ts)、[sessionLifecycle.ts](../../web/src/store/sessionLifecycle.ts) | [auth.spec.ts](../../web/e2e/auth.spec.ts)、[entry](../../web/e2e/entry/) |
| URL、页面选择、详情对象、返回、未提交输入保护 | [shell](../../web/src/components/shell/)：AppShell、InspectorHost、Surface、foreground、tabOrder | [shell.ts](../../web/src/store/shell.ts) | [ui-7-self-review](../../web/e2e/ui-7-self-review.spec.ts)、[a11y](../../web/e2e/a11y.spec.ts) |
| 对话列表、标题、历史、消息、输入与附件 | [ConversationSidebar](../../web/src/components/ConversationSidebar.tsx)、[conversation](../../web/src/components/conversation/)、[ChatPane](../../web/src/components/ChatPane.tsx)、[HpThread](../../web/src/adapters/assistant-ui/HpThread.tsx)、[runtime](../../web/src/adapters/assistant-ui/runtime.ts) | [workbench.ts](../../web/src/store/workbench.ts)、[workbench/](../../web/src/store/workbench/)、[conversationUi.ts](../../web/src/store/conversationUi.ts) | [conversation](../../web/e2e/conversation.spec.ts)、[markdown](../../web/e2e/markdown.spec.ts)、[ui-2-ai](../../web/e2e/ui-2-ai.spec.ts)、[stop-retry](../../web/e2e/stop-retry.spec.ts) |
| Work 列表、要求、计划、预算、动作、成果、收件箱 | [tasks](../../web/src/components/tasks/)：TaskScreen、TaskSidebar、TaskRow、TaskInspector、TaskEditor、TaskActions、TaskOutputs、TaskInbox | [works.ts](../../web/src/store/works.ts)、[useTaskController](../../web/src/components/tasks/useTaskController.ts)、[useTaskQuery](../../web/src/components/tasks/useTaskQuery.ts)、[taskPresentation](../../web/src/components/tasks/taskPresentation.ts)、[taskActions](../../web/src/components/tasks/taskActions.ts)、[taskRequirement](../../web/src/components/tasks/taskRequirement.ts) | [ui-5-tasks](../../web/e2e/ui-5-tasks.spec.ts)、[task-lobe](../../web/e2e/task-lobe.spec.ts)、[composable-main](../../web/e2e/composable-main.spec.ts) |
| 文件目录、查询、上传、预览、版本、保存与授权 | [workspace](../../web/src/components/workspace/)：WorkspaceScreen/Sidebar、FileInspector/Preview/Versions、ResourceManager/Picker、GrantEditor、UploadToWorkspaceDialog、SaveToWorkspaceDialog | [workspace.ts](../../web/src/store/workspace.ts)、[useWorkspaceQuery](../../web/src/components/workspace/useWorkspaceQuery.ts)、[workspaceOperations](../../web/src/components/workspace/workspaceOperations.ts)、[versionOperations](../../web/src/components/workspace/versionOperations.ts) | [ui-4-workspace](../../web/e2e/ui-4-workspace.spec.ts)、[workspace-direct-upload](../../web/e2e/workspace-direct-upload.spec.ts)、[workspace-p3](../../web/e2e/workspace-p3.spec.ts) |
| HTML 成果、准确版本、修改、下载、保存 | [artifact](../../web/src/components/artifact/)：ArtifactMessageItems、ArtifactInspector、ArtifactCreateForm、ArtifactComposer；[ArtifactPreview](../../web/src/components/ArtifactPreview.tsx) | [artifacts.ts](../../web/src/store/artifacts.ts)、[artifactUi.ts](../../web/src/store/artifactUi.ts)、[artifactDownloads](../../web/src/components/artifact/artifactDownloads.ts) | [artifact](../../web/e2e/artifact.spec.ts)、[ui-6-artifact](../../web/e2e/ui-6-artifact.spec.ts) |
| Run 状态、取消/重试、用量、诊断、Model Input | [run](../../web/src/components/run/)：ExecutionBlock、RunInspector、RunResources、RunBudget、RunTimeline、RunCapabilityResults；[trace](../../web/src/components/trace/) | [runInspector.ts](../../web/src/store/runInspector.ts)、[traceStore](../../web/src/components/trace/traceStore.ts)、[runActions](../../web/src/store/workbench/runActions.ts)、[runMonitor](../../web/src/store/workbench/runMonitor.ts) | [ui-3-execution](../../web/e2e/ui-3-execution.spec.ts)、[run-diagnostics](../../web/e2e/run-diagnostics.spec.ts)、[run-overview](../../web/e2e/run-overview.spec.ts)、[disconnect](../../web/e2e/disconnect.spec.ts) |

## 数据和状态链

```text
组件的显式用户意图
  → Shell 导航/输入保护，或领域 store 的命令
  → api/resources.ts（HpApi）→ api/client.ts（HTTP、认证、取消）
  → 服务端命令/查询 → PostgreSQL 权威事实
  → 查询快照 + sse/runFeed.ts / workFeed.ts 通知与恢复
  → store 投影 → 组件显示
```

| 层 | 读代码时重点看什么 |
| --- | --- |
| [api/types.ts](../../web/src/api/types.ts)、[resources.ts](../../web/src/api/resources.ts)、[client.ts](../../web/src/api/client.ts) | DTO、业务 API 方法、401/CSRF、请求中止及账户世代。UI 不自行拼一套写请求或完成判定。 |
| [utils/commands.ts](../../web/src/utils/commands.ts)、[idempotency.ts](../../web/src/utils/idempotency.ts) | 写命令意图、幂等 key 与错误处理。结果未知时先对账，重试沿用原 payload/key。 |
| [shell.ts](../../web/src/store/shell.ts) | 自实现 hash 路由解析/序列化、旧地址兼容、对象来源、导航 token、返回和 dirty guard；不是独立路由库配置。 |
| [conversationUi.ts](../../web/src/store/conversationUi.ts)、[artifactUi.ts](../../web/src/store/artifactUi.ts) | 账户内草稿、策略、阅读和版本选择等本地 UI 状态，不是服务端领域事实。 |
| [workbench.ts](../../web/src/store/workbench.ts) 与 [workbench/](../../web/src/store/workbench/) | 对话门面和 reset；内部 conversationActions、attachmentActions、sendActions、runActions 分工，context 共享世代/冻结意图，runMonitor 统一订阅和轮询释放。 |
| [works.ts](../../web/src/store/works.ts)、[workspace.ts](../../web/src/store/workspace.ts)、[artifacts.ts](../../web/src/store/artifacts.ts) | 领域快照、分页、请求去重、revision、后台同步；组件卸载不等于服务端执行取消。 |
| [sse](../../web/src/sse/) | sseClient 的传输、runFeed 和 workFeed 的独立生命周期；snapshot/delta、gap、断线与查询恢复。 |
| [sessionLifecycle.ts](../../web/src/store/sessionLifecycle.ts) | 切账户时同步失效请求、各 store、查询控制器、feed、Blob 和路由。新增账户内状态需接入同一清理边界。 |

当前可定位的深链为 `#/ai/{conversationId}`、`#/workspace?dir={nodeId}`、`#/tasks?work={workId}`；详情对象使用 `inspect=run:{id}` / `file:{id}` / `artifact:{id}` / `task:{id}`，并可携带允许的 `tab` / `version`。这是当前入口格式，导航重构需处理旧链接兼容，不能把对象 ID 当访问授权。完整解析以 shell.ts 为准。

## 表现层文件分布

全局主题不只由一个 CSS 文件控制。登录页与工作台目前仍有不同的样式作用域；以下入口用于将登录页的视觉语言逐步接入正式页，不代表已经完成统一。

| 位置 | 当前覆盖范围与连接处 |
| --- | --- |
| [main.tsx](../../web/src/main.tsx)、[styles.css](../../web/src/styles.css) | Provider 与样式加载入口。Radix CSS → 项目 styles.css → Lobe theme/style → task/workspace 局部覆盖；项目内部还有多层显式 import。 |
| [styles/tokens.css](../../web/src/styles/tokens.css)、[styles/base.css](../../web/src/styles/base.css) | 项目基础变量和全局基础规则。 |
| [styles/](../../web/src/styles/) 各功能文件 | shell、conversation、workspace、tasks、artifact、account、entry、run 等基础样式，以及 visual/unification/workbench/inspector 和 run 专项覆盖。 |
| [styles/dossier.css](../../web/src/styles/dossier.css)、[presentation/inspector-motion.css](../../web/src/styles/presentation/inspector-motion.css) | 正式页的档案层：在 main.tsx 最后导入，限定于 `.hp-shell[data-theme="dossier"]`，覆盖主轨、版口、对话页与 Inspector。`inspector-motion.css` 保留 Inspector 的接纳动效。 |
| [conversation/TurnRuler](../../web/src/components/conversation/TurnRuler.tsx) | 对话阅读区右缘的卷宗刻度：按已加载消息导航，滚动现有视口，不加载历史。 |
| [styles/dossier-space.css](../../web/src/styles/dossier-space.css)、[conversation/ComposerControls](../../web/src/components/conversation/ComposerControls.tsx) | 档案层第二层：空间层级、信号色、阅读网格、联动与 Inspector 装配动效；授权槽上的 Lobe `Segmented` 策略切换与 `Popover` 文件面板。 |
| [components/ui/](../../web/src/components/ui/)、[WorkspaceControls](../../web/src/components/workspace/WorkspaceControls.tsx) | LobeBoundary、TaskControls、TaskHighlighter、taskControlContext 与文件控件适配；检查原生表单提交、值类型、弹出层宿主和减动配置。 |
| [styles/task-lobe.css](../../web/src/styles/task-lobe.css)、[workspace-lobe.css](../../web/src/styles/workspace-lobe.css) | Lobe 控件的功能局部覆盖，在 main.tsx 中后置导入。 |
| [LoginForm](../../web/src/components/LoginForm.tsx)、[components/identity/](../../web/src/components/identity/)、[styles/identity.css](../../web/src/styles/identity.css)、[public/identity/](../../web/public/identity/) | 正式页的样式参考入口：IdentityTerminal 组装、IdentityChrome 标识与辅助信息、IdentityPanel 档案面板、identityLayout 响应式布局，以及字体/纹理资源。CSS token 目前限定于 App 的 `data-theme="rhine"` 入口子树，不会自动覆盖工作台。 |
| [IdentityScene](../../web/src/components/identity/IdentityScene.tsx)、[scene/](../../web/src/components/identity/scene/)、[identityAnchors](../../web/src/components/identity/identityAnchors.ts) | 登录与启用特效的会话恢复所用 3D 场景、Shader 与 DOM 锚点；独立动态加载，场景不读取凭据内容，不参与认证完成判定。正式页可按需采用装饰，不要求复用整套场景。 |
| [components/entry/](../../web/src/components/entry/)、[input-action/](../../web/src/components/input-action/)、[mercury/](../../web/src/components/mercury/) | 认证进入、发送反馈、会话切换与阅读表现（Mercury 渲染层已由 `MERCURY_ENABLED` 关闭，阅读区收纳与切换门控仍在使用）；分别连接 App、ChatPane、HpThread。修改/移除前追踪其完成回调与输入门控。 |
| [components/motion/](../../web/src/components/motion/)、[spatial/](../../web/src/components/spatial/)、[vitality/](../../web/src/components/vitality/) | 动效偏好、空间反馈、图标/装饰、活跃信号；追踪订阅、timer、RAF 和可见性清理。 |
| [shell/useInspectorFlow](../../web/src/components/shell/useInspectorFlow.ts)、[useShellWidth](../../web/src/components/shell/useShellWidth.ts)、[RunInspectorResize](../../web/src/components/shell/RunInspectorResize.tsx) | 当前详情呈现、宽度测量与调整；更换布局时保护对象身份、草稿、焦点和请求生命周期。 |
| [prototypes/](../../prototypes/) | 独立实验，不进入产品构建，不作为重构风格要求。 |

## 按改动选验证

| 改动 | 优先定位 |
| --- | --- |
| store、命令、账户生命周期 | 同目录 `*.test.ts` / `*.test.tsx`；发送、迟到响应、账户切换、恢复与原意图重试。 |
| 组件、表单和焦点 | 组件相邻测试；共享 [test/setup](../../web/src/test/setup.ts)、[renderWithLobe](../../web/src/test/renderWithLobe.tsx)、[selectTaskOption](../../web/src/test/selectTaskOption.ts)。 |
| 生产入口、身份恢复、导航与减动 | [playwright.entry.config.ts](../../web/playwright.entry.config.ts) 与 [e2e/entry/](../../web/e2e/entry/)。 |
| 源码 App + HTTP 夹具 | [playwright.fixtures.config.ts](../../web/playwright.fixtures.config.ts) 和对应 fixture 用例；不证明真实后端。 |
| API/持久化闭环 | [playwright.config.ts](../../web/playwright.config.ts)、[playwright.canonical.config.ts](../../web/playwright.canonical.config.ts)、[e2e/config/shared.ts](../../web/e2e/config/shared.ts)；必须使用显式专用服务。 |
| 截图、尺寸与视觉细节 | [playwright.visual.config.ts](../../web/playwright.visual.config.ts)、[e2e/visual/](../../web/e2e/visual/) 与 run 专项配置。区分旧外观断言和业务回归，设计改变时同步前者。 |

从仓库根运行 `make ci-web`。若已有服务使用 `web/dist`，按 [Web 指南](../../web/AGENTS.md)将验证构建输出到独立目录。浏览器依赖、隔离配置、测试副作用和覆盖限制以[测试指南](../development/testing.md#前端与浏览器)为准；用例发现不等于执行通过。

常用定位命令（从仓库根执行）：

```bash
rg --files web/src web/e2e
rg -n 'useWorkbench|useShell|useWorks|useWorkspace|useArtifacts' web/src
rg -n 'HpApi|new HpApi|If-Match|idempotency' web/src
rg -n '目标组件名或业务字段' web/src web/e2e
```

## 正式页样式改造入口

先读[UI 表现层与登录页样式参考](frontend-presentation.md)，再沿上表检查 App 主题作用域、main.tsx Provider、语义 tokens、功能 CSS 和后置覆盖。旧工作台的 Paper Flame、Mercury 与现有详情容器均可替换；替换时继续保护业务状态、输入和资源清理。样式及场景以本仓库已移植的实现为准，来源与许可见[第三方声明](../../web/THIRD_PARTY_NOTICES.md)。
