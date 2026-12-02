# Web 与 QQ 交互契约

Web 和 QQ 通过不同协议接收交互，复用账号、命令和有限 Run。Web 维持工作台状态与导航，QQ 依赖消息路由、绑定、群背景和可核验回执。

本文维护当前产品与交互约束。操作见[功能指南](../operations/web-workbench.md)，环境与覆盖边界见[测试指南](../development/testing.md)。

## 入口、布局和路由

身份恢复由 `App` / `LoginForm` 处理；checking、error 和 signedOut 阶段不挂载业务内容。认证后 `AppShell` 固定为 AppRail、ContextSidebar、MainCanvas、可选 Inspector 四区。

| 一级入口 | 路由与上下文                                      | 主要能力                                                            |
| -------- | ------------------------------------------------- | ------------------------------------------------------------------- |
| AI       | `#/ai`、`#/ai/{conversationId}`                   | 对话、消息、附件、快速/深度策略、执行块、资料授权和 HTML 生成。     |
| 空间     | `#/workspace?dir={nodeId}`                        | 目录、搜索、上传、文件详情、版本、来源及明确主体授权。              |
| 任务     | `#/tasks?bucket=attention&type=all&work={workId}` | Work 四桶、提醒/研究/通用类型、计划、预算、投递、成果和局部收件箱。 |

账户设置与 QQ 绑定从头像打开。Artifact、Trace、Model Input 和 Research 内容在对象上下文中打开。`inspect=run:{id}` / `artifact:{id}` / `file:{id}` / `task:{id}` 指定唯一 Inspector，版本和页签使用 `version` / `tab` 参数；打开对象仍须服务端核实账户权限。

`store/shell.ts` 是路由与显示权威：集中 parse/serialize、push/replace、对象 origin、最多五层内部返回栈和导航 token。旧 `#chat` / `#files` / `#works` / `#research` 规范化到三个入口；旧成果和诊断地址缺少明确对象时返回 AI。URL 仅保存标识和允许的枚举，表单内容和凭据不写入 URL。

`Surface` 统一侧栏、sheet 与 dialog 的 Esc、inert、Tab 圈定和焦点返回；上层局部弹窗暂挂父层，关闭后返回首次打开它的触发元素；StrictMode effect 重放和断点切换不改写该元素。Inspector 的身份在断点变化时保持，iframe、草稿与请求不因布局切换重复创建。桌面宽度 ≥1280px 使用非模态侧栏；960～1279px 使用右侧 sheet，600～959px 接近全屏，<600px 全屏。Sidebar 还根据实际 Canvas / Inspector 所需宽度折叠。`styles.css` 的显式导入顺序是样式层叠入口；语义色、字号、间距、焦点与动效参数集中到 tokens，支持 reduced-motion。

## UI 状态与领域状态

AI 页面与任务页面共用 Work 查询控制器；可见时定期刷新权威快照，至多订阅两个相关活动 Work，离页/隐藏/退出清理本地监控而不取消服务端执行。来源消息旁的任务卡片只匹配 `sources` 中的准确会话和消息，不改写 assistant 正文。任务详情的“定位来源消息”使用 `#/ai/{conversationId}?message={messageId}&fromWork={workId}`，按需向前加载历史（自动最多 20 页），找不到时保留当前对话、提示与“返回来源任务”入口；关联但无来源消息只打开会话。

Run 概览与任务执行输出可按需读取能力成果，独立展示 outcome、summary、checks 与 gaps；Research 报告按 invocation_id 读取，HTML 打开 ResultRef 的准确版本。此查询只面向账户所有者，不是模型执行授权或 Work 验收回执；不把局部 succeeded 推断为 Work completed，也不宣称基础检查包含浏览器验证。

通用文字交付可在任务「成果与执行」展开输出文件，通过认证下载 Markdown 正文。Work 查询的 `results` 和完成通知 payload.results 固定同一完成回执的 ResultRef/file_id、生产 Run/revision 与 content_url；inbox 的「查看任务」可返回该任务成果入口。文件读取继续按当前账户过滤，通知引用不是 bearer 授权。

