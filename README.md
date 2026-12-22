# Z 收集系统

用于记录个人数据的 Python 服务。睡眠/起床数据以本地 PostgreSQL 为准；Notion 是异步、
尽力而为的副本。现有 iOS 快捷指令可通过统一 Notion 采集接口提交标准页面载荷。

项目包含 FastAPI、独立前端容器和后台 worker。睡眠看板默认展示当前月，运动页通过
`/sport` 独立访问；飞书 worker 负责把文本灵感保存为 Markdown，各运行单元互不阻塞。

## 📚 文档导航

- [项目现状与后续开发路线](docs/项目开发指南/README.md)
- [后端技术路线与开发规范](docs/项目开发指南/后端技术路线与开发规范.md)
- [测试规范](docs/项目开发指南/测试规范.md)
- [自动化测试体系实施记录](docs/自动化测试体系/README.md)
- [Notion 统一采集与运动映射](docs/Notion统一采集与运动映射/README.md)
- [睡眠与运动数据看板](docs/睡眠运动数据看板/README.md)
- [睡眠打卡自动纠偏](docs/睡眠打卡自动纠偏/README.md)
- [本地运行与 Docker 部署](docs/容器化部署与本地运行/README.md)

## 🌟 主要功能

### 📊 睡眠记录
- 睡眠/起床时间记录
- 按起床当天归属的睡眠会话、月历热力图和分页明细；历史统计与分页完整保留，热力图限制为最近三年
- 地理位置和WiFi信息追踪
- 数据自动同步到Notion数据库

### 🔔 通知服务
- Notion 同步失败时发送 Bark 提醒

### 🏃 Notion 统一采集
- 接收经系统 API Key 认证的 Notion 标准页面 JSON
- 已映射的运动数据库严格入库；未映射载荷仍持久化并异步投递 Notion
- 独立 worker 持久化重试三次，避免 Web 进程重启丢失同步任务

### 💡 灵感采集
- 通过飞书 WebSocket 长连接接收文本消息
- 多机器人／群聊按 TOML 分流，追加完整时间与来源到自定义 Markdown，并给已保存消息添加回执
- 来源 ID 查询、限时发现日志、默认复用项目 PostgreSQL 持久化去重；删除文档后由新消息重新创建
- 总结与 agent 编排后续独立设计，采集器只做消息保存和 OK 回执
- 与 FastAPI 分进程运行，采集故障不影响睡眠 API

## 🛠 技术栈

| 领域 | 技术 |
|------|------|
| 后端框架 | FastAPI 0.104.1 |
| 前端 | React + TypeScript + Vite + Nginx |
| 数据库 | PostgreSQL + SQLAlchemy 2.0 |
| 认证授权 | HTTP Bearer + 数据库 API Key |
| 数据验证 | Pydantic 2.5.2 |
| 数据库迁移 | Alembic 1.12.1 |
| 测试框架 | pytest + pytest-asyncio |
| 外部集成 | Notion API、Bark通知 |
| 灵感采集 | 飞书开放平台 WebSocket |
| 部署 | Docker + Docker Compose |

## 🚀 快速开始

### 环境要求
- Python 3.11
- uv 0.5.24+
- PostgreSQL 14+
- Node.js 22+ 与 npm（仅本地运行或构建前端时需要）
- Docker（可选；用于一次性功能测试和最终部署）

### 本地直接运行（推荐开发与日常调试）

```bash
# 按 uv.lock 安装依赖；首次执行会自动创建项目根目录的 .venv
uv sync --locked

# 配置环境变量；PostgreSQL 可以是本机服务或已有的远程开发库，不要求 Docker
cp .env.example .env
# 编辑 .env，填入实际的 POSTGRES_HOST、POSTGRES_USER、POSTGRES_PASSWORD、POSTGRES_DB

# 首次使用空的本地开发库时，先补齐历史迁移依赖的基础表，再执行迁移
uv run python -m app.db.migration_baseline
uv run alembic upgrade head

# 终端一：启动 API
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# 终端二：启动前端开发服务器；它会把 /api 代理到本机的 8000 端口
cd frontend
npm ci
npm run dev
```

本地访问地址：

