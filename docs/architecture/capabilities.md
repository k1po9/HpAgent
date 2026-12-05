# Agent 策略与专业能力

[StrategyRegistry](../../src/run_domain/strategy.py) 冻结有限 Run 的 executor。通用 Agent 选择 ReAct 或 Plan-and-Execute，按 Run 策略限制轮次；只有准入时登记的顶层能力走固定父流程。

| 入口 | 责任与结果 |
| --- | --- |
| [普通工具](tools.md) | 一次有界本地或 MCP 操作。Tool Operation 记录回执和模型观察。 |
| [专业能力](../../src/agent_activities/composition.py) | 通过独立 capability Execution 完成有界专业操作。记录不可变调用、专业结果与准确 ResultRef。 |
| [顶层策略](../../src/run_domain/strategy.py) | 调度整个 Run。固定父流程可使用专业能力，自己提交终态或交付事实。 |

## 注册与可用性

[静态组合目录](../../src/agent_activities/composition.py)声明 definition、binding、Workflow、Activity 和队列。按 key 与 contract_version 查找冻结定义，恢复校验实现版本与范围。[组合根](../../src/bootstrap/durable_runtime.py)注入实现并按目录登记到既有队列，缺实现或有重名时拒绝。依赖服务暂不可用时注册仍可保留以兼容历史。是否向本轮模型开放，还检查逐工具开关、角色、surface、可用服务和资源。Main 将发现的能力交给[工具意图路由](tools.md#声明选择与执行授权)筛选。模型及固定父流程的新调用都在准入时核对全局开关。已登记调用保留原恢复契约。YAML 配置角色分组，Workflow 实现由代码静态登记。

[委派](../../src/agent_workflows/delegation.py)和专业调用使用不同 Execution 角色。只读委派按父侧本轮允许且可信只读的工具清单限制子分支。分支不能通过模型调用扩展长期文件权限。共享检索可供根 Agent 直接用，通常无需启动完整 Research。规划、评估及专业生成使用专门模型阶段，参数映射见[模型分工](../reference/model-routing.md)。

## L3 子结果与父侧采用

~~~mermaid
sequenceDiagram
    participant P as 父 Agent
    participant H as CapabilityInvocationWorkflow
    participant D as PG Invocation / Operation
    participant C as 子能力 Workflow
    P->>H: 调用已登记的专业能力
    H->>D: 父 segment 登记 intent 与冻结输入
    H->>C: 稳定 invocation 启动子 Execution
    C->>D: 提交专业 outcome 与 ResultRef
    C-->>H: 子结果或可重放的失败
    H->>D: 取得新父 segment，复验并提交观察
    alt 父仍具备权限和控制权
        H-->>P: 返回准确 ResultRef
        P->>D: 选用、显式保存或登记验收证据
    else 父取消、失权或 revision 过期
        H->>D: 保留原生产事实，拒绝推进父状态
    end
~~~

[Harness Workflow](../../src/agent_workflows/capability.py)等待子执行时释放父 segment。[CapabilityActivities](../../src/agent_activities/capabilities.py)在新的父 segment 核对当前权限与 transcript CAS，在一个事务完成 caller Operation、配对观察和关联。结果已持久化而响应丢失时复用原调用和子 Execution。取消等待子执行收敛，未知外部副作用保留待决；具体 fence 见[执行](execution.md)。

## 专业实现

- **Research** 按 invocation 隔离计划、证据和报告。共享 [Web Retriever](../../src/web_retrieval/composition.py)可独立查询或抓取。研究以准确来源区间和登记的 claims 生成 Markdown，基础检查证明结构和引用事实。已提交合成回执复用，已发而无可靠回执保留 uncertain。固定 [Research 父适配器](../../src/research_activities/parent.py)另行提交必需的发布、保存和完成证据。阶段 lease 与 Agent 默认 lease 独立，持续运行要续租，接管等待旧租约失效。[Research 实现](../../src/research_activities/)
- **HTML** 接受有界文字或准确 source_ref，可用 previous_ref 修改，父执行显式提供 instruction。产生不可变 Artifact Version 和检查证据，完整性、大小及引用标记检查不证明事实忠实或浏览器交互。显式创建/版本 API 走有限 Chat Run，已有 artifact_build Work 也复用 HTML 能力。[HTML Activity](../../src/web_artifacts/local.py) · [Artifact 命令](../../src/application/artifacts/commands.py)
- **文字发布** 通过 OutputPublisher 生成 Markdown 或 DOCX，按稳定操作键提交 ResultRef 与字节用量，无需模型请求。格式检查固定字节、元数据和格式，结果存在与格式通过分别记录。[文字 Activity](../../src/agent_activities/text_result.py) · [格式检查](../../src/file_runtime/format_check.py)

## 父侧采用与验收

[父侧结果工具](../../src/run_domain/acceptance.py)解析准确 ResultRef 并核对当前 root fence、Work 控制权和资源授权。发布、采用、长期保存、Run 成功、Work 完成、渠道接受和用户验收各有自己的写入。采用不改原生产者。保存采用明确目录/文件名或带 revision/hash 的 CAS 更新。output_exists 指向服务器登记的成果，check_passed 绑定同一 subject 与检查器版本，workspace_saved 绑定准确文件、目标和操作。模型声明或成功工具回执不能替代这些事实。

自然语言委托后的普通 Markdown 可独立交付和认证下载。浏览器提交、离页、返回与读取的方法见[测试指南](../development/testing.md#真实浏览器全链路)。扩展注册见[扩展指南](../development/extending.md)。