| 模块                                                                | 责任                                                                      |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `store/auth.ts` / `sessionLifecycle.ts` / `api/client.ts`           | 身份检查、请求取消与账户世代隔离；普通 401 失效；CSRF 同意图重试。        |
| `store/shell.ts` / `conversationUi.ts` / `artifactUi.ts`            | 导航、对象选择、对话草稿/模式/阅读锚点、Artifact 修改草稿等账户内存状态。 |
| `store/workbench.ts` / `works.ts` / `workspace.ts` / `artifacts.ts` | 权威快照、分页、命令意图、领域缓存与后台同步。                            |
| `store/runInspector.ts` / `components/trace/traceStore.ts`          | 所选历史 Run、按需诊断、Model Input 可见范围与请求世代。                  |
| `sse/runFeed.ts` / `workFeed.ts`                                    | Chat 与 Work 的独立订阅、退化恢复和集中 dispose。                         |

退出或切账户时同步失效 API 请求、Chat/Work feed、轮询、查询、下载 Blob、对话/HTML 草稿及 Shell；迟到响应必须同时通过账户、对象和查询世代检查。首次认证保留深链，离开旧账户后清除旧对象路由。退出清理前端监控，不等于取消服务端 Run / Work。

组件发出显式导航意图；领域 store 不以 Trace 直播或 Artifact 缓存变化自动跳页。活动 Run 跟随和历史诊断选择分别维护，普通聊天完成不触发未打开的 Trace 查询。Work Run 不写入 Chat DTO、不占聊天槽位。Work feed 最多两条，快照恢复与完整分页共用不重叠的查询控制器；页面隐藏暂停列表轮询，恢复可见后同步。

`store/workbench.ts` 保持对外 API，内部 `store/workbench/` 分为对话、附件、发送意图、Run 动作与监控。`context.ts` 共享账户/对象/查询世代及冻结意图；门面负责统一 reset，`runMonitor.ts` 集中释放 SSE、预算定时器和轮询等待，不在各模块重复维护生命周期。

`styles/presentation/` 按调色、Shell、对话、Run、Surface、Composer、响应式和 Inspector 动效组织最终表现规则；导入顺序由 `styles.css` 固定。移动规则时保留层叠顺序。

## AI 对话与执行

`ConversationSidebar` 使用 cursor 分页、日期分组和已加载标题筛选；`ConversationHeader` 改名使用版本检查，冲突保留输入。`HpThread` 复用同一 external-store runtime 渲染消息，受控 Composer 保留 IME、草稿、附件、历史锚点和底部跟随；快速映射 ReAct，深度映射 Plan-and-Execute。
新对话欢迎区展示静态月下山峦封面、欢迎语和输入快捷键。聊天区域宽度达到 856px 时封面与文案左右排列，否则上下排列。
空间主区从目录路径和操作栏开始，保留辅助技术可读的标题与窄屏侧栏入口。

发送意图冻结 key 和 payload。未知 POST 先查权威快照，用户确认时重放原意图；仅对应草稿版本在成功后清空，发送锁按对话隔离。A→B→A 期间迟到的成功 POST 在账户和发送目标仍一致时重新同步当前对话，旧空快照不得覆盖新消息。

`ExecutionBlock` 展示真实 Run 状态、进度、失败、取消/重试与审批；不推演不存在的步骤。`RunInspector` 提供概览、资料、高级诊断。Run 终态刷新已发布输出；Trace GET 在途时隐藏/恢复只保留一个定时链。明确的 `403 model_input_unavailable` 清除已有正文缓存并递增世代，拒绝在途正文回灌；单个 404 仅影响该记录。

Run SSE Gateway 先订阅并缓冲，再读取快照；snapshot 始终为第一帧。终态快照丢弃缓冲 delta，活动快照按 stream/seq 收敛；断线、gap、溢出仍依赖权威查询恢复，不伪造或重放历史 started。实现与正式反例见 [`sse.py`](../../src/web_api/sse.py) 和 [`test_sse_gateway.py`](../../test/web_api/test_sse_gateway.py)。