- 睡眠看板：<http://localhost:3000/>
- 运动看板：<http://localhost:3000/sport>
- API 文档：<http://localhost:8000/docs>

如需在本地运行独立 worker，另开终端执行：

```bash
# 只有配置了对应凭证后才需要启动
uv run python -m app.workers.notion_delivery
uv run python -m app.workers.feishu_inspiration
```

### 直接测试与构建（不依赖 Docker）

```bash
# 后端：离线单元测试、编译检查和覆盖率门槛
./scripts/test.sh unit

# 前端：单元测试和生产构建（命令从项目根目录执行）
(cd frontend && npm ci && npm run test && npm run build)

# 底层命令仍可直接使用
uv run pytest -q
uv run python -m compileall -q app alembic
uv run alembic heads
```

### Docker 功能测试与最终部署

Docker 不是本地开发的前提；它用于隔离的一次性 PostgreSQL/真实 HTTP 功能测试，以及最终
以容器部署 API、worker 与前端。部署 Compose 只引用 Docker Hub 镜像，不包含源码构建；镜像由
GitHub Actions 在推送 `main` 或版本标签时构建并发布。

```bash
# 一次性测试库和真实 HTTP 链路；不会读取正式数据库或访问真实飞书、Notion、Bark
./scripts/test.sh functional

# 依次执行本地单元测试与 Docker 功能测试
./scripts/test.sh all

# NAS/服务器：先在 .env 固定同一提交的 sha-<短 SHA> 镜像标签，再拉取并启动
docker compose pull
docker compose up -d --wait

# 需要飞书灵感采集时，显式启用可选 profile
docker compose --profile inspiration pull
docker compose --profile inspiration up -d --wait

# 使用已有外部 PostgreSQL：不会创建 db 容器
docker compose -f docker-compose.external-postgres.yml pull
docker compose -f docker-compose.external-postgres.yml up -d --wait
```

容器部署后的默认访问地址为 `http://<服务器地址>:3000/` 和
`http://<服务器地址>:3000/sport`。两份 Compose 的数据库边界、迁移、验证和停止命令见
[`docs/容器化部署与本地运行/README.md`](docs/容器化部署与本地运行/README.md)。完整测试边界、覆盖范围与已知限制见
[`docs/自动化测试体系/README.md`](docs/自动化测试体系/README.md)。

`.venv/` 由 uv 管理并被 Git 忽略。如需进入虚拟环境，可执行
`source .venv/bin/activate`；通常直接使用 `uv run <命令>` 更简单。

依赖统一维护在 `pyproject.toml`，解析结果锁定在 `uv.lock`：

```bash
uv add <运行依赖>
uv add --dev <开发依赖>
uv remove <依赖>
uv lock
```

### API文档
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc
- OpenAPI JSON: http://localhost:8000/api/v1/openapi.json
- 睡眠看板: http://localhost:3000/
- 运动看板: http://localhost:3000/sport

## 📝 API端点概览

### 睡眠记录
- `POST /api/v1/rest-records/` - 创建作息记录
- `GET /api/v1/rest-records/` - 获取作息记录列表
- `GET /api/v1/rest-records/annual-summary/{year}` - 获取年度睡眠总结
- `GET /api/v1/rest-records/annual-summary/{year}/table` - 获取年度睡眠明细
- `GET /api/v1/rest-records/sessions` - 获取月度、年度或全部睡眠会话看板
- `DELETE /api/v1/rest-records/sessions/{anchor_record_id}` - 删除一个本地睡眠会话

### 运动记录

- `GET /api/v1/sport-records/` - 获取月度、年度或全部运动看板

运动 `duration` 的业务单位为分钟。“其他”且时长为 2 分钟的记录会显示为红色个人标记，时长为 30 分钟的记录会显示为黄色特殊标记。
早期文档曾误写为小时，既有数据必须对照原始载荷后另行修正，系统不会自动换算。

### Notion 统一采集

- `POST /api/v1/notion-ingest/` - 接收 Notion 标准页面载荷，返回本地事件和投递任务 ID
- `PUT /api/v1/notion-ingest/mappings/{database_id}` - 建立或更新某个 database ID 的业务映射
- `GET /api/v1/notion-ingest/mappings` - 查询当前用户映射

