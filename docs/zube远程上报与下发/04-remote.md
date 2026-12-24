# zube 远程上报与下发接口

状态：固件端已实现，默认服务地址为 `https://ms.2109116.xyz:20000`；服务端需要实现下文两个 HTTPS JSON 接口。

设计原则：

- 设备在局域网 NAT 后，所有请求都由设备主动发起，服务端不主动连设备。
- 上报与下发分成两个独立接口，默认都是 10 分钟一次。
- 上报分两种：首次联网或屏幕/配置状态变化时发完整上报；本地指纹没有变化时只发轻量心跳（报活）。
- 完全无感：成功或失败都不改变屏幕内容、不弹提示、不影响体感手势；失败只做限速退避。
- 不鉴权（私下使用）：请求不带令牌或签名；HTTPS 只负责传输加密。不要把这个地址公开。
- 远程只能增加、更新、删除**带远程 tag 的请求页**，不能修改或删除用户自己的页面。
- 远程页面有独立上限（当前 6 页），总页面上限仍为 12 页；容量状态随每次上报返回。
- 下发指令按 `device_id` 匹配设备；设备轮询时已携带自己的 `device_id`。

## 本次服务端同步调整清单（必看）

固件升级后协议有以下变化，服务端需要同步调整：

1. **页面归属 tag**：每个请求页增加 `tag`。`tag = 0` 是用户页面，远程不能动；`tag = 1–255` 是远程页面。上报的 `pages[]` 每一项都带 `tag`。
2. **远程容量**：远程页面最多 6 页，总页面最多 12 页。上报的 `remote` 对象新增 `pages`、`max_pages`、`total_pages`、`max_total_pages`、`full`、`can_add`、`full_reason`。
3. **指令数组**：下发响应新增 `commands` 数组，一次最多 2 条指令，共用同一个 `rev`；旧的单条 `command` 格式仍兼容。响应体上限提高到 8192 字节。
4. **增加指令必填 tag**：`add_request_page` 现在必须带 `tag`（1–255）。同 tag 已存在时原地更新，不再追加新页面。
5. **删除指令**：新增 `delete_request_page`，按 `tag` 删除远程页面；`tag = 0` 的用户页面会被拒绝。
6. **容量满时拒绝**：远程页已满或总页已满时，增加指令会被拒绝；设备仍会继续上报，并通过 `remote.full` / `remote.can_add` / `remote.full_reason` 和 `last_command.error` 体现。
7. **旧固件下发的页面**：旧版本没有记录 tag，升级后这些页面按 `tag = 0` 视为用户页面，远程无法删除。需要远程管理时，请先在控制台删除旧页面，再用新指令带 tag 重新下发。
8. **失败不会无限重试**：上报和下发各自按 60 → 120 → 240 → 600 秒退避，成功后清零；指令校验失败也会记录该 `rev`，同一版本不会重复执行。服务端重试被拒绝的指令必须提高 `rev`。
9. **心跳也带 remote 对象**：心跳保留顶层 `rev`、`last_command` 兼容字段，同时新增与完整上报同结构的 `remote` 对象，服务端可直接更新容量和最近指令结果。
10. **测试服务格式更新**：`tools/remote_test_server.py` 支持 `commands` 数组和按 `device_id` 定向，详见文末。

## 设备标识

`device_id` 由芯片出厂 MAC 在运行时派生，不写死在固件里，也不存 NVS：

```
device_id = "zube-" + 12 位小写十六进制 MAC
```

示例（本机基线 MAC `1c:29:04:3a:8c:64`）：

```
zube-1c29043a8c64
```

- 芯片 MAC 在 eFuse 中，OTA、恢复出厂、擦除 NVS 后都不变，可作为服务端设备表主键。
- 配网热点名继续使用后 4 位（`zube-8C64`），仅用于本地识别，不作为设备码。
- 服务端可按 `device_id` 关联可读名称、位置、首次上线、最后上报、IP/RSSI 历史。
- `name` 可选：当前默认 `zube-` 加小写 MAC 后 4 位（如 `zube-8c64`）。

## 调度、退避与防卡死

