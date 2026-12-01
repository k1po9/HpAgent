# 架构总览

HpAgent 以 Web 和 QQ 提供 AI 助手。**Main** 是面向交互的 Agent，**Work** 保存持续委托，**Run** 表示一次有限执行，**Execution** 隔离一次 Run 内的执行上下文，持有自己的 attempt、租约与 fence。两种交互入口复用账号、命令和 Run 生命周期。

## L1 运行进程与事实流

~~~mermaid
flowchart LR
    Browser["Web 工作台"] --> API["Web API"]
    QQ["QQ / SnowLuma"] --> Ingress
    subgraph Worker["主 Worker 进程"]
        Ingress["QQ 接收"]
        Schedule["Work 调度"]
        Dispatch["Outbox 分发与对账"]
        Activities["Run 与 Agent Activities"]
        Delivery["QQ Delivery"]
    end
    API --> PG[("应用 PostgreSQL")]
    Ingress --> PG
    Schedule --> PG
    PG --> Dispatch
    Dispatch --> Temporal["Temporal"]
    Temporal --> Activities
    Activities --> PG
    Activities --> External["模型、Hindsight、MCP、搜索等已配置服务"]
    Activities --> Bytes[("文件字节存储")]
    Temporal --> Document["独立 Document Worker"]
    PG --> Delivery
    Delivery --> QQ
    Activities --> Redis[("Redis")]
    Redis --> API
    Migrate["Migration 进程"] --> PG
~~~

图中 Document Worker 是注册和部署边界。具体文件入口是否能到达它由[组合根与文件路由](workspace.md#文档转换)决定。Web 查询直接读取 PostgreSQL，Redis 用于在线通知、短期 QQ 背景与缓存，连接丢失时依赖数据库恢复。Temporal 保存编排历史和远端执行信息。Hindsight 保存长期语义记忆，应用 PostgreSQL 保存授权和治理事实。文件字节与版本、归属、引用分别存储。

[Compose](../../docker-compose.yaml) 和镜像入口决定进程拓扑。[主 Worker](../../src/orchestration/worker.py) 先构造依赖，再启动编排与消费任务。[组合根](../../src/bootstrap/durable_runtime.py) 把持久化、模型、工具和专业能力注入 Activity。[Web lifespan](../../src/web_api/lifespan.py) 持有 API 连接池、可选 Redis、终态发布器和仅测试使用的 Fake 执行器。目录之间存在跨领域依赖，改动时沿实际调用者与事务追踪。

## 阅读顺序

- 从[执行](execution.md)追踪命令、运行和恢复，再按[代码地图](../reference/repository-layout.md)找入口。
- 持续委托查 [Work](work.md)，文件版本与权限查 [Workspace](workspace.md)。
- 模型的普通操作查[工具](tools.md)，专业子调用查[能力](capabilities.md)，长期上下文查[记忆](memory.md)。
- 用户端查询、QQ 接收和外发查[交互](web-ui.md)，写入约束查[持久化](../reference/persistence.md)，变更时查[文档矩阵](../README.md#变更影响矩阵)。
