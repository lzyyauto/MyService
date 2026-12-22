# Zube 内容下发接口设计

状态：已实现。

协议依据：[`docs/zube网络接口/internet.md`](../zube网络接口/internet.md)
（设备上游文字与图片下发接口规范）；设备上报与指令侧说明见
[`docs/zube远程上报与下发/zube采集接口.md`](../zube远程上报与下发/zube采集接口.md) 与
[`docs/zube远程上报与下发/README.md`](../zube远程上报与下发/README.md)。

## 1. 目标

为 Zube 设备的请求页提供三个上游内容接口：

- 文字接口：URL 中带编号，从本地 JSON 对应表查出对应文字并返回设备可显示的 JSON；
- 图片接口：URL 中带图片名称，从图片目录读取对应图片并返回二进制；
- 留言板接口：读取留言 JSON，绘制 240×240 PNG 并缓存。

设备按页面配置主动轮询这些地址，服务端不主动推送。本需求只新增读取型接口，
不修改数据库、不修改现有上报／指令协议。

## 2. 现状与约束

- 现有 Zube 接口均位于 `/api/zube` 前缀下，始终注册、不要求鉴权。
- `docker-compose.yml` 已把 `${MYSERVICE_DATA_DIR:-./data}` 挂载到容器 `/app/data`，
  文案表、留言板 JSON 和图片目录可直接放在宿主机 `data/` 下持久化。
- 设备要求：
  - 只把 HTTP `200` 视为成功，失败时保留旧内容并 60 秒后重试；
  - 文字接口返回 UTF-8 JSON 对象，必须包含小写字符串字段 `message`，响应体
    ≤ 8192 字节，`message` ≤ 767 字节，不支持 emoji；
  - 图片接口响应体 ≤ 1.5 MB（1572864 字节），支持 PNG／JPEG／GIF／BMP，建议返回
    正确 `Content-Type`、显式 `Content-Length`，不要 gzip，不要 304；
  - GIF 最多 24 帧、动图总像素 ≤ 262144，单帧 ≤ 1024×1024；
  - 设备单次请求超时约 8 秒连接／12 秒读取，接口应快速返回。

## 3. 接口设计

### 3.1 公共约定

| 项目 | 约定 |
|---|---|
| 路径前缀 | `/api/zube`（沿用现有 Zube 路由） |
| 方法 | `GET`、`POST`、`HEAD`；请求体不参与内容选择 |
| 鉴权 | 无，与现有 Zube 接口一致；依赖 HTTPS 与地址不公开 |
| 成功状态码 | `200` |
| 响应压缩 | 不启用 gzip／br；当前应用未安装压缩中间件 |
| 缓存 | `Cache-Control: no-store`，不返回 304 |
| 数据库 | 不访问数据库，不新增模型或迁移 |

### 3.2 文字接口（编号 + JSON 对应表）

```text
GET|POST|HEAD /api/zube/message/{key}
```

`key` 为 URL 路径中的编号字符串，例如 `/api/zube/message/0001`。编号按字符串精确匹配，
不做数字归一化（`1` 和 `0001` 是两个不同条目）。

文案来源：本地 JSON 对应表，路径由配置项 `ZUBE_MESSAGE_PATH` 指定，默认
`data/zube/messages.json`。文件为“编号 → 文字”的 JSON 对象：

```json
{
  "0001": "Hello World",
  "0002": "你好，这里是 Z 收集系统",
  "0003": "第一行\n第二行"
}
```

每次请求都重新读取该文件，不做进程内缓存；直接查找对应键即可。新增或修改条目后，
设备下一次轮询立即生效，无需重启服务。建议使用原子替换方式更新文件。

响应示例：

```http
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8
Content-Length: 26
Cache-Control: no-store

{"message":"Hello World"}
```

处理规则：

1. 读取 JSON 对应表，按字符串键精确匹配 `key`；
2. 取到的值必须是字符串，否则视为文案表配置错误；
3. 将文字中的 `\r\n`、`\r` 规范为 `\n`（设备本身会忽略 `\r`）；
4. 按 UTF-8 字节数限制在 `767` 字节以内，超出时在字符边界截断，保证仍是合法
   UTF-8；响应体整体必然小于 8192 字节；
5. 允许空字符串（设备显示“（空消息）”），也允许文字中包含 `\n`；
6. 使用 UTF-8 编码且不转义中文（`ensure_ascii=False`）；
7. 不校验 emoji 等扩展字符，由文案表维护方按协议文档避免。

失败行为：

