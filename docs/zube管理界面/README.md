# Zube 管理界面

状态：已实现

## 1. 现状

### 1.1 目标

在现有前端（React + Vite，经 Nginx 代理 `/api/`）新增一个独立的 Zube 管理页面 `/zube`，内网直接使用、不要求 API Key。集中管理四块内容：

1. **在线设备总览**：查看所有已上报设备（在线状态、最后心跳/完整上报时间、固件版本、Wi-Fi SSID/IP/RSSI、运行时长、内存、当前页面、远程页容量 `remote.pages/max_pages`、已处理 `rev`、最近指令执行结果 `last_command`），展开可查看完整页面列表及各请求页运行状态、指令队列详情。
2. **指令下发与队列管理**：可视化查看 `commands.json` 中的批次（`rev`、目标设备、指令内容），支持新增/重发/删除批次；向目标设备下发“添加/更新远程请求页”（`add_request_page`）或“删除远程页”（`delete_request_page`）。下发前预检设备容量与 `rev` 单调递增规则。
3. **文案与留言板管理**：可视化维护编号文案表 `messages.json`（增删改查编号与文字，显示当前已有的 `/api/zube/message/{key}` 链接）；编辑留言板 `board.json`（标题与留言列表），内嵌预览实时渲染出的 240×240 留言板图片，并可一键把留言板下发为某台/全部设备的远程图片请求页。
4. **灵活内容源（动态接口注册）+ 远程下发**：用户在页面里像“装插件/加卡片”一样新增内容源，系统自动为它注册一个独立 URL（如 `/api/zube/feed/{slug}` 或 `/api/zube/feed-image/{slug}`），返回设备可直接消费的数据。设备端或远程下发时，把该 URL 作为 `request.url` 下发成 `request` 页面。

### 1.2 基线与约束（不可破坏）

- 现有公开接口行为保持不变：
  - `POST /api/zube/report`：完整上报/心跳按设备存为 `data/zube/device_<device_id>.json`。
  - `POST /api/zube/commands`：读取 `data/zube/commands.json`，按 `device_id` 和 `rev > 设备已处理 rev` 选最小 `rev` 批次（1–2 条指令，共用 `rev`，紧凑 JSON ≤ 8192 字节）；容量满且非原地更新/腾位时拦截；异常返回 `200 {"ok":true,"command":null}`。
  - `GET|POST|HEAD /api/zube/message/{key}`：读 `data/zube/messages.json` 返回 `{"message": "..."}`（≤767 字节）。
  - `GET|POST|HEAD /api/zube/image/{name}`：从 `data/images` 返回图片二进制。
  - `GET|POST|HEAD /api/zube/board`：读 `data/zube/board.json` 渲染 240×240 PNG（带缓存）。
- **存储与挂载**：生产 `web` 容器只挂载了 `${WEB_DATA_DIR:-${MYSERVICE_DATA_DIR:-./data}}:/app/data`，源码目录（`/app/app`）在容器内不持久。因此动态内容源配置与生成图片必须放在 `data/`（即 `data/zube/...`）下持久化，不能写到代码目录里。配置 JSON 放在 `data/zube/feeds.json`（或独立小 JSON 文件），生成的图片放在 `data/images/` 下，直接复用 `/api/zube/image/{name}`。
- **设备协议硬限制**（见 `docs/zube网络接口/internet.md` 与 `04-remote.md`）：
  - `request.kind = 0`（文字）：返回 JSON `{"message": "..."}`，UTF-8，`message` ≤ 767 字节，不支持 emoji，设备端 32px 字号滚动显示（约每行 6 个汉字、4 行可视，超长滚动）。
  - `request.kind = 1`（图片）：返回 PNG/JPEG/GIF/BMP，≤ 1.5 MB，居中裁切缩放到 240×240 RGB565；建议直接给 **240×240 PNG**。支持动图 GIF（≤24 帧，总像素 ≤262144）。
  - **重要机制**：设备是“按 `refreshMin`（1–1440 分钟）周期主动拉取 URL”，不是服务端实时推送。服务端下发 `add_request_page` 后，设备只在首次添加/URL 变更时立即请求一次；之后改图但 URL 不变时，设备要等下一次 `refreshMin` 到期才刷新（图片页改 URL 加查询参数可触发立即重新拉取）。
  - 远程页限制：`tag` 1–255，远程页最多 6 个、总页最多 12 个；`tag = 0` 是用户页不可动。远程页只能是 `type = request`（即 kind 0 文字或 kind 1 图片 URL），**固件协议本身不支持直接往屏幕“推像素/推位图”指令**，所有图形最终都走“生成 240×240 图片 URL → 设备请求该 URL 显示”。