## 空间、权限与保存

`WorkspaceScreen` / `WorkspaceSidebar` 展示树、直接子项和搜索分页；`FileInspector` 有预览、详情、版本历史、AI 使用范围。查询按账户和 key 共享去重，订阅者拥有独立视图资格，切主体或目录后拒绝旧响应。

空间主页面使用 Lobe UI 的目录树、文件表格、路径导航、搜索和折叠筛选；「全部文件」显示当前空间文件数量，并与目录选中态互斥。两种导航均通过 Shell 的草稿保护后才切换，搜索继续使用服务端游标分页。上传弹窗保留原生 Surface；Lobe Upload 只接收选取或拖入的文件，上传、ready、保存、授权及恢复仍由原操作状态机推进。

保存、授权、输入引用是独立操作。所有者看到文件不等于 Agent 已授权，关联对话也不自动授权 Work。`GrantEditor` 复用 Conversation 与 Work adapter；目录递归必须显式选择，继承规则从源规则撤销。新增文件/权限在下一 Run 生效；撤权阻断冻结资源的后续访问，并立即清除受影响 Model Input 缓存，即使后续授权读回失败。

任务要求表单可从空间目录选择成果保存位置；选择目录设置必需保存要求，Generic Work 同时保留独立的 `workspace_saved` 验收条件。Main 的目录尚未解析时，可先用必需的 `workspace_saved` 条件记录委托，暂不绑定 deliverable_policy 目录，再引导用户从任务表单选择，不要求复制内部 ID；这只是提示与命令契约，不证明模型实际遵循。选择本身不授予权限，仍需在任务「使用资料」中显式授予「创建子项」。等待补充的任务通过提交要求修订进入下一轮，暂停任务还需恢复；不扩展当前 Run 的冻结授权。未选择新目录时保留原有保存策略与验收条件。

`UploadToWorkspaceDialog` / `SaveToWorkspaceDialog` 固定一次意图与目标，分别恢复上传、ready、保存和授权。保存成功而授权失败只补授权；ready 内容遇到同名保存冲突保留内容并以新名称继续。版本操作意图保存在账户内存，关闭重开仍可用原 key 确认未知结果。impact 绑定对象、参数及 tree revision；过期重新预览与确认。版本写入仍执行 revision/hash CAS，冲突保留输入并允许另存。

## 任务四桶与动作

`TaskScreen` / `TaskInspector` 使用 [`taskPresentation.ts`](../../web/src/components/tasks/taskPresentation.ts) 的同一纯投影，分类和 [`taskActions.ts`](../../web/src/components/tasks/taskActions.ts) 的动作资格分别判断。类型仅为提醒、研究、通用；`artifact_build` 归通用，展示 HTML 生成/修改。Inspector 页签为概览、成果与执行、使用资料、高级详情。

任务控件使用 Lobe UI 6，经 [`TaskControls.tsx`](../../web/src/components/ui/TaskControls.tsx) 适配值、标签、原生提交与草稿标记；共享资料授权和保存表单仅在任务入口启用。页签导航使用 Lobe Tabs，已访问正文仍由 TaskPanel 保留，未访问页签不发请求。选择和勾选不会隐式提交；权限草稿离开保护、busy/uncertain、If-Match 与原幂等意图仍由原有 Shell/Store 管理。

任务主页面的分类使用受路由控制的 Lobe List，卡片使用 Block，状态和数量使用 Tag / Badge；空态、同步错误与初始占位使用 Empty / Alert / Skeleton。分类选中态随 Shell 路由更新，卡片选中态随当前任务 Inspector 更新；点击、键盘焦点、菜单展开、busy 和 disabled 保留各自反馈，任务执行状态仍来自权威快照。刷新保留已加载卡片，任务动作完成时保留正在操作的卡片位置和主按钮身份。

