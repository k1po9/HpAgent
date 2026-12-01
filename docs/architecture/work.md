# Work：持续委托与有限执行

[AcceptWork](../../src/application/work/accept_work.py)写持久 Work、不可变 requirement、初始控制事实与唤醒。接受和创建一次 Run 分开。[AdvanceWork](../../src/application/work/advance_work.py)与[调度分发](../../src/application/work/dispatch_due_work.py)汇入 [AdmitWorkRun](../../src/application/work/admit_work_run.py)。Work Run 没有 Chat Message，不占对话槽。关联 Conversation 记录来路，不继承其全文和资料权限。Work Context 由[冻结需求、checkpoint 和显式输入](../../src/application/work_context.py)组成。

## L2 委托、推进与完成

~~~mermaid
flowchart TD
    Accept["接受 / 修订 Work"] --> Requirement["当前不可变 requirement"]
    Requirement --> Schedule["schedule / occurrence"]
    Schedule --> Wakeup["待处理 wakeup"]
    Accept -->|"满足条件的立即或单次委托"| Wakeup
    Wakeup --> Admit["准入"]
    Explicit["显式推进"] --> Admit
    Admit --> Run["有限 Work Run"]
    Run --> Evidence["当前 revision 的完成证据"]
    Evidence --> Completion["WorkCompletionPolicy"]
    Completion --> Next["下一 continuation 或终态"]
    Next -->|"需要继续"| Wakeup
~~~

## L3 调度与准入事务

~~~mermaid
sequenceDiagram
    participant L as WorkScheduleService
    participant E as ProcessWorkSchedules
    participant D as DispatchDueWork
    participant A as AdmitWorkRun
    participant P as PostgreSQL
    L->>E: 到期评估
    E->>P: 事务一，提交 schedule、occurrence、wakeup
    L->>D: 评估提交后分发
    D->>P: 事务二，选待处理 wakeup
    D->>A: 每个 Work 使用 savepoint
    A->>P: 验 revision、控制代次、资源、预算与容量
    alt 可以执行
        A->>P: 创建 Run、协调权与 Outbox
        D->>P: 消费 wakeup 并提交
    else 等待、过期或失败
        D->>P: 保留或收敛 wakeup，隔离单项错误
    end
~~~

## 调度、执行权与完成

