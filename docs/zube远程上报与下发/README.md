# Zube 远程上报与下发

## 目标

为 Zube 设备提供两个公开接口，协议见 [`04-remote.md`](04-remote.md) 与 [`zube采集接口.md`](zube采集接口.md)：

- `POST /api/zube/report`：接收完整上报或心跳；
- `POST /api/zube/commands`：按设备与 `rev` 返回一批（1–2 条、共用一个 `rev`）待下发指令，统一放在 `commands` 数组中；没有指令时返回 `{"ok": true, "command": null}`。

两个接口始终注册、不要求鉴权，通过本地文件存储与配发，不修改数据库结构。

## 本次协议同步设计（对应 04-remote.md）

1. **每台设备独立状态文件**：上报仍写入 `ZUBE_STATE_PATH`（默认改为目录 `data/zube`）下，
   文件名 `device_<device_id>.json`。每台设备独立加锁、原子替换，单台损坏不影响其他设备；
   旧汇总文件不再读写，由设备下一次上报自然重建。
2. **页面 tag 与远程容量**：
   - `pages[].tag` 校验为 0–255 整数（缺省按 0 用户页处理）；`tag=0` 用户页、`1–255` 远程请求页。
   - `remote` 支持 `pages`、`max_pages`、`total_pages`、`max_total_pages`、`full`、`can_add`、`full_reason`。
   - 完整上报覆盖 `last_full_report`；心跳保留 `pages` 等完整快照，只更新在线信息与 `remote`
     （心跳 `rev` / `last_command` 优先取 `remote` 内字段，缺失再回退顶层兼容字段）。
3. **指令文件按设备与批量配发**：
   - 条目不写 `device_id` 表示对所有设备下发；写单个字符串表示定向一台；写字符串数组表示定向队列中的多台设备。
   - 每个条目用同一个 `rev` 携带 1–2 条指令；也兼容在文件中写单条 `command` 字段，下发时统一转成 `commands` 数组。
   - 对某台设备只挑选匹配且 `rev > 设备已处理 rev` 的批次；多条候选按 `rev` 从小到大依次尝试。
   - 响应始终使用紧凑 JSON；非空为 `{"ok":true,"rev":R,"commands":[...]}`，空或异常为 `{"ok":true,"command":null}`。
   - 响应体超过 8192 字节时记日志并返回空指令，避免设备因超缓冲退避。
4. **指令类型与容量拦截**：
   - `add_request_page` 必填 `tag`（1–255），同 tag 为原地更新；新增 `delete_request_page`（`tag` 1–255）。
   - 下发新增前检查设备最近上报容量：若 `can_add=false`（或远程页/总页已达上限）、本批不含
     `delete_request_page` 腾名额，且 `add_request_page` 中有本设备尚不存在的远程 `tag`（非原地更新），
     则服务端跳过该批次不下发并记录警告，继续尝试后续更高 `rev` 的候选批次，避免白白消耗设备 `rev`。
   - 更新已存在的远程 `tag` 不受满员限制；同批包含 `delete_request_page` 时不做满员拦截（由文件保证先删后加）。
   - 容量状态来自最近一次上报快照；若设备心跳落后但完整上报仍是最新，按最近已知状态判断。

## 文件存储

默认路径可通过环境变量覆盖：

| 配置 | 默认值 | 说明 |
|---|---|---|
| `ZUBE_STATE_PATH` | `data/zube` | 设备状态目录，每台设备写入 `device_<device_id>.json` |
| `ZUBE_COMMAND_PATH` | `data/zube/commands.json` | 人工维护的下发指令文件 |
| `ZUBE_MESSAGE_PATH` | `data/zube/messages.json` | 请求页文字接口读取的编号文案表 |
| `ZUBE_IMAGE_DIR` | `data/images` | 请求页图片接口读取的图片目录 |
| `ZUBE_BOARD_PATH` | `data/zube/board.json` | 留言板接口读取的留言 JSON |
| `ZUBE_BOARD_REFRESH_SECONDS` | `60` | 留言板检查 JSON 是否变化的最小间隔 |
| `ZUBE_BOARD_FONT_PATH` | 空 | 留言板字体路径，留空自动查找中文字体 |

### 请求页内容接口

供设备请求页轮询，均始终注册、不要求鉴权：

- `GET|POST|HEAD /api/zube/message/{key}`：每次读取 `ZUBE_MESSAGE_PATH` 指向的
  JSON 对象（编号 → 文字），按字符串键精确匹配，返回
  `{"message": "..."}`；换行规范为 `\n`，文字按 767 字节 UTF-8 截断。
  编号不存在返回 `404`，文件缺失／无效／值非字符串返回 `503`。
- `GET|POST|HEAD /api/zube/image/{name}`：从 `ZUBE_IMAGE_DIR` 读取带扩展名的文件名对应
  图片并直接返回二进制，按文件头识别 GIF／PNG／JPEG／BMP 并设置 `Content-Type`。
  名称无效或文件不存在返回 `404`；为空、超过 1.5 MB 或格式不支持返回 `503`。