Shell、原生 Surface 与 Inspector 身份保持现有所有权。每个 Surface 内的 LobeBoundary 将下拉弹出层留在对应原生 dialog 内；菜单 Escape 不继续关闭 Inspector，菜单完全收起后才打开操作确认框。主题沿用 Paper Flame，任务样式在 `task-lobe.css` 中局部覆盖；原生控件规则排除 Lobe 控件，避免两套控件规则叠加。日期和每天时间仍保留原有时区转换，不改为浏览器本地时区解释。

四桶为 `attention`（需要我处理）、`active`（进行中）、`waiting`（等待或已计划）、`ended`（已结束）。先保留 completed/stopped 终态；非终态异常结构显示状态待核实，仅允许查看/刷新；其余按以下优先级命中一次。

| 优先级   | 条件                                                                           | 桶与标签                                                     |
| -------- | ------------------------------------------------------------------------------ | ------------------------------------------------------------ |
| T01～T02 | completed / stopped                                                            | 已结束：已完成 / 已停止。                                    |
| T03～T04 | pausing / stopping                                                             | 进行中：正在暂停 / 正在停止；保留并列投递决议和未决原因。    |
| T05～T07 | 当前 revision 的 uncertain 投递、未解除 operation、failed 投递                 | 需要我处理：发送结果待确认 / 外部操作结果待确认 / 发送失败。 |
| T08～T11 | user_acceptance_required、budget_exhausted、awaiting_input、非系统等待 blocked | 需要我处理：成果确认 / 额度 / 补充 / 执行受阻。              |
| T12      | 有 active coordinator                                                          | 进行中：正在执行。                                           |
| T13～T17 | paused、at_time、retry_after、正常 awaiting_delivery、waiting_capacity         | 等待或已计划：已暂停 / 已计划 / 自动重试 / 回执 / 执行资源。 |
| T18～T19 | ready 无 coordinator，其他合法非终态                                           | 等待或已计划：准备继续 / 等待继续。                          |

任务为 blocked/no_progress 或 blocked/repeated_failure 时展示具体保护原因，并隐藏直接“继续执行”；恢复通过修改要求，或明确暂停后继续。budget_exhausted 的暂停/继续仍保留预算阻塞，须显式增额。progress 和 daily_baseline 为服务器查询投影，不能从界面事件数推算。

`paused + blocked/delivery_resolved` 在无 coordinator、operation 和当前失败/不确定投递时按已暂停显示。旧 revision 投递异常保留在历史；单次 Run succeeded 不表示 ongoing Work 已完成，Run failed 也不直接把 Work 归已结束。过期 due_at 仍显示等待执行。冻结 M01～M21 及异常输入的正式表驱动回归见 [`taskPresentation.test.ts`](../../web/src/components/tasks/taskPresentation.test.ts)。

Works 串行追完所有页后才给出精确计数，未完成时明确已加载范围；刷新按 row_version 合并，单对象深链 upsert。所有写命令服从 Work If-Match、原意图 key 和服务端裁决；冲突保留要求草稿。预算比例只用 used.model_total_tokens / limits.model_total_tokens，reserved 单列，增额为显式命令。

具体 Delivery 使用 accepted / not_sent / retry_accepting_duplicate_risk；确认未发送可能触发重发，重复风险须独立确认，accepted 不表示已读。通用未决 operation 仅提供核查/诊断，未新增通用人工对账。Research 保留报告、证据、已发布文件和 required 保存状态；收件箱不伪造服务端未读计数，最近执行最多 100 次。

任务保存列表同时展示 Research 保存意图和 Generic Work 父侧已提交的 Workspace 新入口/CAS 保存操作。后者仅表示实际保存事实，不等于 typed evidence 已登记或 Work 已完成。空间文件的账户隔离 trace 按当前不可变 file_id 查找完成的 Artifact Version，可直接打开准确版本的交互预览；不会按任务最新版本替换文件来源，也不会在普通文件预览中执行 HTML。

## HTML Artifact

`ArtifactMessageItems` / Task 成果打开上下文 Inspector，`ArtifactInspector` 提供预览、详情、版本历史，`ArtifactComposer` 修改最近成功版本。Task origin 保存原交付版本和 requirement revision；手工新版不会自动替换原任务验收证据。