`work_schedules / work_schedule_occurrences / work_wakeups` 是 PostgreSQL 持久调度事实，由主 Worker 的 due loop 检查。Work 不创建 Temporal Schedule；`applied_version` 表示 PostgreSQL evaluator 已安装当前配置。队列与 Memory 指标调度见[Temporal 注册](execution.md#temporal-注册与兼容)。

支持 immediate、带时区 offset 的 once 和 IANA 时区 daily。once 采用 catch-up；daily 历史漏触发合并为最新 occurrence，保留 `missed_from`。DST 重叠取 first fold，缺失本地时间跳过当日。旧 schedule version / requirement callback 记录跳过，不启动新 Run。

接受新 Work 或修改其 timing 时，命令边界要求 once 的 `due_at` 严格晚于服务端当前时间。
过去或恰好当前的时间返回 `work_time_in_past`，HTTP 422，包含 `due_at` 和 `server_now`；
事务回滚，不创建 Work、唤醒或占用幂等键，收到明确拒绝后可修正参数重新提交。响应未知时仍须
复用原幂等键和 payload 查询事实。已提交命令优先幂等回放，不因重试时过期而拒绝；只改内容、
保留原 timing 的修订不重新校验过去时间，已接受任务的恢复、恢复控制和漏触发仍沿 catch-up。
模型按注入的消息时间、执行基准和默认时区解释自然语言；明确过去日期须先询问是否现在执行，
不得擅自加一年或变成立即执行。动态时间校验不放在不可变 Requirement 的反序列化校验中。

Work 协调权由 `active_coordinator_run_id + requirement_revision + control_epoch` 决定；它与 Execution attempt lease、显式 Git 资源锁和跨进程容量票据分别校验。迟到旧 attempt 回执保留原来源，不得写当前 transcript、Workspace 或完成新 revision。暂停/停止有未知外部结果时保持收敛中，不能提前宣告停止。

显式重试沿同Work、同requirement revision下最新失败/取消Run建立父链；尝试先后按单调递增的control epoch判断，避免数据库时钟回拨改变父链。成功后的继续执行与新调度occurrence建立新的执行链。

`WorkCompletionPolicy` 使用本 revision 的持久证据推进状态：成功 operation receipt、研究报告、精确 Artifact Version、必需 Workspace 保存、渠道回执和显式用户验收。Generic Work 的文字回复仅是候选；没有有效完成证据时进入等待输入。ongoing 委托不因一轮成功就完成。成功后的 ready continuation 在终态事务中创建去重 wakeup；等待输入、blocked、暂停、停止和完成不会自动续跑。

## 有界推进与静默通知

迁移 069–070 增加 `work_progress / work_progress_samples / work_progress_facts` 与 `work_daily_results / work_daily_result_refs`。保护按 Account、Work、requirement revision 持久化，Run 更换、定时触发和 Activity 重试均不清零。policy v1 首次计数时冻结阈值，重复失败和无进展默认各三次，任一达到即 `blocked/repeated_failure` 或 `blocked/no_progress`；配置见[配置参考](../reference/configuration.md)。

只有服务器注册的复杂能力调用进入窗口，Atomic Tool 不逐个计数。生产结果与样本同事务提交；同 invocation 只计一次。未提交局部结果的基础设施失败在当前 Run 失败事务中补样本；失败类别可从关联的 CapabilityResult 或 Run failure_code 查询。重复失败身份由能力、契约版本、规范化输入和错误类别组成，不保存模型摘要作为身份。cancelled、uncertain 和明确 requires_input 不进入异常窗口。

有效进展来自 ready 文件/已提交 Artifact 的内容 hash，以及绑定同一内容与 verifier/version 的通过检查；Research 使用结构化 claims 和来源 URI/hash 的规范化快照，忽略生产者、claim/evidence 随机 ID 和展示文本。重复成果换引用 ID、改写摘要或 checkpoint 文字不产生进展；新有效事实重置未触发的无进展窗口。有有效成果/检查事实的正常 daily 无变化结果清零无进展计数；只有成功摘要而没有有效事实仍计入保护。定时唤醒本身不清零。已触发的保护保持到显式干预：修改需求形成新 revision；明确暂停后继续在原 revision 记录恢复并清零计数，已见事实和历史样本保留。补资料本身不扩大当前 Run 的冻结输入，也不自动解除保护。

保护阻止新的复杂调用及新 Run admission；Harness 先提交父观察，再以持久保护原因终止后续决策，无需额外模型调用决定停止。旧 attempt/revision/control epoch 不得更新新窗口。预算失败仍为独立 `blocked/budget_exhausted`：advance、定时、新 revision 和暂停/继续不能清除，实际显式增额后才重新评估准入；相同额度重放不解除阻塞，增额也不清除独立的进展保护。Account/day、Work、Run 费用账本不变，uncertain 的对账门禁优先于自动推进。

daily Run admission 固定 `input_snapshot.daily_baseline_run_id`。仅当前协调资格下成功结束的 Run，并且局部结果均成功、检查通过、有有效成果，才能提交新的固定比较基线；父保存/验收事务失败、insufficient、Run 失败和迟到结果都不推进基线。每次记录精确 ResultRef 保留关系，不授予读取基线正文的权限；Research 历史仍须符合冻结候选与当前 read_content grant，并限定到本轮固定基线。policy v1 把 Research 结构化事实变化、其他能力有效输出内容/通过检查变化视为重要变化，不做 LLM 自述重要性判断。无变化是正常成功，等待下一 occurrence，ongoing 委托不因这一轮成功结束。明确的周期提醒仍按每个 occurrence 履约，不把提醒文案相同当作无变化研究结果。

所有 Work event 和 Outbox 继续同事务保存并供 SSE 恢复；通知不再逐条复制 accepted、advanced、run_succeeded 等内部事件。只通知完成、暂停/停止、需要输入或处理的阻塞、投递异常及重要 daily 变化。相同终态重放不重复入队；需要渠道回执的成果沿原 fulfillment 通知，不再额外发送变化通知，无变化轮次不创建新的 fulfillment。投递重试仅消费原通知，不能重跑生产业务；暂停/停止/修订会取消尚未发送的变化通知，发送前继续检查可信目标与当前有效性。消息入队、渠道 accepted、已读和用户验收仍为独立事实。

Work 查询补充 `progress`（策略/阈值/计数/原因）与 `daily_baseline`（准确 Run、前一 Run、changed），没有记录时为 null。界面显示无进展/重复失败原因，隐藏直接 advance；用户可修改要求或显式暂停后继续。预算不足仍使用增额入口。

## 资源、费用与上下文

Work 有显式 `work_input_refs`，权限以 `subject_kind=work` 管理；聊天采用 Conversation grant。Run admission 冻结候选与输入引用，使用前检查当前权限。Chat 和 Work brief 展示候选第一页最多 20 条元数据及分页指引，文件正文须 select / read；运行中新增资料在下一 Run 生效。

模型发送资格与三层预算的提交顺序见[执行](execution.md#模型请求与费用)。

新 revision、Run 重试、fallback 和 Subagent 都不重置 Work 累计预算。预算调整是显式版本化命令。`CapacityService` 用 PostgreSQL 票据限制 coordinator / model / tool / fetch 并发，轮转账户并为交互保留容量；等待不占物理执行票据。具体默认值见[配置](../reference/configuration.md)。

## 成果与投递

Artifact Version 保存 producing Run / Execution / operation；Work adoption 记录精确版本和 requirement revision，不改写原生产者。生成版本、采用版本、Workspace 保存、用户验收和渠道接受分别记账。HTML 可在上下文 Artifact Inspector 下载；当前手工长期保存按文本源码上传，不扩大上传 MIME allowlist。

通用文字结果沿 `capability_acceptance_evidence → capability_result_refs → stored_files` 保留准确字节，原 GC 引用检查阻止回收。完成回执固定当前 revision 的证据；Work 查询的 `results` 从这份回执解析准确 ResultRef、生产 Run/revision、文件摘要及认证 content_url，完成通知携带相同 `results`。这些产品查询不授予 Agent 跨 Run 读取权限。任务「成果与执行」已有已发布文件下载入口，使用本人认证读取正文；不需要先保存到 Workspace。

Generic Work root 观察成功的 `text/v1` 发布时，若该调用只有一个 Markdown ResultRef，且当前冻结需求只有一个必需的纯 `output_exists` 条件，父侧复用原验收服务确定性登记该条件的证据，与观察及调用回执同事务提交。有 deliverables 时，可信格式 Check 将发布唯一映射到对应目标，复用原证据服务登记存在性与通过的格式证据；同格式多个目标有歧义时不猜测映射，需显式选择准确证据。未限定格式且多个输出条件有歧义时不自动映射；普通文件、其他能力、跨 Run 结果和未观察的发布不走此自动登记。多次发布保留各自不可变证据，最终按 criterion 补入最近可信观察的证据；模型已显式选择的同条件证据不覆盖。

最终结果漏列上述证据时可从可信观察记录补入。最终仅有叙述或伪工具调用文本时，只有持久证据满足全部必需条件、且没有必需保存策略，才提出 `deliverable_ready`，仍由原 completion policy 校验分支、进展保护、副作用、权限、revision 与终态事务。明确的 `progress_saved`、等待输入和等待时间不提升为完成；检查、Workspace 保存、用户验收和投递事实不由发布推断。

`notifications / delivery_targets / deliveries / delivery_decisions` 替代旧 QQ delivery 与提醒 intent 模型。聊天通知引用已完成 Message；Work 通知引用生产事件/operation。Web 接受是进入私有 inbox，QQ 接受是 Adapter 收到发送回执，两者都不是已读。外部 sending lease 失效转 uncertain，不自动重发；显式 resolution 记录已接受、未发送或重复风险决定。QQ 群目标只接受摘要，Main 群聊工具观察值也裁剪账户私有信息。

## 有限 Subagent

仅 Generic Work root 可执行一次不可变委派，最多三个并行分支、每分支最多两次尝试；禁止递归。分支只获得 parent 的当前授权资源子集和只读工具 manifest，有独立 Execution / transcript / attempt，费用记入同一 Run / Work。分支不能修改 Work、授权、长期文件或直接通知；root 验证结果后继续完成判断。串行 Plan-and-Execute steps 不等同 Subagent。

## 结果与验收范围

确定性提醒、固定研究/HTML 与通用 Work 共用[有限执行](execution.md)。通用结果采用准确版本与生产身份。必需保存必须满足对应目标和持久回执。旧验收条件与通用 typed evidence 的转换沿 [Work service](../../src/application/work/service.py) 支持的显式修订路径。能力调用、成果采用和保存见[能力](capabilities.md#父侧采用与验收)，独立的用户验收和投递决议入口见 [API](../reference/api.md#work-命令与查询)。
