# zube 远程上报与下发接口（草案）

状态：协议已定为 HTTPS + JSON，服务端地址待定，固件和服务端尚未实现。本文只约定接口形式。

设计原则：

- 设备在局域网 NAT 后，所有请求都由设备主动发起，服务端不主动连设备。
- 上报与下发分成两个独立接口，默认都是 10 分钟一次。
- 上报分两种：首次联网或屏幕/配置状态变化时发完整上报；本地指纹没有变化时只发轻量心跳（报活）。
- 完全无感：成功或失败都不改变屏幕内容、不弹提示、不影响体感手势；失败只做限速退避。
- 不鉴权（私下使用）：请求不带令牌或签名；HTTPS 只负责传输加密。不要把这个地址公开。
- 远程只新增请求页，不修改用户已有的页面。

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
- `name` 可选：以后如果在控制台增加设备名设置，随上报一起发送；当前默认 `zube-` 加小写 MAC 后 4 位（如 `zube-8c64`）。

## 调度与失败处理

| 项目 | 默认值 | 说明 |
|---|---|---|
| 上报周期 | 600 秒 | 联网成功后立即上报一次，之后每 10 分钟一次；无变化时只发心跳 |
| 下发轮询周期 | 600 秒 | 与上报错开（联网后 60 秒首次轮询） |
| 连接超时 | 8 秒 | 复用 `Net` 的 HTTP 配置 |
| 单次请求总超时 | 15 秒 | 超时即视为失败，不重试同一次 |
| 失败退避 | 60 秒 → 120 秒 → 240 秒 → 600 秒封顶 | 成功后清零，不会无间隔重试 |
| 并发 | 每个接口同一时间最多一个请求 | 在独立低优先级任务中执行，不阻塞主循环、显示和手势 |

本地指纹覆盖屏幕和配置中变化较慢的部分：页面列表及请求页配置、页面名称/启用状态、请求运行状态与消息、天气状态、当前页、显示方向、远程版本与最近指令结果、IMU/存储状态。指纹不包含 `uptime`、`age`、`pending`、Wi-Fi RSSI、内存余量，避免每次上报都触发完整上报。

- 首次联网、配置或页面内容变化、远程指令应用后：发送完整上报，成功后记录指纹。
- 指纹未变化：只发送心跳，服务端保留上一次完整上报，只更新最后在线时间、IP、RSSI、版本号等。

请求失败时不写屏幕、不重启、不改变当前配置。串口只输出一行简短状态，不打印请求头、请求体等可能含敏感内容的数据。

## 上报接口

```
POST {base}/api/zube/report
Content-Type: application/json
```