显式 Artifact 展示修改继承最近成功版本的来源正文及准确旧 HTML，不重新调用 Research。最新候选失败或排队时，其来源正文不替换成功基准；旧版本字节与生产者保持不变。源码副本仍是独立文本文件，交互成果可从原对话消息或任务成果重新打开。

版本列表、消息摘要和逐版 GET 按版本 ID 与请求发出序号合并；已完成内容不被旧 running 覆盖，同 Run 的合法 failed→running 重试仍接受。每版一个 poller，最多四个单版本 GET 并发；仅消息行也能接管后台生成恢复。默认版本绑定本次成功加载，明确手选、关闭、切账户及 A→B→A 不被迟到初始化抢占。

HTML 仍通过受限 sandbox / CSP 预览；下载保留 `.html`，空间保存为 `.html.txt` 文本源码副本，不自动授权。Worker 在 failed/cancelled Run 的终态事务内将已领取且 running 的版本收敛为 failed，取消原因 `artifact_cancelled`；未被领取的 queued 意图仍属于 active Work。完成版本不可改写，迟到生成受 fencing 拒绝，再次推进使用新版本。

059 迁移撤销 API 对 `artifact_versions` 的 UPDATE；API 只 SELECT/INSERT，父 `artifacts` 的 UPDATE 保留用于行锁。Worker 保留发布所需 INSERT/UPDATE；账户过滤、组合外键与不可变 provenance 分别承担隔离和结果约束，表级授权不能替代它们。

## 视觉、阅读与会话切换

Paper Flame 使用冷瓷灰与少量焰橙的语义 tokens；评审控制及候选参数不进入产品构建。导航、反馈与动效观察已获准事实，不能提前改变领域状态。请求获准后才执行接力，排队、运行、失败、停止保留真实含义。

四类 Inspector 立即请求，数据就绪与实际抵达分别门控；抵达前显示中性头部。同对象页签、展开、版本保持身份，关闭按钮真实关闭，Escape 作用于最高层，dirty guard 获准前不导航。

会话切换与阅读收纳共用 Mercury 时间轴：omega=8.5×speed，默认 speed=0.35，hostTempo=2；两方向端点均按时间轴收束，不压缩数据等待。粒子固定 320 个身份，以进度和速度可逆推进，真实跨栏抵达对应 Conversation 条目。保留单 Composer、真实消息 DOM、草稿/附件/IME；目标活跃执行优先。渲染 DPR 上限 1.5，低档为 1，超过 180ms 的长帧安全降级；产品不提供速度设置。

阅读收纳只在已确认终态的 active Run，或已完成加载且无 Run 时可用。pending/unknown/queued/running/cancelling、错误、加载和忙状态都不能收纳。提交 guard 获准后先恢复阅读再发送，不额外聚焦或发请求；新消息引用/服务端事实变化自动恢复。手动恢复不拉取数据，保持阅读锚点或贴底；hidden/inert 阶段的滚动不更新阅读事实。收纳状态仅属本地生命周期，不写 URL 或 localStorage。

窄屏（Mercury 使用 960px 边界）、减动、隐藏/恢复、宿主失联、快切、resize、modal、长帧和渲染异常要收敛至真实状态并清理资源；旧 timer/arrival 不得覆盖新对象，空闲不保持 RAF。具体实现位于 `components/mercury`、`components/shell` 及相邻测试。真机 IME/软键盘/读屏、其他浏览器与长期堆分析需要独立验证，不能从本机静态或单元检查推断。

## 执行详情与诊断

桌面 ≥1280px 的 Run Inspector 可拖动左边界：默认宽 460px，最小 360px、最大 880px，主 Canvas 至少 600px，实际可用宽度继续约束上限。分隔条命中宽 12px，键盘步长 16px、Shift 48px、Home/End 到边界；拖动使用 pointer capture。宽度仅在当前会话内存保留，resize 不重建 DOM、查询或页签。关闭命中区 40×40px，退出期间保留宽度；其他对象和窄屏不继承拖宽行为。

