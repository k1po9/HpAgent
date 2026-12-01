# Workspace：长期文件与 Run 资源

## L2 文件入口、授权和保存

~~~mermaid
flowchart LR
    Upload["显式上传"] --> Bytes["不可变文件字节"]
    Node["账号 Workspace 入口"] --> Version["当前或旧版本"]
    Version --> Bytes
    Grant["Conversation / Work Grant"] --> Candidate["Run 冻结候选"]
    Candidate --> Current["读取 / 分发 / 保存复验"]
    Grant --> Current
    Version --> Candidate
    Current --> Scratch["Execution 副本或受控写入"]
    Scratch --> Publish["发布不可变输出"]
    Publish --> Bytes
    Publish --> Save["显式保存或 CAS 更新"]
    Save --> Version
    References["引用与保留检查"] --> GC["异步 GC"]
    GC --> Bytes
~~~

Workspace 是 Account 级长期虚拟文件系统。它管理稳定目录和文件入口，不保存第三份正文。PostgreSQL 保存所有权、来源、目录、授权、候选快照、修订、操作和保留状态；TenantFileStore 保存不可变字节；RunFileWorkspace 在执行期间按需物化 inputs/scratch/outputs。普通文件流程不依赖 Git 工作区。

## 身份与来源

- `account_id` 决定所有权；来源 Conversation 可为空。账户 Workspace 直接上传使用真实 `source_workspace_id`，不创建 Conversation/Message；生成文件关联真实 source Run，Work / requirement revision 可由 Run 追溯。
- `workspace_nodes.node_id` 是目录/入口身份，名称和路径只是展示。不可变 entry 指向 `file_id`；可更新 entry 指向 destination，其 revision 记录分别指向不可变对象。
- 多个 entry 可以引用同一 `file_id` 而不复制字节。保存和移动不改变文件来源、hash 或已有修订。`stored_files.purpose` 说明上传/生成来源，`run_files.direction` 说明本次 input/output 用途；已发布输出可作为后续输入。

## 授权与执行

所有者能浏览自己的 Workspace。Conversation 与 Work 用 `resource_grants` 对 entry 或递归目录授权 `list_metadata`、`read_content`、`create_child`、`update_content`、`delete_entry`。新 Conversation 没有默认长期文件 Agent 权限。摘要、claims、daily diff 和正文均须 `read_content`。

Run 创建时冻结有界候选 ID 与策略版本；超过 500 项或 512 KiB 元数据时明确拒绝。Run 搜索只过滤固定候选，不能把新移入或新授权文件加入当前 Run。首次选择原子固定对象与 revision；候选元数据和正文分别重新检查当前权限，后续读取沿用固定版本。候选、固定、物化、读取、发布和长期保存分别记录。已选输入失去全部有效授权时，撤销事务先阻断新访问并持久化取消意图，再由 Outbox/Temporal 停止执行；`stopping` 不等于已确认停止。输出 `create_child`/`update_content` 撤销会阻断未授权提交；当前主动取消扫描基于已选输入访问，不能保证只涉及输出权限的 Run 会立即取消。

Chat 初始上下文与 Work brief 提供授权候选总数、第一页最多 20 条元数据及分页指引，不直接装入全部正文。Work 显式输入以 `work_input_refs` 引用，Conversation 关联不自动导入附件。直接上传可另行授予当前对话发现/读取权限；保存与授权分两步，失败时补授权，不重复上传。仅保存和旧文件需要显式授权。

撤权同时持久化主体已有 Run 的记忆保留禁用标记，覆盖已完成但尚未登记来源的延迟 Retain，
并隔离已有来源。已接受的来源删除仍保留原 tombstone 和清理动作；撤权不能取消其删除责任。
重新授权不恢复旧 Run 的记忆写入，详见[记忆边界](memory.md)。

Activity 重建临时文件作用域时恢复本 Run 已选的固定文件；恢复仍校验当前授权、Execution fence 与分支资源范围，文件读取继续检查当前权限。临时目录清理不删除数据库中的选择和输入绑定。

## 输出、版本与保留

OutputPublisher 的发布是 Run 输出的不可变持久事实；WorkspaceCatalog 的保存/版本内核随后创建长期 Workspace entry 或向 destination 提交新 revision，Research/HTML 子能力只发布不可变候选与检查证据；父适配器和通用 ResultAdoptionService 调用该内核。两者使用独立 operation 身份，发布成功不等于长期保存成功。版本更新检查预期 revision/hash 与当前 `update_content`；CAS 冲突保留已发布输出供另存，不覆盖当前版本。Work 在创建 Run 时冻结 requirement revision、保存目标和 operation ID；required 保存成功后才能完成 Run。Research Work 的 Run、取消及终态不依赖 Conversation/Assistant Message；聊天专属 SSE 仅用于聊天 Run。

移除 entry 仅移除长期入口，不能立即释放物理空间。消息、Run 绑定、Work 输入、Artifact 版本、capability_result_refs（包括尚未被父观察的结果）、历史修订、活动固定、当前 destination 与 pending 发布等仍可能保留文件。统一 GC 在文件行锁下检查引用、声明删除，再幂等清理 TenantFileStore 字节。能力结果引用插入与 GC 竞争同一 stored_files 行锁；检查证据也建立真实文件引用，不仅保存 JSON 字符串。能力引用、采用及 typed 验收事实暂不提供删除接口。准确旧结果可作为后续 Chat/Work 的显式输入，采用不重写原 Run，也不创建另一份文件字节；父侧保存仍验证当前 grant，更新仍使用冻结的 revision/hash CAS。首期历史默认保守保留，不提供绕过 GC 的物理删除 API。

所有者可用 `/api/v1/workspace/search` 按名称、MIME 类型、来源、Work、Run、日期与摘要过滤；Run Agent 用 `/api/v1/runs/{run_id}/workspace/search`，还受固定候选、当前元数据权限与摘要内容权限约束。`/api/v1/workspace/space` 按唯一 file_id 计物理字节；单文件 retention 与 entry trace 解释引用、来源、版本和操作。Research Markdown 摘要索引与准确 invocation 的 file_id/hash 绑定，多次研究不会按 source_run_id 误选同 Run 的另一份报告。

目录创建以稳定 parent ID 和独立 name 提交，默认在所选目录下新建。同级重名等已知约束返回 `workspace_conflict` 与 `details.reason`；未知数据库异常不冒充 409。

## 初始化与验收边界

首次使用幂等创建根及“资料/任务/成果”三个普通目录；被删除的默认目录不会自动重建。空库按 `persistence/migrations/` 顺序初始化。API 与 Worker 启动只读校验迁移清单及校验和；不匹配会明确失败，不自动清库或启用旧路径。

整体委托语义见 [Work](work.md)，操作见[功能指南](../operations/web-workbench.md)，验证方式见[测试指南](../development/testing.md)。

## 文档转换

[组合根](../../src/bootstrap/durable_runtime.py)仍装配 NormalizeDocument Workflow 和 [独立 Document Worker 的注册契约](../../src/orchestration/document_worker.py)，同时把 Sandbox 的 detached normalization 路由设置为 None。当前产品执行不会通过该路由启动可脱离父取消的规范化流程。其它已注册文件工具按实际 [file_runtime 路由](../../src/file_runtime/routing.py)、转换开关和资源权限运行。注册存在、部署服务在线和某次调用能够到达该服务分别判断。