| 项目 | 默认值 | 说明 |
|---|---|---|
| 上报周期 | 600 秒 | 联网成功后约 2 秒上报一次，之后每 10 分钟检查一次；指纹变化时发完整上报，无变化时只发心跳 |
| 下发轮询周期 | 600 秒 | 与上报错开（联网后 60 秒首次轮询） |
| 连接超时 | 8 秒 | 复用 `Net` 的 HTTP 配置 |
| 单次请求读超时 | 12 秒 | 超时即视为失败，不重试同一次 |
| TLS 握手超时 | 10 秒 | 仅 HTTPS |
| 网络锁等待 | 最多 20 秒 | 远程任务等待共享网络锁超过 20 秒即失败退出，不无限等待其他请求 |
| 失败退避 | 60 秒 → 120 秒 → 240 秒 → 600 秒封顶 | 成功后清零；计数饱和，不会回绕到 60 秒 |
| 并发 | 每个接口同一时间最多一个请求 | 在独立低优先级任务中执行，不阻塞主循环、显示和手势 |

防卡死和限速策略：

- 上报和下发各自独立计时、独立退避；一个接口失败不会停止另一个接口。
- 任一时刻每个接口最多只有一个请求在飞；网络任务在独立低优先级任务中执行，主循环只做入队/出队和配置应用。
- 请求失败只进入退避，不写屏幕、不重启、不改变当前配置。
- 共享网络锁增加了 20 秒等待上限；即使其他请求异常占用网络，远程任务也会超时失败并进入退避，不会永久阻塞。
- 单次响应超过缓冲区上限视为失败并退避：上报响应上限 256 字节，下发响应上限 8192 字节。
- 下发指令校验失败或应用失败时，设备仍会记录该 `rev`，同一 `rev` 不会重复执行；服务端修正后必须提高 `rev` 再发。
- 指令处理完成（成功或失败）后约 2 秒触发一次上报，让服务端尽快看到 `last_command`；该上报失败同样进入退避，不会形成紧循环。
- 内存不足、队列暂时不可用等本地异常也会延迟 5–60 秒再试，不会忙等。

本地指纹覆盖屏幕和配置中变化较慢的部分：页面列表及请求页配置、页面 `tag`、页面名称/启用状态、请求运行状态与消息、天气状态、当前页、显示方向、远程版本与最近指令结果、IMU/存储状态。指纹不包含 `uptime`、`age`、`pending`、Wi-Fi RSSI、内存余量，避免每次上报都触发完整上报。

- 首次联网时发送完整上报；之后配置或页面内容变化时，在下一次上报检查中发送完整上报；远程指令处理完成后约 2 秒发送完整上报。成功后记录指纹。
- 指纹未变化：只发送心跳，服务端保留上一次完整上报，只更新最后在线时间、IP、RSSI、版本号、容量和最近指令结果等。

请求失败时不写屏幕、不重启、不改变当前配置。串口只输出一行简短状态，不打印请求头、请求体等可能含敏感内容的数据。

## 页面 tag 与容量规则

- `tag = 0`：用户页面（包括默认状态/天气/图片/请求页，以及用户在控制台新增的页面）。远程不能更新或删除。
- `tag = 1–255`：远程页面，只允许是请求页（`type = request`）。远程可以增加、更新、删除。
- 远程页面独立上限：`ZUBE_REMOTE_MAX_PAGES = 6`。
- 总页面上限：`ZUBE_MAX_PAGES = 12`（用户页面 + 远程页面）。
- 远程新增条件：`远程页面数 < 6` 且 `总页面数 < 12`。
- `full = true` / `can_add = false` 时，远程增加会被拒绝；远程仍可更新已有 tag 或删除已有远程页面来释放空间。
- 用户在局域网控制台保存页面时，已有请求页的 `tag` 会保留；用户新添加的页面固定 `tag = 0`。如果用户在控制台把远程请求页改成其他类型，该页会失去 tag，视为用户页面。
- 用户在控制台删除远程页面后，该 tag 消失，服务端下一次上报会看到页面减少；服务端不要假设远程页面一定还在，应以最近完整上报为准。

## 上报接口

```
POST {base}/api/zube/report
Content-Type: application/json
```

### 完整上报请求体