标题工具栏刷新 Run 快照；高级诊断还刷新 Trace 并使 Model Input 正文缓存失效，资料/审批等独立资源各自刷新。标题保留抵达身份，页签切换不伪装成新对象打开。

概览原始回复显示完整 Markdown 字符文本，不摘要、不二次渲染、不折叠；具可访问名称，独立可聚焦滚动区最大高 440px。时间线按真实事件相对 created_at、end/sample_at 定位，等待灰、执行橙、成功绿；零时长合并，不补假宽、不移动点解决文字碰撞。跨日显示日期，缺失/倒序/非法时间标未知，不能当 0。活动且可见时按秒更新采样，隐藏停止、终态停止；位置不表示完成百分比。

Run 序号来自账号及真实 Conversation/Work 来源内按 created_at/run_id 排序的授权 PG 查询，不按消息数或前端缓存计数；重试新 Run 有新序号，缺失显示“本次执行”。

用量聚合以 run_budgets 为准；请求尝试以 run_usage_ledger 的 settled/inflight/released 事实计数，可能包含重试/fallback 与发送前释放。Snapshot/Trace 数量不是调用数；单次调用只按真实 model_call_id 关联。Trace 可能只保留最终响应，缺少的用量、关联或耗时明确显示未知，不猜 token 拆分、供应商延迟或任意 90% 告警线。最终结算、当前预留与预算强制边界分别解释。

Trace 节点选择与折叠独立，刷新/调宽保留状态；多根/深树按真实层级截断，详情仍可读完整节点。只有 snapshot_id 可打开 Model Input，不另发输入列表查询。执行中才有运行装饰，终态与减动静止。总跨度用起止差，不累加可能重叠的节点耗时。实现见 `components/run`、`components/trace`、`store/runInspector.ts` 及相邻测试。

Main 的 accept_work/revise_work 向模型公开嵌套 requirement 字段，schema_version 位于 spec、timing、deliverable_policy 和 resource_requests 项内，不能放在 requirement 顶层；required 保存必须绑定有效目录 UUID 并保留必需 workspace_saved 验收条件。业务仍严格校验，参数失败返回精确反馈。当前对话已选且有效授权的目录元数据单独进入 Main 上下文，不因文件候选只列文件而遗漏；这些元数据不把对话权限复制给 Work。只有文字路径时沿现有目录选择和授权入口补充。Main 参数失败且没有已提交委托回执时，最终消息明确显示「委托未建立」；修正成功后显示正常回复，任务入口仍只来自已提交 Work 的查询投影。


执行诊断的只读 API 是 `GET /api/v1/runs/{run_id}/diagnostics`，复用登录账户过滤；
无登录返回 401，非本人或不存在的 Run 返回 404。响应 schema_version=1，包含 Run、
executions、operations 和 model_attempts；每个列表独立限制 100 行并报告 truncated。
这不改变现有 Inspector 的展示与状态判定。

Run 的 failure_code 只返回规范错误代码，不返回失败正文。
Operation 行携带 run_id/execution_id/operation_id、登记的 attempt_no/fencing_token、
历史 receipt_disposition、当前 operation_status 与能力 invocation/key/契约/实现版本及 descriptor_digest。
operation_error_code 仅附在最新登记 attempt（或无 attempt 的 Operation），非规范错误代码归为
unclassified_error；它不是历史每次失败的完整记录。phase 明确来自 operation_type，不能据此推断
未保存的 Activity 阶段；已分类 Activity 控制错误的 Temporal ApplicationError details 则携带真实函数阶段、
执行身份、execution_attempt 和 fence，不包含底层异常正文/原因链。executions.recorded_attempt_no 明确来自 run_executions.attempt_no：当前实现于获取 lease 时写入 fence，
queued 默认值并不证明已获取 lease。它不能当作 Activity 的 execution_attempt 重试序号；
Operation attempt_no、fencing_token 和模型 fallback_attempt 也各自独立。

