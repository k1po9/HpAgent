# 运行、日志与故障排查

对照[部署指南](deployment.md)选择目标 Compose 文件、profile 与 project。下面的 web 示例用于开发；生产使用已经配置的 web-prod。操作前核对选中服务，以 PostgreSQL 事实为状态依据。

## 启动、停止与重启

```bash
docker compose --profile web up -d --build
docker compose --profile web stop
docker compose --profile web down
docker compose --profile web restart hpagent hpagent-document-worker hpagent-api
```

## 健康与状态

```bash
docker compose --profile web ps
curl --fail http://127.0.0.1:8080/health/live
curl --fail http://127.0.0.1:8080/health/ready
docker compose exec -T hpagent python -m orchestration.worker_health
docker compose exec redis redis-cli ping
docker compose exec app-postgres pg_isready -U hpagent_migrate -d hpagent
docker compose exec temporal tctl --address localhost:7233 cluster health
curl --fail http://127.0.0.1:8001/health
```

## Migration

```bash
docker compose --profile web up hpagent-migrate
```

Migration Container 执行带 Checksum 的 SQL 历史后退出；非零退出会阻止 API 和 Worker 启动。
API 和 Worker 启动时只读核对迁移清单及校验和。Schema 缺失或不匹配会明确失败；正常启动不会迁移、清库或切换旧 Workspace 路径。开发期旧数据不兼容目标 schema 时，应先停止旧 Worker 并明确处置旧 Workflow，再在**可丢弃的开发环境**中手工重建数据库和重新运行迁移。不要对共享数据执行重建命令。

## 日志与诊断

### Compose 日志

统一使用仓库日志入口，无需记忆 Profile 参数：

```bash
./scripts/operations/logs.sh                         # 实时查看全部服务
./scripts/operations/logs.sh --api                   # FastAPI
./scripts/operations/logs.sh --worker                # 主 Worker + Document Worker
./scripts/operations/logs.sh --qq                    # Worker + SnowLuma
./scripts/operations/logs.sh --infra                 # 数据与持久化服务
./scripts/operations/logs.sh --api -n 100 --no-follow
./scripts/operations/logs.sh temporal redis -n 200
```

直接使用 Compose 也有效：`docker compose --profile web logs -f --tail 200 hpagent` 和 `docker compose --profile web logs -f --tail 200 hpagent-api`。

### 结构化应用日志

主 Worker 写入 `.data/logs/hpagent.jsonl` 和 `.data/logs/hpagent-error.log`；API 写入 `.data/logs/web-api.jsonl` 和 `.data/logs/web-api-error.log`。JSONL 包含 `ts`、`level`、`logger`、`msg`；Lifecycle Event 还包含 `event`、`component` 和关联字段。

```bash
jq 'select(.run_id == "RUN_UUID")' .data/logs/*.jsonl
jq 'select(.conversation_id == "CONVERSATION_UUID")' .data/logs/*.jsonl
jq 'select(.workflow_id == "WORKFLOW_ID")' .data/logs/*.jsonl
jq 'select(.operation_id == "OPERATION_ID")' .data/logs/*.jsonl
jq 'select(.level == "ERROR")' .data/logs/*.jsonl
```

只有 Container 输出时：

```bash
./scripts/operations/logs.sh --worker --no-follow | grep -F 'RUN_UUID'
./scripts/operations/logs.sh --qq --no-follow | grep -F 'MESSAGE_OR_DELIVERY_ID'
```

### 追踪一次 Run

1. 从 API Response、SSE Event 或 Delivery Row 获取 `run_id`。
2. 在 JSONL 或 `GET /api/v1/runs/{run_id}`、`/trace` 中查找 `conversation_id`、执行事件和 `workflow_id`。
3. 使用 `operation_id` 追踪 Tool、File、Research 或 Document 副作用。
4. Run 恢复或 Worker 重启时，检查 `lease_token`/Fencing Event。

Workspace entry 可通过 `GET /api/v1/workspace/nodes/{node_id}/trace` 关联来源 Run/Work / requirement revision、版本和保存 operation，以及候选固定、物化与首次读取；`GET /api/v1/workspace/files/{file_id}/retention` 说明引用及物理字节。结构化事件 `workspace_request_rejected`、`workspace_cas_conflict`、`workspace_stop_unconfirmed`、`file_gc_retry` 只记录代码与对象 ID，不记录文件正文或存储凭据。

QQ Ingress/Delivery 还可能包含 Provider Message Identity、`delivery_id` 和 `msg_seq`。先搜索标准化 Provider Message ID，再转到 `run_id`。

### 区分执行失败与投递失败

执行失败会让 Run 进入 `failed`，并出现在 Lifecycle/Agent Event 中。投递失败发生在结果提交之后：Run 可能已 `succeeded`，但统一 `deliveries` 尚未 `accepted` 或处于 `uncertain`。此时检查 Worker Delivery Log 与 PostgreSQL Delivery State；重试投递不能创建新 Run。

`LOG_LEVEL` 控制 Console 日志级别。JSONL 保留 DEBUG 及以上日志，每日轮转并保留 30 份；部分 Compose Container 日志按大小轮转。