```json
{
  "device_id": "zube-1c29043a8c64",
  "name": "客厅小电视",
  "fw": "0.4.0",
  "fingerprint": "1a2b3c4d",
  "uptime": 12345,
  "wifi": {
    "ssid": "home-2.4g",
    "rssi": -58,
    "ip": "192.168.1.23"
  },
  "sys": {
    "heap": 123456,
    "psram": 6543210,
    "imu": true,
    "storage": true
  },
  "display": {
    "active": 0,
    "view": 1
  },
  "pages": [
    {
      "id": 0,
      "type": "status",
      "enabled": true,
      "name": "状态",
      "tag": 0
    },
    {
      "id": 1,
      "type": "weather",
      "enabled": true,
      "name": "天气",
      "tag": 0,
      "weatherMode": 0,
      "refreshMin": 15,
      "city": "",
      "runtime": {
        "valid": true,
        "stale": false,
        "pending": false,
        "age": 120,
        "temp": 18.5
      }
    },
    {
      "id": 2,
      "type": "image",
      "enabled": true,
      "name": "图片",
      "tag": 0,
      "images": ["a1b2c3"],
      "imageRotateSec": 10
    },
    {
      "id": 3,
      "type": "request",
      "enabled": true,
      "name": "请求",
      "tag": 0,
      "requestKind": 0,
      "method": 0,
      "contentType": "",
      "headers": "",
      "body": "",
      "refreshMin": 5,
      "imageLimit": 10,
      "url": "https://example.com/api/message",
      "runtime": {
        "valid": true,
        "stale": false,
        "pending": false,
        "httpCode": 200,
        "age": 42,
        "cached": 0,
        "error": "",
        "message": "示例消息"
      }
    },
    {
      "id": 4,
      "type": "request",
      "enabled": true,
      "name": "远程消息",
      "tag": 1,
      "requestKind": 0,
      "method": 0,
      "contentType": "",
      "headers": "",
      "body": "",
      "refreshMin": 5,
      "imageLimit": 10,
      "url": "https://example.com/api/remote-message",
      "runtime": {
        "valid": true,
        "stale": false,
        "pending": false,
        "httpCode": 200,
        "age": 10,
        "cached": 0,
        "error": "",
        "message": "远程内容"
      }
    }
  ],
  "remote": {
    "rev": 12,
    "last_command": {
      "rev": 12,
      "ok": true,
      "error": ""
    },
    "pages": 1,
    "max_pages": 6,
    "total_pages": 5,
    "max_total_pages": 12,
    "full": false,
    "can_add": true,
    "full_reason": ""
  }
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---|---|
| `device_id` | string | 必填，`zube-` 加 12 位小写 MAC |
| `name` | string | 可选，设备显示名 |
| `fw` | string | 固件版本，如 `0.4.0` |
| `fingerprint` | string | 本地状态指纹（8 位十六进制），完整上报和心跳都带 |
| `heartbeat` | bool | 心跳时固定为 `true`；完整上报不包含该字段 |
| `uptime` | number | 开机秒数 |
| `wifi.ssid` | string | 当前连接的 SSID，不含密码 |
| `wifi.rssi` | number | 信号强度 dBm |
| `wifi.ip` | string | 局域网 IPv4 |
| `sys.heap` / `sys.psram` | number | 剩余内存字节 |
| `sys.imu` | bool | 传感器是否正常 |
| `sys.storage` | bool | FFat 是否挂载 |
| `display.active` | number | 当前页索引 |
| `display.view` | number | 显示方向 1–8 |
| `pages` | array | 全部页面（包括未启用页） |
| `pages[].type` | string | `status` / `weather` / `image` / `request` |
| `pages[].enabled` | bool | 是否启用 |
| `pages[].name` | string | 页面名称 |
| `pages[].tag` | number | `0` 用户页面；`1–255` 远程页面（仅请求页） |
| 天气页附加字段 | — | `weatherMode`、`refreshMin`、`city`、`runtime` |
| 图片页附加字段 | — | `images`（素材 ID 列表）、`imageRotateSec` |
| 请求页附加字段 | — | `requestKind`、`method`、`contentType`、`headers`、`body`、`refreshMin`、`imageLimit`、`url`、`runtime` |
| 请求页 `runtime` | object | `valid`、`stale`、`pending`、`httpCode`、`age`（秒）、`cached`（图片缓存数）、`error`、`message` |
| `remote.rev` | number | 设备已处理的最后一个下发版本号，从未处理过为 0 |
| `remote.last_command` | object | 最近一次下发的处理结果：`rev`、`ok`、`error` |
| `remote.pages` | number | 当前远程页面数量（`tag > 0`） |
| `remote.max_pages` | number | 远程页面上限，当前为 6 |
| `remote.total_pages` | number | 当前总页面数 |
| `remote.max_total_pages` | number | 总页面上限，当前为 12 |
| `remote.full` | bool | 远程已无法新增页面 |
| `remote.can_add` | bool | `!full`，是否还能新增远程页面 |
| `remote.full_reason` | string | `""` 可新增；`remote_limit` 远程页满；`page_limit` 总页满；`both` 两者都满 |

说明：请求页的 `headers` / `body` / `url` 按需求原样上报，可能包含私有密钥或内容；服务端自行控制存储和访问。Wi-Fi 密码不上报。请求页较多且内容较长时，上报体可能达到十几 KB，服务端不要限制在 1–2 KB。

### 心跳请求体

状态指纹没有变化时，上报接口收到的是轻量心跳：

```json
{
  "device_id": "zube-1c29043a8c64",
  "name": "客厅小电视",
  "fw": "0.4.0",
  "heartbeat": true,
  "fingerprint": "1a2b3c4d",
  "uptime": 12345,
  "wifi": {
    "ssid": "home-2.4g",
    "rssi": -58,
    "ip": "192.168.1.23"
  },
  "rev": 12,
  "last_command": {
    "rev": 12,
    "ok": true,
    "error": ""
  },
  "remote": {
    "rev": 12,
    "last_command": {
      "rev": 12,
      "ok": true,
      "error": ""
    },
    "pages": 1,
    "max_pages": 6,
    "total_pages": 5,
    "max_total_pages": 12,
    "full": false,
    "can_add": true,
    "full_reason": ""
  }
}
```

服务端收到心跳时只更新该设备的最后在线时间、IP、RSSI、`uptime`、`rev`、最近指令结果和 `remote` 容量状态，保留上一次完整上报的 `pages` 等数据，不要用心跳覆盖完整页面列表。顶层 `rev` / `last_command` 是兼容旧服务的字段，与 `remote` 内同名字段一致。

### 响应

```
HTTP 200
{"ok": true}
```

设备不解析响应体；只有 HTTP 200 且响应体不超过 256 字节视为成功，其他状态、超时或响应过大视为失败并进入退避。响应体尽量保持 `{"ok":true}` 这种最小形式。

## 下发接口

```
POST {base}/api/zube/commands
Content-Type: application/json
```

### 请求体

```json
{
  "device_id": "zube-1c29043a8c64",
  "fw": "0.4.0",
  "rev": 12
}
```

`rev` 是设备已处理的最新下发版本号，设备首次轮询时为 `0`。服务端按 `device_id` 找到该设备自己的待下发队列；不要用其他设备的指令回复。

### 响应

没有下发内容时：

```
HTTP 200
{"ok": true, "command": null}
```

有下发内容时，推荐使用 `commands` 数组（1–2 条，共用同一个 `rev`）：

```
HTTP 200
{"ok": true, "rev": 13, "commands": [ { ... }, { ... } ]}
```

也兼容旧格式单条指令：

```
HTTP 200
{"ok": true, "rev": 13, "command": { ... }}
```

- `rev` 由服务端单调递增（计数器或时间戳均可），必须是正整数，设备只接受比本地已记录值更大的 `rev`。
- 每次轮询最多返回 2 条指令；超过 2 条或数组为空会被设备视为无效响应并进入退避。
- 响应体上限为 8192 字节；请使用紧凑 JSON，不要返回缩进格式。正常两条最大长度的请求页指令约 3.4 KB。
- 一批 `commands` 是原子操作：按数组顺序执行；任意一条校验或应用失败，整批不生效，设备不修改现有配置；但设备仍会记录该 `rev` 和 `last_command.error`，避免同一条坏指令被反复下发。
- 如果需要“删掉一页再加一页”来腾名额，请把 `delete_request_page` 放在 `add_request_page` 前面；反序时新增会先检查容量并失败。
- 服务端修正指令后要重试时，必须提高 `rev` 重新下发；同一个 `rev` 不会被重复执行。
- 指令处理完成后，设备约 2 秒后上报一次结果（成功或失败），随后恢复正常的 10 分钟轮询周期。
- 服务端出错、返回非 200、响应无效或超时时，设备进入退避（60 → 120 → 240 → 600 秒封顶），不会无间隔重试；服务端恢复后下一次退避到期会自动继续。

### 指令：`add_request_page`（新增或更新远程请求页）

```json
{
  "type": "add_request_page",
  "tag": 1,
  "name": "新内容",
  "enabled": true,
  "request": {
    "kind": 0,
    "url": "https://example.com/api/message",
    "method": 0,
    "contentType": "",
    "headers": "",
    "body": "",
    "refreshMin": 5,
    "imageLimit": 10
  }
}
```

字段约束：

| 字段 | 约束 |
|---|---|
| `tag` | 必填，整数 1–255；服务端为每个远程页面分配稳定 tag |
| `name` | 1–23 字节；不填时默认 `请求` |
| `enabled` | 可选，默认 `true` |
| `request.kind` | `0` JSON 文本 / `1` 图片或 GIF |
| `request.url` | 必填，`http://` 或 `https://`，少于 320 字节 |
| `request.method` | `0` GET / `1` POST |
| `request.contentType` | 少于 48 字节，仅 POST 使用 |
| `request.headers` | 少于 512 字节，每行 `Name: Value`，最多 16 行 |
| `request.body` | 少于 512 字节，仅 POST 使用 |
| `request.refreshMin` | 1–1440 分钟 |
| `request.imageLimit` | 1–10，仅图片类型使用 |