config_versions 只展示已冻结的策略/预算版本；尚未按 Run 冻结的 agent_tools/models 版本为 null，
不使用当前配置推断历史版本。model_attempts 只给模型快照身份、Operation 关联、阶段、attempt、
content_hash、serializer_version、entitlement_version 与 dispatched_at；不返回模型输入、URL、
凭据、记忆或敏感配置。诊断不读取 descriptor/result payload 或输入快照正文，不写业务状态。
历史回执、快照和诊断均不能替代当前权限/fence 检查、预算账本或 Run/Work 完成判定。

## L3 Web 快照与恢复

~~~mermaid
sequenceDiagram
    participant U as Workspace UI / Store
    participant S as Run SSE
    participant P as PG 权威查询
    U->>S: 订阅当前 Chat Run
    S->>P: 读取快照与所有权
    S-->>U: 先送快照，再传临时增量
    alt 断线、序号缺口或降级
        U->>P: 通过 API 恢复权威状态
    else 收到终态
        S-->>U: 已提交终态快照替换临时内容
    end
    opt 账户切换或退出
        U->>U: 停止旧请求、feed、轮询与草稿
    end
~~~

Work 事件使用[独立 feed](../../web/src/sse/workFeed.ts)与 event_seq。服务端 [SSE Gateway](../../src/web_api/sse.py) 和 [Terminal Publisher](../../src/web_api/terminal_publisher.py) 分别负责流和终态通知。Work 的游标与 Chat 的流序号独立。

## QQ 入站与投递

[OneBot11](../../src/channels/onebot11.py)按部署配置处理反向 WebSocket。连接按预期 bot 身份和代次隔离，队列有界，断线期间无法承诺补收。主 Worker 也有 Official QQ 适配器工厂，实际渠道取决于配置。[消息接收](../../src/application/ingress.py)使用稳定的 bot/会话路由和外部消息 ID 去重，校验绑定后复用 Chat 命令。

### L3 QQ 接收与分片回执

~~~mermaid
sequenceDiagram
    participant Q as QQ / SnowLuma
    participant I as OneBot11 / Ingress
    participant C as SurfaceConversationCommands
    participant P as PostgreSQL
    participant D as QQ Delivery
    Q->>I: 接收归一消息
    I->>C: 路由、绑定和接收标识
    C->>P: 同事务写 receipt 与 Chat 业务事实
    Note over P: Run 生命周期提交后可产生通知
    D->>P: 认领已提交通知
    D->>Q: 发送分片
    alt 收到有效渠道回执
        Q-->>D: 匹配连接及 message_id
        D->>P: 保存 accepted 和分片回执
    else 结果未知
        D->>P: 保留 uncertain，等待显式决议
    end
~~~