## 2. 设计

### 2.1 页面入口与鉴权

- 前端路由：`/zube`（复用现有 Nginx `try_files ... /index.html` 与 `App.tsx` 路径分发方式，参考 `/sport`）。
- `App.tsx` 检测到路径为 `/zube` 时，直接渲染 `<ZubeAdminPage />`，**跳过 `AuthGate`（API Key 登录）**。
- 后端新增管理接口挂在 `/api/zube/admin/...` 下，无鉴权（与现有 Zube 接口一致，仅限内网/受控网络访问）。注意不要用会被设备误判的路径冲突；设备只访问 `/report`、`/commands` 以及被配置的 `request.url`。

### 2.2 动态内容源（Feeds）：接口与下发解耦

核心思路（已按确认意见调整）：
- **接口侧与下发侧彻底解耦**：新建一个内容源（Feed），系统只为它生成一个稳定的独立 HTTP 接口 `/api/zube/feed/{slug}`，按配置返回 `240×240 PNG`（默认）或 `{"message": "..."}` JSON。至于设备访问不访问、谁来访问这个 URL，Feed 本身不关心。
- **手动下发独立管理**：页面提供独立的下发面板，用户在下发时自由填写任何 `request.url`（可直接填某个 Feed 接口，也可填任意外部链接）、`kind`、名称、`refreshMin` 等，选择目标设备后写入 `commands.json`。
- **输入什么都能变成可读的 240×240 图**：默认所有 Feed 输出 240×240 图片；静态文字、抓取的 JSON 字段值都会被排版绘制成一张清晰的 240×240 图片（自动换行、字号/配色/模板可调）。也可以选择输出纯文字 JSON（`request.kind=0`）。

#### Feed 数据结构（存于 `ZUBE_FEEDS_PATH`，默认 `data/zube/feeds.json`，JSON 数组）

```json
[
  {
    "slug": "f-a1b2c3",
    "title": "每日提醒",
    "output": "image",
    "source": {
      "kind": "static",
      "text": "多喝水\n早点睡",
      "url": "",
      "method": "GET",
      "headers": "",
      "body": "",
      "jsonPath": "",
      "watermark": "",
      "cacheSeconds": 60
    },
    "render": {
      "template": "card",
      "title": "每日提醒",
      "bgColor": "#000000",
      "fgColor": "#FFFFFF",
      "accentColor": "#7DF9FF",
      "fontSize": 26,
      "align": "left"
    },
    "tag": 1,
    "version": 1,
    "updatedAt": "2026-12-25T08:00:00+00:00"
  }
]
```

- `slug`：接口标识，`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$`。留空自动生成 `f-<6位hex>`，避免中文路径在设备 URL 里编码问题；创建后不可改。
- `output`：`"image"`（默认，返回 `image/png` 240×240）或 `"text"`（返回 `{"message": ...}`，`request.kind=0`）。
- `source.kind` 支持三种来源：
  1. `static`：使用 `source.text` 文字内容。`output=image` 时绘制到 240×240；`output=text` 时作为 `message` 返回。
  2. `http_json`：请求 `source.url`（`method` 为 GET/POST，可带 `headers` / `body`），按 `jsonPath` 提取文本（支持 `a.b.0.c` 点路径或 `"{{a.b}} 模板"` 插值；留空时若 JSON 是字符串直接用，若是对象含字符串 `message` 字段则取之，否则紧凑 JSON 序列化）。提取出的内容统一按 `output` 渲染成 240×240 图或文字 JSON。上游返回非 JSON 纯文本时容错按原文处理。支持 `cacheSeconds`（0–3600，默认 60）短期缓存上游响应，避免多设备并发拉爆上游。
  3. `http_image`：拉取 `source.url` 指向的外部图片，用 Pillow 居中裁切缩放为 240×240 RGB PNG，支持在底部叠加 `watermark` 文字条；同样支持 `cacheSeconds` 缓存。外部图片源固定按图片输出（`output=image`）。
- `tag`：1–255 整数，作为该 Feed 下发时的默认推荐 tag。新建时自动分配未占用的最小 tag（跳过已有 Feed 的 tag），也允许手动改；仅作默认值，真正下发时下发面板可另行修改。