设备侧行为：

1. 校验字段和 `tag`；任一不合法则整条拒绝并记录错误，不修改现有配置。
2. 如果该 `tag` 已存在且是请求页：原地更新页面内容和配置，不新增页面、不占用新容量。
3. 如果是新 `tag`：检查总页数是否达到 12，再检查远程页数是否达到 6；任一已满则拒绝。
4. 追加到页面列表末尾，`type = request`、`remoteTag = tag`，写入 NVS。
5. 立即触发该请求页的首次请求；当前页不变，左右倾斜可切到新页面。
6. 成功或失败都不改变用户当前正在看的页面（更新已启用页面时，如果它原本是当前页则仍保持当前页）。

### 指令：`delete_request_page`（删除远程请求页）

```json
{
  "type": "delete_request_page",
  "tag": 1
}
```

字段约束：

| 字段 | 约束 |
|---|---|
| `tag` | 必填，整数 1–255 |

设备侧行为：

1. `tag = 0` 会被拒绝（`不能删除用户页面`），用户页面永远不能被远程删除。
2. 查找 `remoteTag == tag` 且 `type = request` 的页面；不存在则拒绝。
3. 删除该页并写入 NVS；后面的页面索引前移，当前页索引自动修正。
4. 如果删除的是当前显示页，自动落到其他启用页面（优先同位置的后一页，否则第一个启用页）。
5. 删除后释放一个远程页名额，下一次上报会更新 `remote.pages` / `full` / `can_add`。

