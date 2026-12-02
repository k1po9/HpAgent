# Web 修改指南

继承[根指南](../AGENTS.md)。先读[前端代码地图](../docs/reference/frontend-map.md)，再按功能查
[Web 业务与数据契约](../docs/architecture/web-ui.md)；跨后端入口见[仓库地图](../docs/reference/repository-layout.md)。

## UI 重构阅读边界

- 当前组件名、CSS、主题 Provider、路由分区与布局只描述现有实现，不是新设计要求。主题色、字体、布局、断点、导航、详情容器和动效均可重新设计。
- 后续正式页以当前登录页 Identity
  Terminal 样式为参考，先读[UI 表现层与登录页样式参考](../docs/reference/frontend-presentation.md)，其中「正式页审美基础」给出对话、文件空间、任务三页的设计方向。旧工作台主题、截图和原型不构成固定约束；登录页的具体布局与参数也可按业务需要调整。
- 以下约束保护业务事实、账户隔离、用户输入、可访问性和资源生命周期。重构可替换现有实现方式；旧外观断言随设计更新，业务回归继续保留。

## 状态和交互

- App 在身份 checking/error/signedOut 时不挂载业务内容。账户切换同步 dispose 请求、feed、轮询、Blob、草稿和 Shell；响应同时核对账户、对象与查询 generation。
- `store/shell.ts`
  当前管理路由、导航 token、详情对象和返回栈。调整导航需兼容已有深链；组件发显式意图，领域 store 不根据缓存更新自动跳页。dirty
  guard 获准后再改变路由。
- store 保存权威查询、分页及命令意图；UI 状态与服务端领域状态分开。不要从动画、Trace 或 SSE 推断完成。
- 写命令固定 payload/key；未知响应先对账，再重放原意图。仅匹配草稿版本成功后清空；Work 写入保持 If-Match，CAS 冲突保留输入。
- SSE 先 snapshot 后 delta，gap/断线恢复依赖权威查询。Chat 与 Work
  feed 独立，隐藏/卸载/退出要清理定时链与订阅。
- Run/Artifact/File/Task 详情保持准确对象与版本身份；布局切换不无故重建 iframe、丢失草稿或重复请求。Esc 仅关闭最上层，统一管理焦点/inert/模态边界；当前实现入口为 Surface。
- 上传、ready、保存、授权是独立阶段，失败只重试未完成阶段。所有者可见不等于 Agent 获授权，关联 Conversation 不给 Work 授权。
- Artifact 版本和生产来源不可改写；手选版本不被迟到初始化抢占；accepted 不等于已读，单次 Run 成功不等于 Work 完成。
- 输入重构保留 IME、附件、草稿、真实消息内容、阅读锚点与底部跟随；避免重复输入实例产生提交与焦点冲突。数据等待不依赖动画完成，动画不改变领域状态。
- 新表现层支持减动、窄屏与键盘操作；隐藏、失联、长帧与异常要收敛并清理资源，空闲不维持 RAF。现有动画可以替换或移除，相关回调不能遗漏业务清理。
- Run 诊断仅展示可证实的调用、用量、耗时与来源；缺失/异常标未知，不从 Trace 数量推算请求数、不猜 token 拆分或供应商延迟。

## 检查

在根目录运行
`make ci-web`：lint、src/E2E/harness/config 类型检查、单元和生产构建。已有服务使用 web/dist 时，进入 web 后用
`npm run build -- --outDir /tmp/hpagent-web-check` 写独立目录。生产构建使用
`tsconfig.build.json`，只检查产品源码；测试源码及仓库共享 fixture 的类型检查由 `npm run typecheck`
保留，不能以生产构建代替完整检查。

浏览器按[测试指南](../docs/development/testing.md)选择合同夹具或独立 API 环境。Playwright `--list`
只证明用例可发现；不能当作执行通过。保持对迟到响应、账户切换、幂等意图、dirty
guard、焦点、减动和资源释放的相关回归。前端静态检查不证明真实模型或 QQ 链路。