| 情况 | 状态码 | 设备行为 |
|---|---|---|
| 找到编号且值为字符串 | `200` + `{"message": ...}` | 更新文字 |
| 文案表文件不存在／不可读／JSON 非法／根节点不是对象／值为非字符串 | `503` | 保留旧文字，60 秒后重试 |
| 编号在表中不存在 | `404` | 保留旧文字，60 秒后重试 |

错误响应只返回简短 JSON，不泄露服务器文件路径。服务端日志记录失败原因。

### 3.3 图片接口（目录 + 文件名）

```text
GET|POST|HEAD /api/zube/image/{name}
```

`name` 为图片目录中的文件名，必须带扩展名，例如 `/api/zube/image/rem-preview.gif`。
旧的 `/api/zube/image` 路径已移除。

资源目录：配置项 `ZUBE_IMAGE_DIR`，默认 `data/images`。相对路径按进程工作目录解析
（本地为仓库根目录，容器内为 `/app`，即挂载后的 `/app/data/images/...`）。

处理规则：

1. 名称只允许目录内的单个文件名，拒绝 `/`、`\`、`..`、空名称、以 `.` 开头的隐藏文件
   以及指向目录外的符号链接；
2. 名称无效或文件不存在返回 `404`；
3. 每次请求重新读取文件，不做进程内缓存；替换图片后下一次设备轮询立即生效；
4. 根据文件头魔数识别类型并设置 `Content-Type`：
   `GIF87a`／`GIF89a` → `image/gif`，PNG → `image/png`，JPEG → `image/jpeg`，
   BMP → `image/bmp`；
5. 显式设置 `Content-Length` 为文件字节数，返回完整响应体；
6. 文件为空、不可读、超过 1572864 字节或格式不受支持时返回 `503`；
7. 图片尺寸、GIF 帧数和总像素由资源提供方保证，替换资源后应在联调清单中复核。

### 3.4 留言板接口（JSON → 240×240 PNG）

```text
GET|POST|HEAD /api/zube/board
```

留言来源：配置项 `ZUBE_BOARD_PATH`，默认 `data/zube/board.json`，独立于文案表。
格式：

```json
{
  "title": "留言板",
  "messages": [
    "第一条留言",
    "第二条留言"
  ]
}
```

- `title` 可选，默认 `留言板`，允许在 JSON 中修改；
- `messages` 必须为字符串数组；空字符串会被忽略；
- 根节点不是对象、`messages` 非数组或条目非字符串均视为文件无效。

图片布局（透明屏幕黑底 Q 萌风格）：

- 画布 240×240 RGB PNG，纯黑背景 `#000000`；
- 左上角显示白色粗体标题（26px），右上角点缀两颗小星星；
- 标题下方为粉／黄／青／绿四色分隔线；
- 正文 19px 粗体，浅白色，自动按像素宽度换行并按顺序排列；
- 每条留言之间留 4px 间距，不加项目符号或表情；
- 显示不下时按顺序显示能放下的内容，底部显示 `…`；
- 无留言时显示“暂无留言”；
- 使用 Pillow 绘制；Docker 镜像安装 `fonts-wqy-zenhei`，字体可通过
  `ZUBE_BOARD_FONT_PATH` 覆盖（可指向圆体／可爱字体），留空时自动查找常见中文字体。

刷新与缓存：

- 配置 `ZUBE_BOARD_REFRESH_SECONDS`，默认 `60` 秒；
- 每次请求先看缓存：距离上次检查不足间隔时直接返回内存中的 PNG，不读文件；
- 到达检查间隔后读取 JSON：内容（标题和留言）未变化时只更新时间并继续返回缓存，
  不重新绘制；内容变化时才重新绘制；
- JSON 缺失或无效时记录日志并继续返回上一次成功的 PNG；从未成功生成过则返回 `503`；
- 缓存只保存在进程内存，不写数据库；服务重启后首次请求重新生成。

响应：

```http
HTTP/1.1 200 OK
Content-Type: image/png
Content-Length: 20972
Cache-Control: no-store

<PNG...>
```

### 3.5 设备侧配置示例

文字页（以编号 `0001` 为例）：

```json
{
  "type": "request",
  "name": "消息",
  "enabled": true,
  "url": "https://<服务地址>/api/zube/message/0001",
  "requestKind": 0,
  "method": 0,
  "headers": "",
  "contentType": "",
  "body": "",
  "refreshMin": 5,
  "imageLimit": 10
}
```

图片页：

```json
{
  "type": "request",
  "name": "动图",
  "enabled": true,
  "url": "https://<服务地址>/api/zube/image/rem-preview.gif",
  "requestKind": 1,
  "method": 0,
  "headers": "",
  "contentType": "",
  "body": "",
  "refreshMin": 5,
  "imageLimit": 1
}
```

