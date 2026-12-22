# Zube 内容下发接口设计

状态：已实现。

协议依据：[`docs/zube网络接口/internet.md`](../zube网络接口/internet.md)
（设备上游文字与图片下发接口规范）；设备上报与指令侧说明见
[`docs/zube远程上报与下发/zube采集接口.md`](../zube远程上报与下发/zube采集接口.md) 与
[`docs/zube远程上报与下发/README.md`](../zube远程上报与下发/README.md)。

## 1. 目标

为 Zube 设备的请求页提供两个上游内容接口：

- 文字接口：URL 中带编号，从本地 JSON 对应表查出对应文字并返回设备可显示的 JSON；
- 图片接口：返回设备可解码的图片／GIF 二进制。

设备按页面配置主动轮询这两个地址，服务端不主动推送。本需求只新增读取型接口，
不修改数据库、不修改现有上报／指令协议。

## 2. 现状与约束

- 现有 Zube 接口均位于 `/api/zube` 前缀下，始终注册、不要求鉴权：
  `POST /api/zube/report`、`POST /api/zube/commands`。
- `docker-compose.yml` 已把 `${MYSERVICE_DATA_DIR:-./data}` 挂载到容器 `/app/data`，
  文案表和图片资源可直接放在宿主机 `data/` 下持久化。
- 设备要求：
  - 只把 HTTP `200` 视为成功，失败时保留旧内容并 60 秒后重试；
  - 文字接口返回 UTF-8 JSON 对象，必须包含小写字符串字段 `message`，响应体
    ≤ 8192 字节，`message` ≤ 767 字节，不支持 emoji；
  - 图片接口响应体 ≤ 1.5 MB（1572864 字节），支持 PNG／JPEG／GIF／BMP，建议返回
    正确 `Content-Type`、显式 `Content-Length`，不要 gzip，不要 304；
  - GIF 最多 24 帧、动图总像素 ≤ 262144，单帧 ≤ 1024×1024；
  - 设备单次请求超时约 8 秒连接／12 秒读取，接口应快速返回。

已准备的 GIF 资源：`data/gifs/rem-preview.gif`（宿主机实际路径
`/Users/zingliu/Code/my-service/data/gifs/rem-preview.gif`）。实测为 GIF89a、
128×128、7 帧、68364 字节，符合设备限制。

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

每次请求都重新读取该文件，不做进程内缓存；直接遍历／查找对应键即可，数据量很小。
新增或修改条目后，设备下一次轮询立即生效，无需重启服务。建议使用原子替换方式更新文件。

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

错误响应只返回简短 JSON（如 `{"detail": "文案暂不可用"}`／`{"detail": "文案编号不存在"}`），
不泄露服务器文件路径。服务端日志记录失败原因。

`HEAD` 返回与 `GET` 相同的状态码和响应头（无响应体），便于按协议文档用
`curl -I` 联调。

### 3.3 图片接口

```text
GET|POST|HEAD /api/zube/image
```

图片接口的 URL 本身就是一个可直接访问的图片地址，响应体直接返回图片二进制，不做
JSON 包装——设备 `requestKind=1` 只按图片解码响应体，返回 JSON 或重定向地址都会失败。

响应：

```http
HTTP/1.1 200 OK
Content-Type: image/gif
Content-Length: 68364
Cache-Control: no-store

<GIF89a...>
```

资源来源：配置项 `ZUBE_IMAGE_PATH`，默认 `data/gifs/rem-preview.gif`。相对路径按
进程工作目录解析（本地为仓库根目录，容器内为 `/app`，即挂载后的 `/app/data/...`）。

处理规则：

1. 每次请求重新读取文件，不做进程内缓存；替换文件后下一次设备轮询立即生效，
   无需重启服务；
2. 根据文件头魔数识别类型并设置 `Content-Type`：
   `GIF87a`／`GIF89a` → `image/gif`，PNG → `image/png`，JPEG → `image/jpeg`，
   BMP → `image/bmp`，便于后续把资源替换为其他受支持格式；
3. 显式设置 `Content-Length` 为文件字节数，返回完整响应体；
4. 运行时检查文件存在、可读、非空、大小 ≤ 1572864 字节、格式在支持列表内；
5. 图片尺寸、GIF 帧数和总像素由资源提供方保证；当前资源已验证符合限制。
   替换资源后应在测试或联调清单中复核。

失败行为：文件缺失、不可读、为空、超过 1.5 MB 或格式不受支持时，返回
`503 Service Unavailable` 和 JSON `{"detail": "图片暂不可用"}`，只在服务端日志记录
原因和路径，不向客户端泄露服务器路径。设备收到非 200 会保留旧图并在 60 秒后重试，
符合协议。