### 批量示例：删除旧页并新增两页

```json
{
  "ok": true,
  "rev": 14,
  "commands": [
    {
      "type": "delete_request_page",
      "tag": 2
    },
    {
      "type": "add_request_page",
      "tag": 1,
      "name": "消息",
      "enabled": true,
      "request": {
        "kind": 0,
        "url": "https://example.com/api/message",
        "method": 0,
        "contentType": "",
        "headers": "",
        "body": "",
        "refreshMin": 5,
        "imageLimit": 10
      }
    }
  ]
}
```

## 服务端实现清单

### 设备表与上报存储

- 以 `device_id` 为主键保存设备记录；记录最后一次完整上报、最后一次心跳、最后在线时间、IP/RSSI、固件版本。
- 收到完整上报（没有 `heartbeat: true`）时覆盖保存 `pages`、`sys`、`display`、`remote` 等完整状态。
- 收到心跳时只更新在线时间、IP、RSSI、`uptime`、`rev`、`last_command` 和 `remote` 容量状态，不要用空 `pages` 覆盖完整状态。
- 上报响应只返回 `{"ok":true}`，保持很小；设备上报响应缓冲只有 256 字节。

### 页面与 tag

- 为每个远程页面分配稳定 `tag`（1–255），并在服务端记录该 tag 对应的页面内容；不要把同一个 tag 复用于不同页面，除非先删除旧页。
- 用户页面（上报里 `tag = 0`）只读展示，不要对它们下发删除或更新指令。
- 远程页面列表以设备最近完整上报中 `pages[]` 且 `tag > 0` 的请求页为准；设备控制台可能被用户修改或删除页面，服务端不能假设本地缓存永远正确。
- 如果远程页已被用户在设备控制台删除，服务端下次看到完整上报时同步移除；不要反复用同一个 tag 尝试更新（会重新创建页面，需确认这是期望行为）。