### Work、Execution 与模型关联

从 Work event / snapshot 找到 work_id、requirement_revision、active coordinator Run 与 control_epoch，再关联 Run、execution_id、operation_id、attempt / fencing token。子分支有独立 Execution，其用量是原 Run / Work ledger 的投影，不能重复计费。Work event_seq 和 Run SSE cursor 分别恢复，不混用。

ModelClient 的 `model_http_error` 记录 endpoint_id、provider、model、http_status 与允许的 provider_error_code / provider_request_id；`model_dispatch_failed` 记录错误类别和耗时。模型调用 scope 提供 run_id、operation_id、model_call_id、snapshot_id、phase、attempt。Model Decision 的分类错误贯通 Trace 与 API failure。

```bash
jq 'select(.work_id == "WORK_UUID")' .data/logs/*.jsonl
jq 'select(.execution_id == "EXECUTION_UUID")' .data/logs/*.jsonl
jq 'select(.snapshot_id == "SNAPSHOT_UUID")' .data/logs/*.jsonl
jq 'select(.event == "model_http_error" or .event == "model_dispatch_failed")' .data/logs/*.jsonl
```

工具选择与 Sandbox 生命周期可按 `execution_id`、`resource_key=execution_id:lease_token`、`lease_token` 和 `sandbox_id` 关联。`sandbox_created` / `sandbox_creation_failed` 记录创建状态、耗时与身份，`sandbox_destroyed` 覆盖显式销毁、空闲清理和关闭。`tool_invocation_failed`、`nsjail_execution_failed`、`tool_runtime_failed` 与 `tool_execution_failed` 在捕获异常的责任层保留类型及 traceback 位置（文件名、函数、行号），同一异常向上抛出或包装时不重复打印堆栈；不记录异常自由文本、源码行、局部变量或 Bash 命令正文。

`tool_execution_completed.status=success` 表示 Activity 已完成权威提交，工具成败看独立 `tool_success`；不据此推断 Run 或 Work 完成。该事件还记录原结果 JSON 字节数、模型观察 UTF-8 字节数、原文可用位置、摘要/处理状态、实际结果回执与输出文件 UUID；未成功发布的原文没有文件引用。操作去重沿用 `tool_execution_deduplicated` 与原 `result_ref`，不会重新执行工具。