运动 database 应先配置业务类型 `exercise`，并填写人类可读的显示名称和说明；服务端会选择
对应的字段规则。它要求 `运动类型`、`时长`、`记录时间`、`日期`、`月份`，可选 `城市`。
映射后的格式错误会返回 `422`，不会提交 Notion。未映射数据保留原始 JSON 并继续投递。详情和快捷指令改造见
[`docs/Notion统一采集与运动映射/README.md`](docs/Notion统一采集与运动映射/README.md)。
首次联调请按[本地手动测试操作手册](docs/Notion统一采集与运动映射/手动测试操作手册.md)执行，
该流程不依赖 Docker。

### Zube 设备公开接口

始终注册、不要求鉴权，供 Zube 设备上报状态、轮询下发指令和拉取请求页内容：

- `POST /api/zube/report` - 接收完整上报或心跳
- `POST /api/zube/commands` - 返回一条待处理指令或 `null`
- `GET|POST|HEAD /api/zube/message/{key}` - 按编号返回文案表文字，JSON `{"message": "..."}`
- `GET|POST|HEAD /api/zube/image/{name}` - 返回图片目录中指定文件名的图片二进制
- `GET|POST|HEAD /api/zube/board` - 返回 240×240 留言板 PNG

状态和指令分别保存在 `ZUBE_STATE_PATH`（默认 `data/zube/devices.json`）和
`ZUBE_COMMAND_PATH`（默认 `data/zube/commands.json`）。指令文件由人工维护，只支持
`add_request_page`，按 `rev` 判断是否下发；文件异常时服务端记录日志，对外仍返回空指令。
文案表由 `ZUBE_MESSAGE_PATH`（默认 `data/zube/messages.json`）指定，为“编号 → 文字”
JSON 对象，每次请求重新读取；图片由 `ZUBE_IMAGE_DIR`（默认 `data/images`）指定，按文件名
读取并支持 GIF／PNG／JPEG／BMP，单文件不超过 1.5 MB；留言板由 `ZUBE_BOARD_PATH`
（默认 `data/zube/board.json`）指定，按 `ZUBE_BOARD_REFRESH_SECONDS`（默认 60 秒）检查
内容变化，变化时才重新绘制，字体可通过 `ZUBE_BOARD_FONT_PATH` 指定。
文案表缺失或无效返回 `503`，编号不存在返回 `404`；图片不存在返回 `404`，不可用返回
`503`；留言板不可用返回 `503`。
接口无鉴权，只能依靠 HTTPS 和地址不公开保护。详见
[`docs/zube远程上报与下发/README.md`](docs/zube远程上报与下发/README.md) 与
[`docs/zube内容下发接口/README.md`](docs/zube内容下发接口/README.md)。

### 可选公开调试接收器

默认不注册。如需临时观察第三方 POST 请求，可在 `.env` 设置
`ENABLE_PUBLIC_REQUEST_DUMP=true` 并重启服务，然后请求：

- `POST /api/v1/public-request-dump/` - 无鉴权地记录并 JSON 回显请求头、查询参数和原始正文

该端点会记录和回显敏感 header、Cookie、签名及正文；仅应在受控网络短时开启。原始正文
以 Base64 无损返回，调试完成后将开关改回 `false` 并重启服务。

历史 GTD、Telegram 下载和视频处理仅为数据兼容保留，未开放 API。

新版飞书纯采集操作方式见[操作手册](docs/飞书采集职责简化/操作手册.md)。
先运行无需 Docker／凭证的闭环演示，再配置真实服务：

```bash
uv run python scripts/feishu_local_demo.py
# 复制并填写 config/feishu.toml；先备份项目 PG 并完成 alembic upgrade head
uv run python -m app.feishu_cli validate
uv run python -m app.feishu_cli collect
# 另一个终端查看来源 ID 和采集状态
uv run python -m app.feishu_cli sources
uv run python -m app.feishu_cli status
```

配置模板位于 config/feishu.example.toml；设置 FEISHU_CONFIG_PATH=config/feishu.toml。
PG 配置、建表和 SQLite 状态导入见[状态库操作手册](docs/飞书状态库复用PostgreSQL/操作手册.md)。
Docker 只启用 inspiration profile，默认复用项目 PG 并等待 migrate 成功。它独立于 FastAPI，
不提供灵感 HTTP 路由。以下为旧单文件兼容模式：