- `GET|POST|HEAD /api/zube/board`：读取 `ZUBE_BOARD_PATH` 指向的留言板 JSON，返回
  240×240 PNG。JSON 结构为 `{"title": "留言板", "messages": ["...", "..."]}`，
  `title` 可选；按 `ZUBE_BOARD_REFRESH_SECONDS` 间隔检查文件，内容未变化时复用缓存，
  变化时才重新绘制。JSON 异常或缺失时保留上次成功图片，从未成功过则返回 `503`。

三个接口均带 `Cache-Control: no-store` 和显式 `Content-Length`，不启用压缩。
失败时设备保留旧内容并在 60 秒后重试。设计与测试说明见
[`docs/zube内容下发接口/README.md`](../zube内容下发接口/README.md)。

### 设备状态文件

每台设备一个文件 `<ZUBE_STATE_PATH>/device_<device_id>.json`，保存最后一次完整上报、最近心跳、
最后在线时间、来源 IP、`remote`（`rev`、`last_command` 与容量字段）以及顶层冗余 `rev` / `last_command`。
完整上报覆盖 `last_full_report`；心跳保留 `last_full_report` 并更新 `remote` 与在线字段。
单文件损坏时备份为 `device_<device_id>.json.corrupt-<时间戳>` 后重置，写入使用临时文件和原子替换。

### 指令文件

根节点为条目数组：

```json
[
  {
    "rev": 13,
    "commands": [
      {"type": "delete_request_page", "tag": 2},
      {"type": "add_request_page", "tag": 1, "name": "消息", "request": {"kind": 0, "url": "https://example.com/api/message", "method": 0, "refreshMin": 5}}
    ]
  },
  {
    "rev": 14,
    "device_id": ["zube-aaaaaaaaaaaa", "zube-bbbbbbbbbbbb"],
    "command": {"type": "add_request_page", "tag": 1, "request": {"kind": 0, "url": "https://example.com/api/board", "method": 0, "refreshMin": 10}}
  }
]
```

- `device_id` 可省略（所有设备）、单个字符串或字符串数组（定向多台）；条目内 `command` 与 `commands` 二选一；
- `commands` 长度必须为 1–2；`rev` 必须为正整数；指令只支持 `add_request_page`（带 `tag`）和 `delete_request_page`，字段约束按 `04-remote.md` 校验；
- 每次轮询按设备筛选并升序尝试 `rev > 设备 rev` 的批次，跳过被容量拦截的批次，返回紧凑 JSON `{"ok":true,"rev":...,"commands":[...]}`；
- 指令文件不存在、JSON 非法、结构错误或单批指令非法时，记录日志并跳过/返回 `200 {"ok": true, "command": null}`；
- `rev` 由人工维护，服务端不自动递增，也不缓存文件内容，修改文件后下一次轮询生效。

## 校验与行为约定

- 上报接口：`device_id` 必须匹配 `^zube-[0-9a-f]{12}$`，`fingerprint` 必须为 8 位十六进制；
  `pages` 可选，存在时校验页面类型（`status`/`weather`/`image`/`request`/`clock`，`clock` 为合并时钟页扩展）
  与 `tag`（0–255）；未知字段保留；
- `rev` / `last_command` 优先取 `remote` 内字段（心跳同样适用），缺失回退顶层兼容字段；
- 请求体大小上限：上报 256 KiB、下发 16 KiB，超过返回 `413`；下发响应上限 8192 字节；
- 校验失败返回 `422`，响应不回显请求输入值；不记录 URL、headers、body 等可能含敏感内容的字段。

## 部署注意

两个接口无鉴权，知道地址即可伪造上报或轮询指令，只能依赖 HTTPS 和地址不公开保护。
`docker-compose.yml` 与 `docker-compose.external-postgres.yml` 的 `web` 服务需挂载
`${MYSERVICE_DATA_DIR:-./data}:/app/data`，否则状态文件不会持久化。

## 测试

- 单元测试：`tests/unit/test_zube.py`；
- 路由白名单：`tests/unit/test_active_scope.py`；
- 功能测试：`tests/functional/test_http_api.py` 验证公开路径与真实 HTTP 闭环。

## 实施、验证与回退记录

- 状态：已按上述设计实施；`ZUBE_STATE_PATH` 默认值由文件 `data/zube/devices.json` 改为目录 `data/zube`，
  同步更新了 `docker-compose.external-postgres.yml` 与 `.env.example`（`docker-compose.yml` 的 `web` 继承外部版配置）。
- 验证：本地 `./scripts/test.sh unit` 通过（277 项通过，`app/` 语句覆盖率 100%）；因本机 Docker daemon 未运行，
  `STRICT_MIGRATIONS=1 ./scripts/test.sh all` 的功能测试阶段尚未执行，需在有 Docker 的环境补跑。
- 差异与限制：
  - 旧的汇总文件 `data/zube/devices.json` 不再被读取或迁移，历史状态由设备下一次上报重新生成；
  - 下发队列由人工维护 `rev`，文件改动即时生效，无服务端自动递增；
  - 容量判断基于最近一次上报快照，若设备轮询时本地刚新增页面但尚未上报，仍可能由设备侧拒绝（设备拒绝后需提高 `rev` 重发）。
- 回退：代码回退后接口恢复旧行为；`data/zube/device_*.json` 为新目录下的独立文件，不与旧 `data/zube/devices.json` 冲突。
