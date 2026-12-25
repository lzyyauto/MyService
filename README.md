# Z 收集系统

记录睡眠与位置，查看睡眠和运动看板，接收 Notion 页面并异步投递，向 Zube 设备提供局域网服务。
由 FastAPI、独立 Notion worker、React + Nginx 组成，数据保存在 PostgreSQL 和 Web 数据目录。

## 启动

需要 Docker Compose 2.24.4 或更新版。准备 [.env.example](.env.example) 和对应 Compose 文件。
首次安装执行 `cp .env.example .env`，设置数据库密码。已有实例先读[升级手册](docs/容器化部署与本地运行/README.md)，不要覆盖配置。

**内置 PostgreSQL** 需要两份生产 YAML 放在同一目录。数据库使用命名卷，不对宿主机开放。

```sh
docker compose config --quiet
docker compose pull
docker compose up -d --wait
```

**外部 PostgreSQL** 只需外部版 YAML，另填容器可访问的主机和实际端口。

```sh
docker compose -f docker-compose.external-postgres.yml config --quiet
docker compose -f docker-compose.external-postgres.yml pull
docker compose -f docker-compose.external-postgres.yml up -d --wait
```

生产定义只拉取镜像。新代码需先由 GitHub Actions 发布配套镜像，再填写匹配的 MYSERVICE_IMAGE_TAG。
正常状态为 migrate 退出 0，web 和 frontend 健康，notion-delivery 运行。

| 入口 | 内置版默认 | 外部版默认 |
|---|---|---|
| 睡眠、运动 | localhost:3000 和 /sport | localhost:3000 和 /sport |
| API 与 /docs | localhost:8000 | localhost:20035 |

业务凭据来自数据库 users.api_key，没有公开注册接口。看板支持原始 Key 或 Bearer 前缀。
完整接口见 API 的 /api/v1/openapi.json。Zube 与可选调试接口无鉴权，两个端口都只允许可信网络访问。
前端 `/zube` 是 Zube 专用管理页（内网免登录）：查看设备上报与容量、自定义生成 240×240 图片/文字接口（Feeds）、维护留言板和编号文案、可视化写入下发指令队列。设计说明见 [docs/zube管理界面](docs/zube管理界面/README.md)。
Web 数据目录默认 ./data，图片放 images/，设备 JSON 放 zube/。备份时同时保留数据库和文件。

## 开发

```sh
uv sync --locked
uv run python -m app.db.migration_baseline
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
# 独立终端，启用标准 Notion 投递时运行
uv run python -m app.workers.notion_delivery
# 前端开发服务器默认代理本机 8000
cd frontend && npm ci && npm run dev
```

上述迁移命令仅用于已核实的开发库。测试使用独立配置，无需个人 .env。
后端执行 `./scripts/test.sh all`，前端在 frontend 执行 `npm run test && npm run build`。

[设计与开发](docs/项目开发指南/README.md) · [参数详解](.env.example) · [部署、备份与回退](docs/容器化部署与本地运行/README.md)