```env
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
INSPIRATION_DOC_PATH=data/inspirations.md

# 公开调试接收器（默认关闭）
ENABLE_PUBLIC_REQUEST_DUMP=false
```

不要直接复用 `daily-claw` Git 历史里的凭证：该仓库曾跟踪过 `.env`。请先在飞书
开放平台重置应用密钥，再把新密钥写入当前项目被 Git 忽略的 `.env`。

```bash
# 本地
uv run python -m app.workers.feishu_inspiration

# Docker；inspiration 是可选 profile，部署端只拉取已发布镜像
docker compose --profile inspiration pull
docker compose --profile inspiration up -d --wait
```

采集结果默认保存在 `data/inspirations.md`。`data/` 是运行时数据目录，不纳入 Git。

## 🔐 认证方式

除根路径和 API 文档外，业务请求需要在 Header 中添加：
```
Authorization: Bearer <token>
```

API Key 来自数据库 `users.api_key`。项目当前没有公开的用户注册或 Key 签发接口，
首次使用前需通过受控的初始化或运维流程准备用户，不能直接使用示例或测试 Key。
看板登录框可输入原始 `api_key`、`Bearer <api_key>`，或完整的
`Authorization: Bearer <api_key>`；页面会先验证凭证，失败时留在登录页显示原因。

创建记录示例：

```bash
curl -X POST http://localhost:8000/api/v1/rest-records/ \
  -H 'Authorization: Bearer <api-key>' \
  -H 'Content-Type: application/json' \
  -d '{"city":"上海","wifi_name":"Home"}'
```

可以显式传入 `0`（睡眠）或 `1`（起床）。省略 `rest_type` 时，服务按北京时间自动
判定：与上一条 `rest_time` 间隔严格大于 12 小时后，21:00（含）至次日 05:00（不含）
判为睡眠，其余时段判为起床；不超过 12 小时时按上一条类型切换。未指定类型且距上一条
不足 2 分钟会返回 `409`，以防止重复点击。完整规则见[睡眠打卡自动纠偏](docs/睡眠打卡自动纠偏/README.md)。

## 📁 项目结构

```
app/
├── api/v1/endpoints/    # HTTP 路由
├── core/                # 配置与安全等横切能力
├── db/                  # 引擎、会话与初始化
├── models/              # SQLAlchemy 模型
├── schemas/             # Pydantic 模型
├── services/            # 业务服务与外部集成（含灵感采集）
├── workers/             # 独立后台进程入口
└── utils/               # 通用工具
frontend/                # React 看板与独立 Nginx 容器
alembic/                 # 数据库迁移
scripts/                 # 人工运维脚本
tests/                   # 自动化测试
docs/                    # 中文设计与变更文档
temp/                    # 废弃功能遗留媒体（不纳入 Git）
data/                    # 灵感等运行时数据（不纳入 Git）
pyproject.toml           # 项目元数据与直接依赖
uv.lock                  # 完整锁定的依赖图
```

## ⚙️ 配置说明

主要环境变量（`.env`）：

```env
# 数据库
POSTGRES_HOST=localhost
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres
POSTGRES_DB=myservice

# Notion集成
NOTION_TOKEN=secret_xxx
NOTION_SLEEP_DATABASE_ID=xxx
NOTION_WAKE_DATABASE_ID=xxx
NOTION_DELIVERY_POLL_INTERVAL_SECONDS=5
NOTION_DELIVERY_RETRY_DELAY_SECONDS=30
NOTION_DELIVERY_LEASE_SECONDS=300

# Bark通知
BARK_BASE_URL=https://api.day.app
BARK_DEFAULT_DEVICE_KEY=xxx

# 飞书灵感采集
FEISHU_APP_ID=cli_xxx
FEISHU_APP_SECRET=xxx
INSPIRATION_DOC_PATH=data/inspirations.md
```

新版设计与运行见[飞书采集职责简化](docs/飞书采集职责简化/README.md)；
旧单文件兼容模式见[原整合记录](docs/飞书灵感采集整合/README.md)。

## 📄 许可证

MIT License
