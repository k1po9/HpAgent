# HpAgent 文档

首次进入先读[项目入口](../README.md)、[架构总览](architecture/overview.md)和[代码地图](reference/repository-layout.md)。修改前读[仓库规则](../AGENTS.md)，前端补读[Web 局部规则](../web/AGENTS.md)。

## 文档责任地图

| 要查什么 | 事实所在文档 |
| --- | --- |
| 运行进程、外部依赖、状态存储分工 | [架构总览与 L1](architecture/overview.md) |
| 命令到有限 Run、Outbox、Workflow 注册、fence、恢复和模型费用 | [执行](architecture/execution.md) |
| 持续委托、修订、唤醒、协调权和完成 | [Work](architecture/work.md) |
| 工具来源、配置开关、角色规则和 MCP Server 连接 | [工具配置](reference/configuration.md#agent-工具分配) |
| 工具发现、选择、Sandbox 和 Operation | [工具](architecture/tools.md) |
| Agent 策略、专业调用、委派与结果采用 | [能力](architecture/capabilities.md) |
| 文件入口、版本、Grant、输出、保存与回收 | [Workspace](architecture/workspace.md) |
| Hindsight 召回、保留与来源治理 | [记忆](architecture/memory.md) |
| Web 对象状态、查询恢复、QQ 消息及群背景 | [Web 与 QQ 交互](architecture/web-ui.md) |
| HTTP、SSE 与公共请求契约 | [API](reference/api.md) |
| 配置键、覆盖顺序和模型阶段 | [配置](reference/configuration.md) · [模型分工](reference/model-routing.md) |
| 表关系、事务、角色与迁移 | [持久化](reference/persistence.md) |
| 从行为定位修改入口 | [代码地图](reference/repository-layout.md) |
| 启动、扩展与选测 | [开发环境](development/setup.md) · [扩展指南](development/extending.md) · [测试指南](development/testing.md) |
| 部署与日常维护 | [部署](operations/deployment.md) · [运行、日志和排障](operations/runbook.md) · [备份与恢复](operations/backup-restore.md) |
| 人工操作 | [工作台](operations/web-workbench.md) · [账号治理](operations/account-governance.md) |
| 前端组件、状态与布局入口 | [前端地图](reference/frontend-map.md) · [前端呈现](reference/frontend-presentation.md) |

配套入口随实现相邻维护。[脚本](../scripts/README.md)列依赖、副作用和输出，[Benchmark](../scripts/benchmarks/README.md)列实验入口，[认证原型](../prototypes/auth-transition/README.md)和[回放夹具](../test/fixtures/phase5/README.md)各自维护使用方法。运行时 PDF 指令见 [SKILL.md](../tools/skills/pdf-processing/SKILL.md)。权利与许可见 [LICENSE](../LICENSE)及[第三方声明](../web/THIRD_PARTY_NOTICES.md)。

## 变更影响矩阵

**必查**表示阅读该页和它的相关图，核对是否受影响。事实改变时才修改。**按影响复查**表示从实际调用者、接口与配置读者决定。系统拓扑变化看 L1，子系统关系变化看 L2，调用顺序、事务或失败处理变化看 L3。图只改负责页。

| Git diff 触及的系统 | 必查 | 按影响复查 |
| --- | --- | --- |
| Compose profile、组合根、外部服务 | [总览](architecture/overview.md)、[部署](operations/deployment.md) | [执行](architecture/execution.md)、[配置](reference/configuration.md)、[开发环境](development/setup.md)、[代码地图](reference/repository-layout.md) |
| Chat 命令、取消、接收事务 | [执行](architecture/execution.md)、[持久化](reference/persistence.md) | [API](reference/api.md)、[交互](architecture/web-ui.md)、[测试](development/testing.md) |
| Work 准入、控制、调度、完成 | [Work](architecture/work.md)、[持久化](reference/persistence.md) | [执行](architecture/execution.md)、[API](reference/api.md)、[交互](architecture/web-ui.md)、[运行手册](operations/runbook.md)、[测试](development/testing.md) |
| Outbox、Workflow、lease/fence、恢复 | [执行](architecture/execution.md)、[持久化](reference/persistence.md) | [总览](architecture/overview.md)、[Work](architecture/work.md)、[工具](architecture/tools.md)、[能力](architecture/capabilities.md)、[测试](development/testing.md) |
| Worker 工具目录、索引、Router、角色策略 | [工具](architecture/tools.md)、[配置](reference/configuration.md) | [扩展](development/extending.md)、[能力](architecture/capabilities.md)、[模型分工](reference/model-routing.md)、[测试](development/testing.md)、[总览](architecture/overview.md) |
| Operation、审批、工具回执与 Sandbox | [工具](architecture/tools.md)、[执行](architecture/execution.md) | [Workspace](architecture/workspace.md)、[能力](architecture/capabilities.md)、[API](reference/api.md)、[诊断](operations/runbook.md#日志与诊断)、[测试](development/testing.md) |
| 顶层策略、调用目录、委派、结果采用 | [能力](architecture/capabilities.md)、[执行](architecture/execution.md) | [Work](architecture/work.md)、[Workspace](architecture/workspace.md)、[工具](architecture/tools.md)、[扩展](development/extending.md)、[测试](development/testing.md) |
| 文件、授权、版本、GC | [Workspace](architecture/workspace.md)、[持久化](reference/persistence.md)、[API](reference/api.md) | [工具](architecture/tools.md)、[交互](architecture/web-ui.md)、[配置](reference/configuration.md)、[部署](operations/deployment.md)、[测试](development/testing.md) |
| Hindsight 来源治理、召回、QQ 群窗口 | [记忆](architecture/memory.md)、[交互](architecture/web-ui.md)、[配置](reference/configuration.md) | [执行](architecture/execution.md)、[API](reference/api.md)、[部署](operations/deployment.md)、[测试](development/testing.md) |
| Web 状态、HTTP/SSE、QQ 传输、投递 | [交互](architecture/web-ui.md)、[API](reference/api.md) | [总览](architecture/overview.md)、[执行](architecture/execution.md)、[运行手册](operations/runbook.md)、[工作台](operations/web-workbench.md)、[测试](development/testing.md) |
| 模型映射、预算、entitlement、输入可见性 | [执行](architecture/execution.md)、[模型分工](reference/model-routing.md)、[配置](reference/configuration.md) | [账号治理](operations/account-governance.md)、[Work](architecture/work.md)、[API](reference/api.md)、[运行手册](operations/runbook.md) |
| 表、角色、约束与数据写入者 | [持久化](reference/persistence.md)、所属领域架构 | [执行](architecture/execution.md)、[部署](operations/deployment.md)、[备份](operations/backup-restore.md)、[测试](development/testing.md) |
| Make、脚本、CI、运维和备份 | [脚本索引](../scripts/README.md)、[测试](development/testing.md)、对应运维页 | [项目入口](../README.md)、[开发环境](development/setup.md)、[配置](reference/configuration.md)、[仓库规则](../AGENTS.md) |

## 待决设计

[Hindsight 待决设计](design/hindsight-configuration.md)保存还需决定的质量评测、历史误分类、向量迁移与新来源问题。已经实现的行为以各责任页和源码为准。