留言板页：

```json
{
  "type": "request",
  "name": "留言板",
  "enabled": true,
  "url": "https://<服务地址>/api/zube/board",
  "requestKind": 1,
  "method": 0,
  "headers": "",
  "contentType": "",
  "body": "",
  "refreshMin": 5,
  "imageLimit": 1
}
```

也可以通过现有 `POST /api/zube/commands` 下发 `add_request_page` 指令添加页面；
现有指令校验无需修改。

## 4. 配置与依赖变更

在 `app/core/config.py` 的 `Settings` 新增／调整：

| 配置 | 默认值 | 说明 |
|---|---|---|
| `ZUBE_MESSAGE_PATH` | `data/zube/messages.json` | 文字接口读取的编号文案表 |
| `ZUBE_IMAGE_DIR` | `data/images` | 图片接口读取的图片目录（替换原 `ZUBE_IMAGE_PATH`） |
| `ZUBE_BOARD_PATH` | `data/zube/board.json` | 留言板接口读取的留言 JSON |
| `ZUBE_BOARD_REFRESH_SECONDS` | `60` | 留言板检查 JSON 是否变化的最小间隔 |
| `ZUBE_BOARD_FONT_PATH` | 空 | 留言板字体路径，留空自动查找 |

依赖与镜像：

- `pyproject.toml` / `uv.lock` 增加 `pillow==13.0.0`；
- `Dockerfile` 安装 `fonts-wqy-zenhei`。

## 5. 部署与资源管理

- `data/` 不纳入 Git。宿主机需准备：
  - `${MYSERVICE_DATA_DIR:-./data}/zube/messages.json`：编号文案表；
  - `${MYSERVICE_DATA_DIR:-./data}/zube/board.json`：留言板 JSON；
  - `${MYSERVICE_DATA_DIR:-./data}/images/`：图片目录，原 `data/gifs/rem-preview.gif`
    移动到 `data/images/rem-preview.gif`。
- 更换图片：把新文件放入 `data/images/`，设备 URL 使用对应文件名；
- 修改留言板 JSON 后，最多经过一个检查间隔（默认 60 秒）生效；
- 文案表与图片文件异常时接口返回非 200，设备保留旧内容并按 60 秒重试；
- 接口无鉴权，知道地址即可读取内容，与现有 Zube 接口风险一致，地址不得公开。

## 6. 代码改动范围

- `app/core/config.py`：配置项调整与新增；
- `app/services/zube.py`：图片目录安全解析与按名称读取；
- `app/services/zube_board.py`：留言板 JSON 解析、240×240 绘制与缓存；
- `app/api/v1/endpoints/zube.py`：`/message/{key}`、`/image/{name}`、`/board`；
- `pyproject.toml`、`uv.lock`、`Dockerfile`；
- 单元测试、功能测试、路由白名单与测试夹具；
- `.env.example`、`README.md`、`AGENTS.md`、Zube 相关文档。

不涉及数据库、模型、Alembic 迁移、前端和现有上报／指令行为。

## 7. 测试与验收

单元测试：

- 文字接口：编号匹配、前导零、换行规范、UTF-8 截断、404／503；
- 图片接口：按不同文件名返回对应图片、替换立即生效、旧路径返回 404、名称穿越与
  符号链接拒绝、缺失 404、无效资源 503；
- 留言板：JSON 解析、默认／自定义标题、240×240 PNG、空留言与超长内容、检查间隔内
  不读文件、内容未变化不重绘、变化后重绘、JSON 无效保留旧图、缺失返回 503；
- 现有 Zube 上报／指令测试保持通过。

功能测试：

- 真实 HTTP 下三个接口无需鉴权即可访问，图片与留言板返回正确类型、长度和尺寸；
  更新公开路由白名单。

手工联调：

```bash
curl -i http://127.0.0.1:8000/api/zube/message/0001
curl -I http://127.0.0.1:8000/api/zube/image/rem-preview.gif
curl -s http://127.0.0.1:8000/api/zube/image/rem-preview.gif -o /tmp/zube-image.gif
curl -s http://127.0.0.1:8000/api/zube/board -o /tmp/zube-board.png
```

设备侧按协议文档第 7 节验收：文字显示与长文本滚动、GIF 循环播放、留言板图片显示，
资源或 JSON 替换后设备下次刷新更新。

## 8. 明确不做

- 不做后台上传、管理页面或写接口，内容由配置和宿主机文件维护；
- 不做多图轮播、定时文案、按设备区分内容；
- 不改变现有 `/api/zube/report`、`/api/zube/commands` 的行为与鉴权方式；
- 不对上传图片做缩放或转码，留言板只生成 PNG。
