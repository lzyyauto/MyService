# Zube 远程上报与下发

## 目标

为 Zube 设备新增两个公开接口，协议见 [`zube采集接口.md`](zube采集接口.md)：

- `POST /api/zube/report`：接收完整上报或心跳；
- `POST /api/zube/commands`：返回一条待下发指令或 `null`。

两个接口始终注册、不要求鉴权，当前阶段不按设备区分下发内容，不修改数据库结构。

## 文件存储

默认路径可通过环境变量覆盖：

| 配置 | 默认值 | 说明 |
|---|---|---|
| `ZUBE_STATE_PATH` | `data/zube/devices.json` | 接口自动读写的设备状态文件 |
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

按 `device_id` 保存最后一次完整上报、最近心跳、最后在线时间、来源 IP、RSSI、版本号等。
完整上报覆盖 `last_full_report`；心跳只更新在线字段并保留已有完整上报。文件损坏时备份为
`devices.json.corrupt-<时间戳>` 后重置，写入使用临时文件和原子替换。

### 指令文件

支持单条指令：

```json
{"rev": 13, "command": {"type": "add_request_page", "...": "..."}}
```

也支持队列：

```json
{"commands": [{"rev": 13, "command": {}}, {"rev": 14, "command": {}}]}
```

- 只支持 `add_request_page`，字段约束按协议文档校验；
- 每次轮询只返回 `rev` 大于设备已处理版本且最小的一条；
- 指令文件不存在、JSON 非法、结构错误或单条指令非法时，只在服务端记录警告，对外仍返回
  `200 {"ok": true, "command": null}`；
- `rev` 由人工维护，服务端不自动递增，也不缓存文件内容，修改文件后下一次轮询生效。

## 校验与行为约定

- 上报接口：`device_id` 必须匹配 `^zube-[0-9a-f]{12}$`，`fingerprint` 必须为 8 位十六进制；
  `pages` 可选，存在时校验页面类型；未知字段保留；
- 完整上报使用 `remote.rev` / `remote.last_command`，心跳使用顶层 `rev` / `last_command`；
- 请求体大小上限：上报 256 KiB、下发 16 KiB，超过返回 `413`；
- 校验失败返回 `422`，响应不回显请求输入值；不记录 URL、headers、body 等可能含敏感内容的字段；
- 不处理设备端限制类问题（如页面数量上限），由客户端自行约束。

## 部署注意

两个接口无鉴权，知道地址即可伪造上报或轮询指令，只能依赖 HTTPS 和地址不公开保护。
`docker-compose.yml` 与 `docker-compose.external-postgres.yml` 的 `web` 服务需挂载
`${MYSERVICE_DATA_DIR:-./data}:/app/data`，否则状态文件不会持久化。

## 测试

- 单元测试：`tests/unit/test_zube.py`；
- 路由白名单：`tests/unit/test_active_scope.py`；
- 功能测试：`tests/functional/test_http_api.py` 验证公开路径与真实 HTTP 闭环。