### 容量判断

- 下发新增前先看最近上报的 `remote`：
  - `can_add = false` 且 `full_reason = remote_limit`：远程页已有 6 页，先删除不需要的远程页再新增。
  - `can_add = false` 且 `full_reason = page_limit`：用户页面已占满总 12 页，远程无法新增；不要继续下发新增，等用户释放页面。
  - `full_reason = both`：远程页和总页都满。
- 如果服务端在 `can_add = false` 时仍下发新增，设备会拒绝并记录 `last_command.ok = false`；该 `rev` 已被消耗，服务端修正后必须提高 `rev`。
- 更新已有 tag 不占新名额，即使 `remote_limit` 已满也可以更新；删除远程页也会释放名额。

### 指令队列与响应

- 每个设备维护自己的待下发队列；`/api/zube/commands` 根据请求体的 `device_id` 取对应队列。
- 每次最多返回 2 条指令，使用同一个 `rev`，推荐用 `commands` 数组；没有指令返回 `{"ok":true,"command":null}`。
- `rev` 单调递增；设备上报的 `remote.rev`（或心跳顶层 `rev`）是设备已处理的版本。只返回 `rev > 设备 rev` 的指令。
- 响应必须是紧凑 JSON，总大小不超过 8192 字节；不要返回缩进、注释或额外大字段。
- 如果一批指令被设备拒绝，设备会在下一次上报的 `remote.last_command` 返回 `rev`、`ok:false`、`error`；服务端据此修正内容，提高 `rev` 再发。
- 指令执行成功也会通过 `remote.last_command` 回报；服务端可据此把队列中的该 rev 标记完成。
- 服务端可返回 HTTP 5xx 或超时模拟故障，但设备会退避；恢复后自动继续，无需人工干预。不要让接口长时间挂起不返回，以免占用设备网络任务（设备最多等待 20 秒网络锁、12 秒读超时）。

### 旧数据兼容

- 旧固件下发的页面没有 `tag`，升级新固件后按 `tag = 0` 视为用户页面。服务端看到的 `pages[]` 中这些页面 `tag = 0`，不能再远程删除或更新。
- 服务端可用完整上报中是否出现 `pages[].tag` 和 `remote.max_pages` 判断设备是否已升级到新协议；旧固件没有这些字段，且只识别单条 `command`。
- 如需把这些页面纳入远程管理：在设备控制台删除旧页面，或请用户删除；然后用带新 `tag` 的 `add_request_page` 重新下发。
- 升级后 `remote.rev` 保留旧值，服务端已有队列继续按 `rev > 设备 rev` 下发即可；旧格式单条 `command` 仍可用，但新增指令必须补上 `tag`。

### 安全

- 当前不做鉴权：知道接口地址的人可以伪造上报或下发请求页。私下使用时可以接受；接口地址不要公开。
- 如果以后需要最低成本的保护，可以在不改接口结构的情况下增加一个固定字符串字段（例如请求体加 `key`，或请求头加 `X-Zube-Key`），服务端校验即可。
- 远程下发只允许增加/更新/删除带 tag 的请求页，不开放 Wi-Fi、恢复出厂、显示方向等敏感配置。

