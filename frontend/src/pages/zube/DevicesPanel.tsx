import { useState } from "react";
import { ChevronDown, ChevronRight, Radio, Send } from "lucide-react";
import { formatDuration, formatRelativeAge, type DispatchFormInput, type ZubeDevice } from "../../zubeApi";

export function DevicesPanel({
  devices,
  onPrefillDispatch,
}: {
  devices: ZubeDevice[];
  onPrefillDispatch: (prefill: Partial<DispatchFormInput>) => void;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const onlineCount = devices.filter((d) => d.online).length;

  return (
    <div>
      <div className="zube-toolbar">
        <div>
          <h2>已上报设备（{onlineCount} 在线 / {devices.length} 总数）</h2>
          <p className="zube-muted-small">15 分钟内有心跳或上报视为在线。页面信息来自设备最近一次完整上报，心跳不会清空它。</p>
        </div>
      </div>

      {devices.length === 0 ? (
        <div className="zube-empty">
          <Radio size={32} />
          <p>还没有设备上报过状态。确认设备已联网且服务端地址指向本服务后，这里会自动出现设备卡片。</p>
        </div>
      ) : (
        <div className="zube-device-list">
          {devices.map((device) => {
            const isOpen = !!expanded[device.device_id];
            const remotePages = device.remote.pages ?? 0;
            const maxRemote = device.remote.max_pages || 6;
            const totalPages = device.remote.total_pages || device.pages.length;
            const maxTotal = device.remote.max_total_pages || 12;
            const command = device.last_command;
            return (
              <div className="zube-panel zube-device-card" key={device.device_id}>
                <div className="zube-device-head">
                  <div className="zube-device-title">
                    <span className={`zube-dot ${device.online ? "online" : "offline"}`} />
                    <h3>{device.name}</h3>
                    <code>{device.device_id}</code>
                    {device.fw && <span className="zube-badge">fw {device.fw}</span>}
                  </div>
                  <div className="zube-actions wrap">
                    <button
                      type="button"
                      className="quiet-button"
                      onClick={() => onPrefillDispatch({ targetText: device.device_id, tag: String(Math.min(255, (device.rev % 200) + 1)), mode: "add" })}
                    >
                      <Send size={14} /> 下发到此设备
                    </button>
                    <button
                      type="button"
                      className="quiet-button"
                      onClick={() => setExpanded((prev) => ({ ...prev, [device.device_id]: !prev[device.device_id] }))}
                    >
                      {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {isOpen ? "收起详情" : "页面与详情"}
                    </button>
                  </div>
                </div>

                <div className="zube-stat-grid">
                  <div><span>最后在线</span><strong>{formatRelativeAge(device.age_seconds)}</strong></div>
                  <div><span>IP / Wi-Fi</span><strong>{device.wifi.ip || device.source_ip || "—"}</strong><small>{device.wifi.ssid ? `${device.wifi.ssid} · ${device.wifi.rssi ?? "—"}dBm` : ""}</small></div>
                  <div><span>已处理 rev</span><strong>{device.rev}</strong></div>
                  <div><span>远程页容量</span><strong>{remotePages} / {maxRemote}</strong><small>总页数 {totalPages} / {maxTotal}{device.remote.can_add === false ? ` · 已满(${device.remote.full_reason || "full"})` : ""}</small></div>
                  <div><span>运行时长</span><strong>{formatDuration(device.uptime)}</strong></div>
                  <div>
                    <span>最近指令结果</span>
                    <strong className={command && command.ok === false ? "zube-error-text" : ""}>
                      {command ? `${command.ok === false ? "失败" : command.ok === true ? "成功" : "未知"} (rev ${command.rev ?? "—"})` : "无"}
                    </strong>
                    {command?.error && <small className="zube-error-text">{command.error}</small>}
                  </div>
                </div>

                {isOpen && (
                  <div className="zube-device-detail">
                    <table className="zube-table">
                      <thead>
                        <tr><th>序号</th><th>类型</th><th>名称</th><th>tag</th><th>启用</th><th>URL / 运行状态</th></tr>
                      </thead>
                      <tbody>
                        {device.pages.length === 0 && (
                          <tr><td colSpan={6} className="zube-muted-small">暂无完整上报页面快照（设备下一次完整上报后会显示）</td></tr>
                        )}
                        {device.pages.map((page, idx) => {
                          const rt = page.runtime || {};
                          const rtText = rt.httpCode ? `HTTP ${rt.httpCode}${rt.stale ? " · 过期" : ""}${rt.error ? ` · ${rt.error}` : ""}` : "";
                          return (
                            <tr key={`${page.id}-${idx}`}>
                              <td>{page.id ?? idx}{device.display.active === page.id ? " · 当前" : ""}</td>
                              <td>{page.type}</td>
                              <td>{page.name}</td>
                              <td>{page.tag ?? 0}</td>
                              <td>{page.enabled ? "是" : "否"}</td>
                              <td className="zube-break-all">
                                {page.url && <div>{page.url}</div>}
                                {rtText && <div className="zube-muted-small">{rtText}</div>}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    {device.sys.heap !== undefined && (
                      <p className="zube-muted-small">剩余内存 heap: {device.sys.heap} · psram: {device.sys.psram} · IMU: {device.sys.imu ? "正常" : "异常"} · 存储: {device.sys.storage ? "正常" : "异常"}</p>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