#### Feed 对外设备接口与预览

- `GET|POST|HEAD /api/zube/feed/{slug}`：公开无鉴权。实时读取 `feeds.json` 找到该 `slug`，求值并返回对应二进制/JSON：
  - 响应头带 `Cache-Control: no-store` 和正确的 `Content-Length`、`Content-Type`（`image/png` 或 `application/json; charset=utf-8`），不返回 304/gzip。
  - 设备侧请求忽略查询参数（管理页下发时可自行决定带不带 `?v=`）。
  - `slug` 不存在返回 `404`；上游拉取失败、超时、图片解析失败或绘图异常返回 `503`（设备保留旧图并在 60 秒后重试）。
- 管理接口 `POST /api/zube/admin/feeds/preview`：接收一份 Feed 定义（无需先保存），立即求值渲染并返回 PNG 或 JSON 预览，供编辑表单实时预览。

### 2.2.1 管理接口（`/api/zube/admin`，无鉴权，内网使用）

- `GET /overview`：一次返回前端首屏所需聚合数据：设备列表（解析 `device_*.json`，计算 15 分钟在线阈值）、指令文件原始条目与建议 `nextRev`、编号文案表 `messages.json`、留言板 `board.json`（不存在时给默认空结构）、`feeds` 列表。
- Feeds：`GET/POST /feeds`、`PUT/DELETE /feeds/{slug}`、`POST /feeds/preview`。
  - 修改内容/source/render 时自动递增 `version`、更新 `updatedAt`。
  - 所有写操作加按文件路径的线程锁并原子替换（`os.replace`），损坏 JSON 不静默覆盖（读取出错时报 503/422 提示，避免清掉用户数据）。
- 编号文案表 `messages.json`：`PUT /messages/{key}`（body `{"text": "..."}`）、`DELETE /messages/{key}`。key 限制非空、≤64 字符、不含 `/` 与控制字符。写入后 `/api/zube/message/{key}` 下次请求立即读到新值（原逻辑本就每次重读文件）。
- 留言板 `board.json`：`GET /board`、`PUT /board`（body `{"title": "...", "messages": [...]}`）。保存后主动清除 `zube_board` 进程内缓存，使下一次 `/api/zube/board` 立即重新绘制新图，无需等待 `ZUBE_BOARD_REFRESH_SECONDS`。
- 指令队列 `commands.json`：
  - `GET /commands`：返回 `{"entries": [...], "nextRev": N}`。
  - `POST /commands`：body `{"device_id": null | str | [str], "commands": [...], "rev"?: int}`。
    - `device_id` 为 `null` 表示广播（文件里不写 `device_id`），字符串定向一台，字符串数组定向多台；设备号格式校验 `^zube-[0-9a-f]{12}$`。
    - `commands` 支持 1–20 条指令（复用 `validate_command` 逐条校验），超过 2 条自动拆成每批最多 2 条的多个批次（一批内共用 `rev`）。
    - `rev` 缺省时取 `max(文件中所有合法 rev, 所有已上报设备的 remote.rev, 0) + 1` 开始连续递增；显式传 `rev` 时若与现有批次冲突则报错提示。
    - 文件不存在时自动创建；文件已存在但非法 JSON 时报错返回，不直接覆盖。
  - `DELETE /commands/{rev}`：删除该 `rev` 的所有批次条目（仅清理服务端队列，设备已执行的指令不会回滚）。

### 2.3 240×240 绘图设计（Pillow）

新建 `app/services/zube_render.py`（复用 `zube_board.py` 的字体查找与换行/截断工具，可将其通用函数提取或导入复用）：

- **卡片模板 `card`**（适合文字源）：黑底/自定义纯色底、顶部彩色标题栏、正文大字自动换行（字号可调 18–48px）、底部小字日期或来源。支持简单色彩配置。
- **全屏文字模板 `poster`**：无标题栏，大字号居中或左上对齐排版（接近大屏便利贴效果）。
- **外部图片处理**：Pillow 打开（校验 PNG/JPEG/GIF 首帧/WebP 转 PNG 兼容）→ 中心正方形裁切 → LANCZOS 缩放到 240×240 → 转 RGB 保存 PNG。输出稳定可哈希。

### 2.4 前端页面布局（`/zube`）

单页四个 Tab（或左侧导航 + 右侧内容）：

