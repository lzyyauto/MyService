# 安装、升级和回退

首次安装见[快速启动](../../README.md)，逐项参数见[配置模板](../../.env.example)。
内置版保留 postgres_data 命名卷，外部版只使用指定 PostgreSQL。切换版本不会自动转移数据库。
两种部署都使用后端镜像的 Python 健康检查。旧配置中覆盖的 curl 探针必须移除。

从新模板逐项迁入生效值，保留旧文件用于回退。直接运行 Python 时，仓库 .env 中的未知键和
已移除的键都会导致校验失败。Compose 仅分发清单中声明的变量，未引用的键不会传入服务。

## 上线前

1. 保存旧镜像摘要、项目名、主文件、override、插件元数据和受保护的环境文件。确认旧镜像可重新获取。
   备份所有数据库和文件挂载，验证备份可恢复。冻结旧版本的自动更新，避免旧命令误用新镜像。
2. 核对实际库名、地址、端口、用户与数据目录。检查 alembic current 和 heads。
   旧 create_all 库可能有表但缺版本标记。若遇 DuplicateTable、双运动表、缺列或约束不符，
   停止升级并在副本中对照历史版本。仅确认结构完全一致并备份后，才可人工 stamp 到对应版本。
   禁止直接 stamp head。PG collation 警告需另行评估索引重建。
3. 首次从旧采集版升级，先停止新来源，用旧镜像核清积压、失败与未回执，备份旧配置、日志、
   Markdown 和状态库。停止并定向移除旧采集容器，清理插件 profiles、COMPOSE_PROFILES、
   override 的旧服务标签及无用挂载，不删除数据。旧配置目录不再挂载后才放入新的 service.env。
4. 先核对已发布的前后端同版标签。生产不要让 latest 自动跨版本。预留建索引的写锁维护窗口，
   停止业务写入与旧消费者，确认在途任务。迁移异常时禁止先启动应用或启动第二个消费者。

## Compose Manager 外部数据库实例

沿用 Compose Manager 原项目和项目名，保留自启及有效的 override 标签。
将外部版作为插件主文件。保持原 Web、前端与外部库端口及 Web 数据目录。
迁移自旧部署时，原 WEB_DATA_DIR 优先，旧 MYSERVICE_DATA_DIR 可能指向采集目录。
不要将 ZUBE_IMAGE_PATH 直接改名。检查实际生效的 /app/data/images 及代表图片。

只需维护一份 service.env，权限 0600，插件 envpath 和 CLI --env-file 指向同一文件。
完整同步使用模板前九项。另将现场路径、两个端口与版本标签放在插件主文件或作为覆盖项放入
service.env。后者可直接复用仓库模板，需多维护四项。不要把凭据写入插件启动盘、仓库或日志。

以下命令在插件项目目录运行，使用新旧版本对应的配置。先核对项目路径和实际文件集合。
设置 PROJECT_NAME 为原项目名，SERVICE_ENV 为对应配置文件的绝对路径。

```sh
myservice_compose() {
  docker compose -p "${PROJECT_NAME:?}" --env-file "${SERVICE_ENV:?}" \
    -f docker-compose.yml -f docker-compose.override.yml "$@"
}
myservice_compose config --quiet
myservice_compose config --services
myservice_compose pull
myservice_compose run --rm --no-deps migrate alembic current
myservice_compose run --rm --no-deps migrate alembic heads
# 确认备份、目标库和维护窗口后执行
myservice_compose up -d --wait
myservice_compose ps -a
```

## 验收与回退

- 先执行 users 基线，再执行 Alembic。新迁移接管 rest_records 并增加两条按用户和时间的索引。
  Web 只检查列。旧结构不符时先恢复或另拟修复迁移，应用不会自动改表。
- 检查 migrate 退出 0、Web 及前端健康、投递进程运行。核对 /health、代理后的 /api/v1/openapi.json、
  /sport、已知只读查询、中文留言板及原图片。观察队列和资源 24 小时。进程存活不能证明外部成功。
- 失败时停新消费者和写入，恢复旧镜像摘要、部署文件、环境与挂载。新增索引和休息表与旧版兼容，
  通常无需回退数据库。若必须撤销本次迁移，先验证副本，回退只删除新增索引并保留休息表。
  禁止生产 down -v，禁止用备份覆盖升级后的新数据。旧采集默认保持停用。