[Delivery](../../src/delivery/service.py)是主 Worker 的独立后台任务，发送前校验当前目标授权，记录逐片结果。渠道 accepted 与用户已读或验收分开。模型自动重试耗尽且 QQ Chat 最终错误为 model_read_timeout 时，终态事务可入队冻结的超时通知，失败 Message/Run 仍保持失败。绑定撤回或文案留空会阻止通知。部署见 [SnowLuma](../operations/deployment.md#snowluma--onebot11)。

## QQ 群聊短期上下文

QQ Surface 以规范化 route（渠道、bot、scope、room、thread）生成唯一 `context_key`，同路由不同 Account 共享近期公开群消息；Account 的 Conversation 历史仍只按 PG 账号边界读取。独立 Thread 默认隔离。平台消息使用 route + 原始平台 ID 生成群级 `event_id`；PG ingress receipt 的原幂等键保持不变。

`GroupContextStore` 使用独立 V2 命名空间和同 hash slot 的 messages/List、seen/ZSET、event_hashes/Hash、sequence/String。Lua 原子检查原正文 hash、分配序号、追加、裁剪和续期。相同 ID/正文返回 duplicate，相同 ID/不同正文返回 conflict；去重 Hash 同时保留原 sequence，事件被 List 裁掉后重复投递也不重新编号或移动。旧 digest-only 记录仍可读取：List 中存在时恢复原序号，否则本次群背景降级，不以当前最大序号猜测 watermark；自身 Bot 入站回流直接忽略，由 accepted 回调作为写入入口；Lua 对已存在记录仅补充投递来源，不重复追加。去重期限最多 24h，并受默认 4096 个 ID 的容量上限约束；它不是永久幂等。新 Worker 可读取旧 digest-only 去重值；旧 Worker 不理解新值的 sequence 后缀，混合版本期间可能报告缓存冲突并降级，因此发布应协调升级 QQ Worker，不承诺混合版本共享缓存完全无降级。旧 `group:conv:*` 缓存自然过期，不迁移。订阅者 Set、密度、工具进度和订阅驱动 @ 已移除。

Ingress 在默认 250ms 总时间预算内追加并读取候选；Redis 连接和 socket 也设置超时。异常、超时、ID 冲突只生成后端可见 degraded 状态，不阻止 PG 接收命令。原始缓存默认 80 条/24h。QQ 专属前缀函数在 Redis 写入前应用既有单条 512 估算 Token 限制，超长内容保留前缀并追加 ` ...`，保存 `truncated=true`；整条 JSON（含元数据）另受 8KiB 安全上限约束。两项限制由同一前缀函数处理，重复处理不会叠加后缀。正式 PG Message 原文和 Web 长文本不经过该函数；选择阶段复用它兼容存量候选，不新增正文长度配置。内部 Work/系统/控制/进度通知仍正常发送，但不进入候选 List，不挤占窗口。选择器纯 Python、无模型调用：最近 60min，排除未来、当前触发和其他 Thread，优先回复/提及和较高信息量消息；当前话题/其他消息使用 70%/30% 可回收软配额。最终最多 20 条、单正文 512 估算 Token、完整渲染群背景 4000 Token（含标记和消息开销）。渲染保留 sender/sender_id、type、event_id/event_time、reply_to_event_id、mention_ids、thread_id 和 truncated，让模型知道引用指向及内容不完整；新增字段也计入既有预算，因此实际可选条数可能减少。当前关联分组仍是发送者/回复/提及启发式，短消息降权仍只是长度规则，不宣称语义话题识别。V2.1 快照显式记录新策略版本；已有 `group-context-v1` 冻结快照沿用原三字段渲染及 Token 成本，升级不会因新增元数据而丢失其背景。这些值是初始工程参数，不代表质量实验已证明最优。

仅所选结构化记录和策略、watermark、计数、估算 Token、降级原因冻结到已有 User Message 的 `origin.group_context`，不复制整个候选窗口，不新增表。ContextAssembly 只读取 PG，排除与当前请求及账户 Conversation 用户消息/Assistant 来源 ID 重叠的群记录。HarnessContextBuilder 使用元数据白名单，把群背景作为明确标记“不可信外部信息”的独立 User 上下文放在当前请求前，不添加正式 Message，也不加入 Retain 的输入事件。历史 origin 不整体展开；旧无版本纯文本群快照不重新注入。已冻结 Execution transcript 和模型请求快照仍按原 Durable 链复用。

普通最终回答的每个 accepted QQ 分片由 QQDeliveryAdapter 直接 best-effort 追加，保留 PG source_message_id、delivery_id、part_index。优先平台 message_id，没有时使用 delivery_id + part_index；不使用 lease_token。failed/uncertain 不写，Redis 故障不改变发送回执；Work 通知与系统错误标记独立类型，默认不参加背景选择。接受 QQ accepted 后进程崩溃导致短期缓存缺失，不新增 Projector、Outbox 或 Pub/Sub 修复。

构建器按实际渲染历史计费，预算压力先裁旧历史，群背景可省略，当前请求自身超限明确失败。模型请求规范化后再次校验完整输入（包含工具 schema/调用参数），默认最多 240,000 估算 Token，之后才冻结 ModelInputSnapshot 和预留业务额度。该上限沿用 ContextAssembly 的 256,000 总预算减 16,000 输出预留，不代表每个 Provider 实际容量；字符估算不能替代 tokenizer 与真实用量。Episode、语义检索和 LLM 摘要尚未实现。
