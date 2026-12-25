# Z 收集系统协作指南

全程中文。每项需求在 `docs/<中文需求名>/README.md` 先写设计稿，确认后按稿实施，
在同一文档补验证、差异和回退。遵循 [需求流程](docs/SETP.md)，交付时更新本指南。
保留用户数据、私有配置和无关改动。代码修改、发布镜像、生产切换是不同操作。

## 入口

- [启动与部署](README.md) · [参数字典](.env.example) · [升级与恢复](docs/容器化部署与本地运行/README.md)
- [开发指南](docs/项目开发指南/README.md) · [分层](docs/项目开发指南/后端技术路线与开发规范.md) · [测试](docs/项目开发指南/测试规范.md)
- [领域术语](CONTEXT.md) · API 契约见运行服务的 /api/v1/openapi.json。
- Python 3.11、uv、FastAPI、SQLAlchemy 2、PostgreSQL、Alembic。前端 React、TypeScript、Vite、Nginx。
- Web、frontend、notion-delivery 常驻，migrate 独立执行。生产拉取同版本镜像，部署机不编译。
- 修改依赖时同步 pyproject.toml 和 uv.lock。禁止提交 .env、私钥、data 或构建缓存。
- Vite 只维护 frontend/vite.config.ts。测试和类型检查缓存分别收在 .cache/ 和 frontend/node_modules/.cache/。

## 不可破坏的行为

- 业务 API 使用数据库 Bearer Key，查询和删除按用户隔离。根、文档可匿名访问。
- 睡眠按北京时间起床日归属，单侧错误按事件日展示、不计统计。只配对间隔大于 0 且小于 24 小时的事件。
  删除本地配对不删 Notion。保留月年、年度明细、热力图、分页、城市与金边亮点图标。
- 省略类型时不足 2 分钟返回 409，不写库不同步。超过 12 小时按 21:00 至次日 05:00
  左闭右开重锚定，其余切换。显式优先，详见 [打卡规则](docs/睡眠打卡自动纠偏/README.md)。
- 运动时长单位为分钟。“其他”2 和 30 分钟分别返回布尔值与每日计数，保留 /sport 深链、
  色块外 ×N 和非颜色提示。禁止自动换算历史数据，detail、detail2 不参与展示和业务映射。
- Notion 原始事件、映射投影、投递任务同事务，未映射仍保存与投递。运动选项 ID 查全局映射。
  保留独立队列消费者、有限重试和 Bark。睡眠后台同步单独处理。
- Zube 无鉴权，仅限受控网络，使用文件和中文字体，不读数据库。指令异常仍返回 200 空指令。
  状态按设备存为 `ZUBE_STATE_PATH`（默认 `data/zube`）下 `device_<device_id>.json`；心跳只更新在线与
  `remote` 字段、保留完整 `pages`。下发按 `commands.json` 数组批次（可选 `device_id` 字符串/数组定向，
  缺省广播），1–2 条指令共用 `rev`，统一返回紧凑 `commands` 数组（≤8192 字节）；容量满拦截新增新 tag。
  公开调试接收器默认关闭且返回 404，临时启用时会回显和记录敏感信息。
  前端 `/zube` 是内网免鉴权管理页（跳过 API Key 门禁，其余页面门禁不变）；后端 `/api/zube/admin/*`
  与 `/api/zube/feed/{slug}` 同样无鉴权、不读数据库，定义存于 `ZUBE_FEEDS_PATH`（默认 `data/zube/feeds.json`），
  统一返回 240×240 PNG 或 `{"message":...}`。接口生成与指令下发解耦，写 JSON 用原子替换并加锁，
  保存留言板时主动清除 `zube_board` 缓存。不要把它暴露到公网。
- 前端代理保留完整路径和查询参数，健康检查同时验证静态服务与代理后的 OpenAPI。
- 仅注册活跃模型和接口。退役地址及 /downloads 返回 404。迁移比对须排除退役表。
- Web 启动只检查活跃表结构。禁止改写已发布迁移、自动 stamp、删历史表、重置生产库。
  生产升级前核对目标库和 alembic current，备份并演练恢复。遇重复表或结构不明立即停止。

## 最小验证

- 后端运行 `./scripts/test.sh unit`，整个 app/ 语句覆盖率目标 100%，门槛 95%。分支单独统计。
  改数据库、API 或镜像再跑 `STRICT_MIGRATIONS=1 ./scripts/test.sh all`。单测不得连接网络、真实库或用户数据。
- 功能测试只用 docker-compose.functional.yml 的一次性 PG 和本地替身。结束检查清理。
  不得在生产写测试记录，不调真实 Notion、Bark。
- 前端在 frontend 执行 `npm ci && npm run test && npm run build`，浏览器验收桌面与手机。
- 配置变更用假值校验两份生产 Compose、端口、挂载、凭据范围和健康检查，禁止打印完整生产环境。