1. **设备总览**：卡片网格展示每台设备（在线绿点：最后在线 < 15 分钟；远程容量进度条 `remote.pages/6` 和 `total/12`；最近指令结果徽标；点击展开看 pages 详情和 `last_command.error`）。顶部有“刷新”按钮（默认 30 秒自动刷新一次，可暂停）。每台设备卡片上有“下发内容到这台”快捷按钮（自动带上该 `device_id` 跳到下发弹窗）。
2. **内容源与 Feed**：网格卡片展示每个 Feed（内嵌 240×240 实时缩略图预览，文字源则展示文本气泡预览）、对应的设备 URL（一键复制）、`tag`、刷新间隔，操作按钮：“编辑”、“立即推送到设备”（弹窗选设备、tag、refreshMin、URL 前缀，点确定即生成下发批次）、“删除源”。
   - 顶部“+ 新增内容源”按钮打开创建表单：选类型（文字 JSON / 图片绘制）→ 选来源（手动填文字 / 拉取链接提取文字 / 拉取外部图片）→ 填参数 → 右侧实时预览 240×240 效果（防抖 500ms 调用预览接口）→ 保存。保存时询问“是否立即下发到设备”，可直接勾选目标设备一步完成。
3. **留言板与文案表**：
   - 上半区留言板：标题输入、留言列表增删改、实时 240×240 图片预览、保存按钮、“下发留言板到设备”按钮（自动包装成图片 Feed 下发）。
   - 下半区编号文案表：`messages.json` 的表格视图，编号、文字、设备链接（`/api/zube/message/{key}`）、复制链接、修改、删除、新增编号；每行有“下发为文字页”按钮（走 `/api/zube/message/{key}` URL 的 `add_request_page`）。
4. **指令队列与原始下发**：
   - 表格展示 `commands.json` 中的批次：`rev`、目标设备、指令摘要、已处理状态（对比各设备上报的 `rev` 与 `last_command` 判断“已执行/待执行/执行失败及错误原因”）。
   - 支持删除历史批次、手动新增原始指令批次（选 `add_request_page` 表单或粘贴 JSON，自动校验并分配新 `rev`）。

### 2.5 配置项与路径

新增配置（沿用 `data/zube` 目录，随 `WEB_DATA_DIR` / `MYSERVICE_DATA_DIR` 挂载自动持久化）：

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `ZUBE_FEEDS_PATH` | `data/zube/feeds.json` | Feed 定义与 tag/version 记录（JSON 对象数组或 `{slug: {...}}`，采用数组方便保序） |

- 所有写 JSON 操作复用现有 `_atomic_write_json` + 按路径加锁，避免并发写坏文件。
- 外部 URL 拉取：仅允许 `http://` 和 `https://`，超时 5 秒，最大响应 2MB，不跟随到非 http(s) 的重定向。内网使用不禁止内网 IP（用户可能要抓自己 NAS/路由器的图或接口）。
- 后端外部请求库：现有 `pyproject.toml` 已含 `httpx==0.25.2`，直接复用 `httpx.Client(timeout=...)`，不新增依赖。

### 2.6 兼容策略、风险与回退

- **兼容策略**：不改动 `/api/zube/report`、`/api/zube/commands` 协议和现有 message/image/board 路径。新增路由均注册在 `app/api/v1/endpoints/zube_admin.py` 与 `zube.py` 的新路径下，并同步更新 `test_active_scope.py` 和 `tests/functional/test_http_api.py` 的路由白名单。
- **指令与手改文件共存**：若用户同时手工编辑 `commands.json`，管理接口每次请求实时读取文件、追加时按现有最大 `rev` + 1 写入并原子替换，不破坏手工条目（若手工条目格式非法，跳过并提示，不阻塞其他批次下发）。
- **风险**：
  1. 固件协议只支持远程下发“请求页配置”，不能直接推流或改用户页（`tag=0`），UI 上会明确提示远程页上限 6、总页上限 12。
  2. 设备修改 URL 或首次添加才立即拉取，因此“立即推送”依赖 `?v=` 改变 URL 或重新下发触发配置变更。需确认固件在“同 tag 原地更新但仅 URL 查询参数变化”时是否清空旧图并立即请求——协议 `internet.md` 2.4 写明“修改 URL … 清空旧消息/旧图并立即请求”，因此加 `?v=` 是可靠触发立即刷新的手段（若同 tag 更新在固件内比较配置，URL 字符串不同即视为 URL 修改）。
  3. 内网无鉴权：任何人能访问 `/zube` 或 `/api/zube/admin` 就能改下发内容，仅限内网可信网络使用，与现有 Zube 接口风险一致。