### 请求体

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
      "name": "状态"
    },
    {
      "id": 1,
      "type": "weather",
      "enabled": true,
      "name": "天气",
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
      "images": ["a1b2c3"],
      "imageRotateSec": 10
    },
    {
      "id": 3,
      "type": "request",
      "enabled": true,
      "name": "请求",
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
    }
  ],
  "remote": {
    "rev": 12,
    "last_command": {
      "rev": 12,
      "ok": true,
      "error": ""
    }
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
| 天气页附加字段 | — | `weatherMode`、`refreshMin`、`city`、`runtime` |
| 图片页附加字段 | — | `images`（素材 ID 列表）、`imageRotateSec` |
| 请求页附加字段 | — | `requestKind`、`method`、`contentType`、`headers`、`body`、`refreshMin`、`imageLimit`、`url`、`runtime` |
| 请求页 `runtime` | object | `valid`、`stale`、`pending`、`httpCode`、`age`（秒）、`cached`（图片缓存数）、`error`、`message` |
| `remote.rev` | number | 设备已处理的最后一个下发版本号，从未处理过为 0 |
| `remote.last_command` | object | 最近一次下发的处理结果：`rev`、`ok`、`error` |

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
  }
}
```

服务端收到心跳时只更新该设备的最后在线时间、IP、RSSI、`uptime`、`rev` 和最近指令结果，保留上一次完整上报的 `pages` 等数据，不要用心跳覆盖完整状态。心跳体通常只有两三百字节。

### 响应

```
HTTP 200
{"ok": true}
```

设备不解析响应体；只要 HTTP 状态为 2xx 就视为成功，其他状态或超时视为失败并进入退避。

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

`rev` 是设备已处理的最新下发版本号，设备首次轮询时为 `0`。

### 响应

没有下发内容时：

```
HTTP 200
{"ok": true, "command": null}
```

有下发内容时：

```
HTTP 200
{"ok": true, "rev": 13, "command": { ... }}
```

- `rev` 由服务端单调递增（计数器或时间戳均可），设备只接受比本地已记录值更大的 `rev`。
- 每次轮询只返回一条指令，多条指令由服务端排队。
- 设备处理指令后保存 `rev` 和结果；即使指令校验失败也记录该 `rev`，避免同一条坏指令被反复下发。失败原因通过下一次上报的 `remote.last_command` 带回。
- 服务端要重试被拒绝的指令时，需要提高 `rev` 重新下发。

### 指令：`add_request_page`（必做）

在页面列表末尾新增一个启用的请求页，用户只会看到多了一个屏幕，原有页面不被修改。

```json
{
  "type": "add_request_page",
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

字段约束与局域网控制台保存页面时一致：

| 字段 | 约束 |
|---|---|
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

1. 校验字段；任一不合法则整条拒绝并记录错误，不修改现有配置。
2. 页面数已达到 12 时拒绝。
3. 追加新页面（`type = request`、`enabled` 按指令、默认启用），写入 NVS。
4. 立即触发该请求页的首次请求；当前页不变，左右倾斜可切到新页面。
5. 成功或失败都不改变用户当前正在看的页面。

### 指令：`update_request_page` / `remove_request_page`（可选，后续按需加）

- `update_request_page`：带 `id`（页面索引）和需要覆盖的字段，只允许修改 `type = request` 的页面，用于更新之前远程添加的页面内容。
- `remove_request_page`：带 `id`，只删除 `type = request` 的页面，且至少保留一个启用页面。
- 用户原有页面如需保护，可由服务端只对上报里出现过的远程页面 `id` 下发。

## 安全与后续扩展

- 当前不做鉴权：知道接口地址的人可以伪造上报或下发请求页。私下使用时可以接受；接口地址不要公开。
- 如果以后需要最低成本的保护，可以在不改接口结构的情况下增加一个固定字符串字段（例如请求体加 `key`，或请求头加 `X-Zube-Key`），服务端校验即可。
- 远程下发只允许新增/修改请求页，不开放 Wi-Fi、恢复出厂、显示方向等敏感配置。

## 固件实现与配置

- 实现位于 `src/remote.h`：主循环负责计算指纹、组装上报、校验并应用下发指令；独立低优先级任务只负责 HTTP 请求和解析响应，不直接读写页面配置。
- 远程服务地址保存在 NVS `zube` 命名空间的 `remote` 键；未设置时读取编译期宏 `ZUBE_REMOTE_BASE`（默认空，即关闭）。在局域网控制台“设备”页的“远程上报”中填写地址后立即生效，留空表示关闭。
- 控制台接口 `POST /api/remote`（需要 `X-Zube-Token`）参数 `base`，例如 `base=http://192.168.1.10:8787`。
- 已处理的指令版本号保存在 NVS `zube` 命名空间的 `rrev` 键，重启后不会重复执行旧指令。
- 串口日志只输出 `[remote] device=...`、`[remote] report ok/failed`、`[remote] poll failed`、`[remote] command rev=...`、`[remote] page added id=... name=...` 等简短信息，不输出请求头、请求体、消息正文。

## 本地测试服务

`tools/remote_test_server.py` 提供两个测试接口，使用 Python 标准库：

```sh
python3 tools/remote_test_server.py --port 8787
```

- 上报写入 `.pio/remote_last_report.json`，按 `device_id` 保存最后一次完整上报和心跳。
- 下发指令从 `.pio/remote_command.json` 读取，格式为 `{"rev": 13, "command": {...}}`（也支持 `{"commands": [...]}`）；设备轮询时带上的 `rev` 小于文件中的 `rev` 就返回该指令。
- 自测：`python3 tools/remote_test_server.py --selftest`，验证完整上报、心跳、无指令、下发指令和重复版本不重发。
- 真机测试时把控制台里的远程服务地址设为 `http://<Mac 局域网 IP>:8787`。设备联网后 2 秒内上报，约 6 秒后轮询一次；之后恢复 10 分钟周期。

## 后续 OTA（未实现，仅记录方向）

现有分区表已包含 `app0` / `app1`（各 3 MiB）和 `otadata`，具备 OTA 条件，不需要改分区表。

- 可通过下发指令携带固件版本、下载地址和 SHA-256，设备下载到非活动槽，校验大小和哈希后切换启动槽并重启。
- 只更新应用固件（`.pio/build/zube/firmware.bin`），不写 bootloader、分区表和 NVS/FFat，用户配置和素材保留。
- 应用镜像必须小于 3 MiB；发布前用 `image_info` 检查镜像头。
- 下载过程需要 HTTPS 证书校验、分块写入和低优先级执行，避免阻塞显示与手势；断电时旧槽仍可启动。
- OTA 指令的风险高于请求页，建议至少限制下载地址域名或校验 SHA-256；是否加入自动回滚（新固件联网自检失败回退旧槽）后续再定。
