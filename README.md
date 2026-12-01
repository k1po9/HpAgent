# HpAgent

HpAgent 是支持 Web 和 QQ 的 AI 助手平台。Main 负责对话，Work 保存持续委托，Run 记录一次有限执行，Execution 隔离运行上下文。Web 工作台提供 AI、空间和任务入口，支持文件授权、研究、版本化成果和执行诊断。

前端构成见[前端地图](docs/reference/frontend-map.md)。

## 本地启动

需要 Git、Docker Engine 和 Docker Compose v2。完整开发栈运行在 Compose 中。

1. 用环境模板准备私有配置。已有文件会保留。

   ~~~bash
   cp -n .env.example .env
   ~~~

2. 按[本地开发指南](docs/development/setup.md)补齐数据库角色、Temporal、Hindsight 及模型配置。模型选择取决于配置链和账号访问资格。凭据只保存在私有环境中。
3. 启动 Web 开发组合。公开 Origin 使用浏览器的实际访问地址。

   ~~~bash
   WEB_PUBLIC_ORIGIN=http://localhost:5173 WEB_COOKIE_SECURE=false docker compose --profile web up -d --build
   docker compose --profile web ps
   curl --fail http://127.0.0.1:8080/health/ready
   docker compose exec -T hpagent python -m orchestration.worker_health
   ~~~

4. 打开 <http://localhost:5173>，注册并登录。[工作台指南](docs/operations/web-workbench.md)介绍附件、委托与成果的使用。

## 开发与运维入口

- [文档导航与变更影响矩阵](docs/README.md)
- [架构总览](docs/architecture/overview.md)和[代码地图](docs/reference/repository-layout.md)
- [配置参考](docs/reference/configuration.md)和[模型分工](docs/reference/model-routing.md)
- [AGENTS.md](AGENTS.md)、[测试指南](docs/development/testing.md)和[脚本索引](scripts/README.md)
- [生产部署](docs/operations/deployment.md)、[运行手册](docs/operations/runbook.md)和[备份恢复](docs/operations/backup-restore.md)

~~~bash
make help
make docs-check scripts-test
~~~

数据库 fixture、浏览器和故障恢复用例使用专用服务。生产部署选 web-prod，按需启用 QQ。API 就绪、Worker 健康和真实模型或渠道验证分别核对。