- **回退路径**：前端删除 `/zube` 分支与 `ZubeAdminPage`；后端取消 `zube_admin` 路由注册与 `zube.py` 新增路由即可完全恢复原状，`data/zube/feeds.json` 留存不影响原有接口。

### 2.7 验收标准

1. 单元测试 `./scripts/test.sh unit` 通过，`app/` 覆盖率 ≥ 95%（目标 100%），不访问真实网络（用 `httpx.MockTransport` 或 mock 客户端）、不写真实 `data/`。
2. 前端 `npm ci && npm run test && npm run build` 通过。
3. 浏览器手工/自动化验收：
   - 无 API Key 访问 `/zube` 直接打开；原 `/` 和 `/sport` 仍要求登录。
   - 模拟上报两台设备后，设备列表正确显示在线状态、容量与页面列表。
   - 新建一个“手动文字 → 图片”Feed，预览为 240×240 PNG，`/api/zube/feed-image/{slug}` 可直接返回图片且尺寸为 240×240；修改内容后 `?v=` 变化且下发指令生成正确。
   - 新建一个“链接 JSON”Feed（mock 上游返回），`/api/zube/feed/{slug}` 返回提取后的 `{"message": ...}`。
   - 修改留言板保存后 `/api/zube/board` 立即返回新图（不等 60 秒缓存）。
   - 向指定设备下发 Feed 后，`POST /api/zube/commands` 带该 `device_id` 且 `rev=0` 能收到对应 `rev` 与 `add_request_page` 指令；容量满的设备自动被拦截。

## 3. 实施

按确认意见调整为“接口生成与设备下发解耦”后实施完成：

- 配置与存储：新增 `ZUBE_FEEDS_PATH`（默认 `data/zube/feeds.json`，JSON 数组），同步到 `app/core/config.py`、`.env.example` 与 `docker-compose.external-postgres.yml`（落在 `/app/data` 挂载卷内）。所有写文件操作加按路径锁并通过 `_atomic_write_json` 原子替换，读取损坏文件时报 503 而不覆盖用户数据。
- 后端模块：
  - `app/services/zube_render.py`：Pillow 绘制 240×240 `card`/`poster` 模板（字号 14–48、自定义标题/背景/文字/强调色、左中右对齐、自动换行与 `…` 截断），以及外部图片居中裁切缩放为 240×240 RGB PNG 并叠加底部水印。
  - `app/services/zube_admin.py`：Feeds CRUD、上游 URL 抓取（GET/POST、自定义请求头/Body、5 秒超时、2MB 响应上限、0–3600 秒内存缓存）、JSON 路径提取（点路径或 `{{...}}` 模板）与纯文本容错、文案表读写、留言板保存并调用 `zube_board.invalidate_board_cache()` 立即清缓存、指令批次追加（自动分配 `rev` 或显式 `rev` 冲突检查，超 2 条自动拆批）与删除、设备汇总。
  - `app/api/v1/endpoints/zube_admin.py`：`/api/zube/admin/overview|feeds|feeds/preview|messages|board|commands`，全部无鉴权。
  - `app/api/v1/endpoints/zube.py`：新增公开 `GET|POST|HEAD /api/zube/feed/{slug}`，每次实时读取 `feeds.json` 求值，带 `Cache-Control: no-store` 与显式 `Content-Length`；不存在 404，求值失败 503。
  - 原 `/report`、`/commands`、`/message/{key}`、`/image/{name}`、`/board` 行为保持不变。
- 前端模块：
  - `App.tsx` 识别 `/zube` 直接渲染 `ZubeAdminPage`，不渲染 `AuthGate`（`/` 与 `/sport` 门禁不变）。
  - `pages/ZubeAdminPage.tsx` 四个 Tab（设备总览 / 内容源接口 / 留言板与文案 / 指令队列）+ 底部可展开的下发抽屉（默认隐藏，点“手动下发指令”或任意“去下发”按钮展开并预填，也可完全手填任何 URL 或原始 JSON）。
  - `zubeDispatch.ts` 负责前端表单校验并组装指令（设备号格式校验、广播/单台/多台、名称 ≤23 字节、URL <320 字节、tag 1–255、refreshMin 1–1440、imageLimit 1–10）。

## 4. 验证