### 3.4 设备侧配置示例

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
  "url": "https://<服务地址>/api/zube/image",
  "requestKind": 1,
  "method": 0,
  "headers": "",
  "contentType": "",
  "body": "",
  "refreshMin": 5,
  "imageLimit": 1
}
```

也可以通过现有 `POST /api/zube/commands` 下发 `add_request_page` 指令添加这两个页面，
`request.kind` 分别为 `0`、`1`，`request.url` 指向上述地址；现有指令校验无需修改。

## 4. 配置与文件变更

在 `app/core/config.py` 的 `Settings` 新增：

| 配置 | 默认值 | 说明 |
|---|---|---|
| `ZUBE_MESSAGE_PATH` | `data/zube/messages.json` | 文字接口读取的编号文案表 |
| `ZUBE_IMAGE_PATH` | `data/gifs/rem-preview.gif` | 图片接口读取的文件 |

同步更新 `.env.example`、`AGENTS.md` 配置清单和 README 的 Zube 接口说明。
`docker-compose.yml` 和 `docker-compose.external-postgres.yml` 已有 `data` 挂载，
无需调整。

## 5. 部署与资源管理

- `data/` 不纳入 Git。部署时需准备：
  - 宿主机 `${MYSERVICE_DATA_DIR:-./data}/zube/messages.json`：首次可放入示例表
    （`0001` → `Hello World` 等），后续直接编辑该文件增删文案；
  - 宿主机 `${MYSERVICE_DATA_DIR:-./data}/gifs/rem-preview.gif`：默认目录与用户现有路径一致。
- 后续更换图片：用新文件原子替换 `data/gifs/rem-preview.gif`（或修改
  `ZUBE_IMAGE_PATH` 后重启），下一次设备轮询生效。
- 文案表与图片文件异常时接口返回非 200，设备保留旧内容并按 60 秒重试；修复文件后自动恢复。
- 接口无鉴权，知道地址即可读取文字和图片，与现有 Zube 接口风险一致，地址不得公开。
- 本地 worktree 未包含 `data/` 时，测试通过临时文件或 `ZUBE_MESSAGE_PATH`／
  `ZUBE_IMAGE_PATH` 指向资源路径，不把二进制资源提交进仓库。

## 6. 代码改动范围

- `app/core/config.py`：新增两个配置项；
- `app/services/zube.py`：新增文案表读取与匹配、文案规范化／截断、图片读取与格式识别等纯函数；
- `app/api/v1/endpoints/zube.py`：新增 `/message/{key}`、`/image` 路由；
- `tests/unit/test_zube.py`、`tests/unit/test_active_scope.py`：新增单元测试并更新
  路由白名单；
- `tests/functional/test_http_api.py`：补充真实 HTTP 验证；
- `.env.example`、`README.md`、`AGENTS.md`、`docs/zube远程上报与下发/README.md`：
  更新接口与配置说明。

不涉及数据库、模型、Alembic 迁移、前端和现有上报／指令行为。

## 7. 测试与验收

单元测试（`tests/unit/test_zube.py`）：

- 文字接口 GET／POST／HEAD 均返回 200、`application/json; charset=utf-8`、
  合法 JSON 对象且含字符串 `message`；中文不被转义；
- 按编号取到对应文字（含 `0001` 前导零、`1` 与 `0001` 区分）；新增／修改文案表后
  下一次请求立即生效；
- 超过 767 字节的文案在 UTF-8 字符边界截断；`\r\n` 被规范为 `\n`；空字符串可返回；
- 文案表缺失、JSON 非法、根节点不是对象、值非字符串返回 503；编号不存在返回 404；
- 图片接口返回完整文件字节、正确 `Content-Type`、`Content-Length` 和
  `Cache-Control: no-store`；替换文件后内容立即变化；
- PNG／JPEG／BMP 魔数识别；文件缺失、为空、超限、格式未知返回 503 且不泄露路径；
- 现有 Zube 上报／指令测试保持通过。

功能测试（`tests/functional/test_http_api.py`）：

- 真实 HTTP 下两个接口无需鉴权即可访问，文字接口可被 JSON 解析，图片接口返回
  字节长度与 `Content-Length` 一致；更新公开路由白名单。

手工联调：

```bash
curl -i http://127.0.0.1:8000/api/zube/message/0001
curl -I http://127.0.0.1:8000/api/zube/image
curl -s http://127.0.0.1:8000/api/zube/image -o /tmp/zube-image.gif
```

设备侧按协议文档第 7 节验收：文字显示与长文本滚动、GIF 循环播放、重复返回同一图片
时设备日志出现 `unchanged`、资源替换后设备下次刷新更新。

## 8. 明确不做

- 不做后台上传、管理页面或写接口，内容由配置和宿主机文件维护；
- 不做多图轮播、定时文案、按设备区分内容；
- 不改变现有 `/api/zube/report`、`/api/zube/commands` 的行为与鉴权方式；
- 不引入图片处理库，不对图片做缩放或转码。