Provider 错误自由文本不作为模型分发诊断字段；只保留受限 ASCII code / request ID，不输出凭据或文件正文。模型快照内容仍受 entitlement 可见性控制，full_safe 请求体不是额外脱敏承诺。排障以分类与关联记录为准，不能把连接、请求格式、响应解析或额度问题都解释为浏览器网络中断。见[故障排查](#故障排查)。


## 故障排查

### API 或 Worker 未 Ready

```bash
docker compose --profile web ps
./scripts/operations/logs.sh hpagent-migrate hpagent-api hpagent app-postgres --tail 200 --no-follow
curl --fail http://127.0.0.1:8080/health/ready
docker compose exec -T hpagent python -m orchestration.worker_health
```

确认迁移成功、角色凭据一致、完整迁移目录和 checksum 正确。API ready 不代表 Worker ready；主 Worker 还校验 schema、Temporal、Lifecycle / Agent Worker 和 Dispatcher。MCP 初始连接期间可能仍为 starting。

若出现 `Failed validating workflow` / `RestrictedWorkflowAccessError`，查看 Workflow 的间接 import 链是否加载 Activity 网络依赖。应保持确定性并调整依赖边界，不能为恢复启动直接关闭全部沙箱限制。当前 8 Workflow 沙箱验证见 `test/test_durable_agent_contract.py`。[部署切换](deployment.md)还说明了旧 schema 的空数据门禁。

### Run 一直 Queued / Work 不推进

先查 hpagent / temporal / app-postgres，确认两个执行队列 Poller 和 Dispatcher。对于 Work，继续看 status、continuation、当前 revision / epoch、active coordinator Run、pending wakeup、schedule desired / applied version、预算和容量。Work 使用 PG due loop，没有 Work Temporal Schedule 可手动触发。

ready 后应有持久 advance wakeup；not_due、waiting_capacity、awaiting_input / delivery 或 blocked 各有不同原因。Run cancel 保留 Work 委托；用户取消后需要明确控制/advance，不靠反复发消息。pausing / stopping 有未知效果时不能手工清 pointer 或标 completed。

### 模型在工具完成后失败

在执行诊断选择 Run，对照 failure code、HTTP 状态、Model Input Snapshot 和日志 scope。工具成功只说明工具 operation 完成；下一轮模型仍可能拒绝 transcript 或响应失败。

| failure code | 当前重试 | 排查 |
| --- | --- | --- |
| `model_request_invalid` | 否 | 本地工具调用/result ID、参数 JSON、角色和配对；在快照/预留前拒绝。 |
| `model_request_rejected` | 否 | HTTP 4xx 的冻结请求格式、模型名称或限制。 |
| `model_response_invalid` | 否 | 返回对象、choices / message 或 Anthropic content、JSON 解析。 |
| `model_access_denied` | 否 | Provider 401/403，凭据/服务权限；与 Account entitlement 拒绝分别查。 |
| `model_rate_limited` | 否 | Provider 402/429，额度/限流；当前契约不自动重试。 |
| `model_connection_failed` | 是 | DNS、容器 TCP/TLS、Proxy 和 endpoint；可能尚无 HTTP 响应。 |
| `model_read_timeout` | 是 | 服务处理时间、read 预算，先排除错误请求。 |
| `model_http_error` | 是 | 当前分类的 HTTP 服务错误，结合受限 provider code / request ID。 |
| `model_unavailable` | 是 | 未识别错误链与分发日志。 |

serializer v2 的 OpenAI 请求需要 type / 嵌套 function / JSON 字符串 arguments；Anthropic 使用独立 system 与 tool_use / tool_result。不覆盖历史快照来修复旧证据。只有新调用才能验证新格式。

Artifact 默认 read 90 秒、connect 最多 5 秒；常规聊天 read 沿用 endpoint timeout。当前端点对宿主机可达而容器失败时，从实际 Worker 网络环境检查。实时检查入口 `python scripts/check/models.py --help`；真实请求会调用外部服务。

### 新建目录 409 / 长期资料不可见

目录新建 parent_id 应指向所选目录，name 使用独立新值；已知约束有 `error.details.reason` 与 request_id。授权范围、所有者浏览、Run 固定候选是三项不同条件。

长期文件只保存不会授权。给 Conversation / Work 授予 list_metadata 和 read_content，再创建下一 Run。上传后授权失败使用补授权，不重复上传；当前执行中新增资源不会自动进冻结集合。模型初始只见最多 20 条元数据，更多应分页 list / select / read。[操作指南](web-workbench.md)有完整路径。

### 提醒或 QQ 没有送达

先区分 Run 终态、Work continuation、Notification、Delivery 和验收证据。reminder Run succeeded 可仅表示通知入队；Web accepted 是 inbox 提交，QQ accepted 是 Adapter 发送回执，均非用户已读。

查统一 notifications / delivery_targets / deliveries，核对当前 verified binding、target version、内容范围、lease、part progress 和 receipt。旧 qq_deliveries / reminder_intents 已移除。sending 超期为 uncertain，不自动重发；Work 页面或 resolve API 在核对渠道后作显式决定。群目标只允许摘要，投递重试不再执行生产 Run。

### Memory / Research / Document

Memory：先区分 Recall 默认关闭、无可读来源和服务故障。检查配置开关、来源 state、Run 的 memory_retention_blocked、当前动作 generation/status/error_code，再检查 Hindsight health、LLM、Embedding / Rerank。202 不代表完成；uncertain 不能通过清理去重记录、换 operation_id 或重放原文解决。memory_context_revoked 表示旧上下文已失效，应开始新的执行，不能修改旧 Snapshot 绕过。部署与恢复见[空目标启用](deployment.md#记忆核心空库启用)，状态与删除边界见[治理 API](../reference/api.md#长期记忆治理)。记忆故障不改变 Chat 成功终态或 PG 业务权威。Research：查 SearXNG、SEARXNG_URL、Proxy、证据进度与 required Workspace save；报告生成不等于保存完成。

Document：确认 hpagent-document-worker / gotenberg / temporal、文件卷与 hpagent-document Poller。Research Worker 被杀后，检查阶段 lease 的到期时间、owner segment 和 fencing token。默认阶段 lease 为 30 秒，运行时每 5 秒续租；重试应等待正常到期后取得新 token。若仍不推进，再查 Temporal 活动重试与超时、队列 Poller 和 PG 可用性。不要清租约、未知费用或回执来伪造恢复成功。详细边界见[可靠性](../architecture/execution.md)。


## 管理员身份预置与恢复

正常 Web 用户绑定 QQ 使用 `POST /api/v1/identity-bindings/qq/challenges` 和 QQ ownership challenge。`scripts/operations/bootstrap-identity.py` 是使用 `MIGRATION_DATABASE_URL` 的管理员预置/恢复工具，仅用于已核实 Web 与 QQ 身份的场景；它直接写入绑定，不验证 QQ 所有权。两端身份均不存在时会建立带 `owner` entitlement 的 Account，但不会创建 Web 登录密码。已分属不同 Account 的绑定会报冲突，不由此工具合并。运行前查看 `python scripts/operations/bootstrap-identity.py --help`。

## 开发环境重置

`./scripts/dev/reset.sh --help` 列出各类本地清理选项。它可以终止本地 Worker、终止匹配的 Temporal Workflow，或删除 `.data` 中的 Workspace/Log。只在确认允许丢失数据时，才对完全可丢弃的 Compose 环境删除 Volume：

```bash
docker compose --profile web down --volumes
```

## 备份与恢复

操作步骤与一致性范围统一维护在[备份与恢复](backup-restore.md)。脚本要求显式仓库外输出；本手册不重复维护备份/恢复命令。