- **后端单元测试**：`./scripts/test.sh unit` 通过（318 项测试），`app/` 语句覆盖率 **100%**。外部抓取全部使用 `httpx.MockTransport` 替身，不写真实 `data/`。
- **前端测试与构建**：在 `frontend/` 执行 `npm run test`（4 个测试文件、19 个用例全部通过）和 `npm run build`（`tsc -b && vite build` 成功）。
- **生产 Compose 配置校验**：用合成环境变量执行 `docker compose config --format json` 验证内置/外部两份 Compose 均能正确解析 `ZUBE_FEEDS_PATH` 且 Web 挂载仍为 `/web-data -> /app/data`。
- **本机真实 HTTP + 浏览器验收（非 Docker 生产栈）**：本机 Docker daemon 未运行，未能跑 `docker-compose.functional.yml` 容器功能测试（新增了对应功能测试用例 `test_zube_admin_and_feed_endpoints_work_without_authentication` 待 Docker 可用时执行）。改为在宿主机以临时 uvicorn 进程（跳过 `init_db` 连库）+ 静态服务代理 `/api` 托管生产构建产物，用 Playwright + Chromium 在 1440×1000 桌面与 390×844 手机视口完成端到端验收：
  - `/zube` 无 API Key 直接打开（页面无 API Key 输入框），访问 `/` 仍显示登录门禁；
  - 模拟两台设备上报后，设备卡片正确显示在线绿点、IP/SSID/RSSI、运行时长、远程页 `1/6`（满员显示 `6/6 已满(both)`）和最近指令结果；
  - 新建“喝水提醒”手动文字 Feed，编辑弹窗实时渲染出带“每日提醒”标题和正文的 240×240 图，保存后接口 `/api/zube/feed/f-xxxx` 返回 `200` `image/png`（PNG 尺寸 240×240）；
  - 点击“去下发”自动预填 URL 并展开下发面板，提交后 `commands.json` 写入 `rev=3` 批次；模拟设备 `POST /api/zube/commands`（`rev=2`）成功拿到该 `add_request_page` 指令；
  - 留言板新增留言保存后 `/api/zube/board` 立即返回新图（不等待 60 秒缓存）；新增编号文案 `0001` 后 `GET /api/zube/message/0001` 立即返回 `{"message":"你好，来自编号文案接口"}`；
  - 浏览器运行期间 `pageerror` 数量为 0；临时服务进程与临时文件均已清理（仅 `.cache/` 内留验收截图与临时数据，不进 Git）。

## 5. 交付

- **结构**：新增 3 个后端文件（`zube_admin.py` 服务与端点各一、`zube_render.py`）、8 个前端文件（`zubeApi.ts`、`zubeDispatch.ts`、`ZubeAdminPage.tsx` 及 `pages/zube/` 下 4 个子面板、`zube.test.tsx`）与对应单测；改动 `config.py`、`main.py`、`zube.py`、`zube_board.py`（仅新增 `invalidate_board_cache`）、`App.tsx`、`styles.css`、Compose、`.env.example`、`AGENTS.md`、`README.md`。
- **与设计的差异**：按用户确认意见，取消了“一键强绑定 tag/rev 的 `dispatch-feed` 专用接口”和“设备访问地址前缀设置”，改为统一走通用 `/admin/commands` 下发接口，URL 完全由下发面板决定（可自由填写或从 Feed/留言板/文案预填）；`tag` 在 Feed 上只作为预填默认值保存，不限制下发时使用。Feed 外部 JSON 源除了结构化点路径，还支持 `{{...}}` 模板插值与纯文本容错；`clock` 内置小工具模板第一版未做（现有模板已足够扩展）。
- **限制**：
  1. 内网无鉴权：`/zube` 与 `/api/zube/admin/*` 任何能访问该网络地址的人都可修改内容与下发指令，不要暴露公网。
  2. 设备按 `refreshMin` 周期拉取：修改 Feed 内容不改 URL 时，设备要等下一次刷新才拉新图；需要立即刷新可在下发 URL 后加 `?v=1` 之类的变化参数或改 URL 下发（设备协议规定 URL 变化立即重新请求）。
  3. 远程页受固件容量限制（远程最多 6 页、总页最多 12 页），服务端容量拦截逻辑沿用原有 `select_command` 实现。
- **回退步骤**：还原 `App.tsx` 的 `/zube` 分支与 `main.py` 的 `zube_admin` 路由注册即可关闭页面与管理写接口；已生成的 `data/zube/feeds.json` 不再读写，删除或保留均不影响原有上报/下发接口。