## 固件实现与配置

- 实现位于 `src/remote.h`：主循环负责计算指纹、组装上报、校验并应用下发指令；独立低优先级任务只负责 HTTP 请求和解析响应，不直接读写页面配置。
- 远程页面 tag 复用 `PageConfig` 原有 `reserved` 字节（现名 `remoteTag`），NVS 布局不变；旧页面默认 tag 为 0。
- 远程页面上限常量 `ZUBE_REMOTE_MAX_PAGES = 6`，总页面上限 `ZUBE_MAX_PAGES = 12`，均在 `src/config.h`。
- 远程服务地址固定在固件编译期宏 `ZUBE_REMOTE_BASE`（当前为 `https://ms.2109116.xyz:20000`），不提供控制台设置，也不写入 NVS；用户侧完全无感。
- 旧测试固件留下的 NVS `remote` 地址键和测试期指令版本号会在首次启动时自动清除一次，设备随后以 `rev=0` 发送全新完整上报。
- 已处理的指令版本号保存在 NVS `zube` 命名空间的 `rrev` 键，重启后不会重复执行旧指令。
- 下发响应缓冲 `POLL_RESPONSE_LIMIT = 8192` 字节，在 PSRAM/堆中分配；解析后的指令 JSON 也存放在 PSRAM/堆中，主循环应用后释放，不占用主循环栈。
- 控制台保存页面时会保留请求页的 `tag`；用户新增页面固定 `tag = 0`。状态 JSON 也带 `tag`，前端草稿克隆不会丢失。
- 串口日志只输出 `[remote] device=...`、`[remote] report ok/failed`、`[remote] poll failed`、`[remote] command rev=...`、`[remote] commands applied count=...` 等简短信息，不输出请求头、请求体、消息正文。

## 本地测试服务

`tools/remote_test_server.py` 提供两个测试接口，使用 Python 标准库：

```sh
python3 tools/remote_test_server.py --port 8787
```

- 上报写入 `.pio/remote_last_report.json`，按 `device_id` 保存最后一次完整上报和心跳。
- 下发指令从 `.pio/remote_command.json` 读取，支持以下格式：
  - 单条旧格式：`{"rev": 13, "command": {...}}`
  - 批量新格式：`{"rev": 13, "commands": [{...}, {...}]}`（最多 2 条）
  - 按设备定向：`{"devices": {"zube-1c29043a8c64": {"rev": 13, "commands": [...]}}}`
  - 带设备过滤：`{"device_id": "zube-1c29043a8c64", "rev": 13, "commands": [...]}`
- 设备轮询时带的 `rev` 小于文件中的 `rev` 就返回对应指令；`commands` 数组会原样返回，单条 `command` 兼容返回单条。
- 自测：`python3 tools/remote_test_server.py --selftest`，验证完整上报、心跳、无指令、旧单条指令、批量指令、按设备定向和重复版本不重发。
- 真机测试需要临时用编译宏覆盖固定地址（例如 `-DZUBE_REMOTE_BASE=\"http://<Mac 局域网 IP>:8787\"`）重新编译；正式固件地址固定为 `https://ms.2109116.xyz:20000`。

## 后续 OTA（未实现，仅记录方向）

现有分区表已包含 `app0` / `app1`（各 3 MiB）和 `otadata`，具备 OTA 条件，不需要改分区表。

- 可通过下发指令携带固件版本、下载地址和 SHA-256，设备下载到非活动槽，校验大小和哈希后切换启动槽并重启。
- 只更新应用固件（`.pio/build/zube/firmware.bin`），不写 bootloader、分区表和 NVS/FFat，用户配置和素材保留。
- 应用镜像必须小于 3 MiB；发布前用 `image_info` 检查镜像头。
- 下载过程需要 HTTPS 证书校验、分块写入和低优先级执行，避免阻塞显示与手势；断电时旧槽仍可启动。
- OTA 指令的风险高于请求页，建议至少限制下载地址域名或校验 SHA-256；是否加入自动回滚（新固件联网自检失败回退旧槽）后续再定。
