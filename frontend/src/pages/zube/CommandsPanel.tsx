import { Trash2 } from "lucide-react";
import { zubeRequest, type CommandEntry, type ZubeDevice } from "../../zubeApi";

function matchesDevice(entry: CommandEntry, deviceId: string): boolean {
  if (entry.device_id === undefined || entry.device_id === null) return true;
  if (typeof entry.device_id === "string") return entry.device_id === deviceId;
  if (Array.isArray(entry.device_id)) return entry.device_id.includes(deviceId);
  return false;
}

export function batchStatusLabel(entry: CommandEntry, devices: ZubeDevice[]): string {
  if (!devices.length) return "无设备上报";
  const targeted = devices.filter((d) => matchesDevice(entry, d.device_id));
  if (!targeted.length) return "目标设备未上线";
  const pending = targeted.filter((d) => d.rev < entry.rev);
  if (pending.length === targeted.length) return "待设备轮询";
  const failed = targeted.filter((d) => d.rev >= entry.rev && d.last_command?.rev === entry.rev && d.last_command?.ok === false);
  if (failed.length) return `部分/全部执行失败`;
  return "已下发处理";
}

export function CommandsPanel({
  entries,
  devices,
  onRefresh,
  onNotify,
}: {
  entries: CommandEntry[];
  devices: ZubeDevice[];
  onRefresh: () => void;
  onNotify: (text: string, isError?: boolean) => void;
}) {
  async function removeRev(rev: number) {
    if (!window.confirm(`从 commands.json 中移除 rev=${rev} 的批次？已执行过的设备不会回滚。`)) return;
    try {
      await zubeRequest(`/admin/commands/${rev}`, { method: "DELETE" });
      onNotify(`已删除 rev=${rev} 的批次`);
      onRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "删除失败", true);
    }
  }

  const sorted = [...entries].sort((a, b) => (b.rev || 0) - (a.rev || 0));

  return (
    <div className="zube-panel">
      <div className="zube-panel-head">
        <div>
          <h2>指令队列（commands.json）</h2>
          <p>服务端每次下发按 rev 递增选最小未处理批次。删除批次只清理服务端队列，不会撤回设备已执行的修改。</p>
        </div>
      </div>
      <div className="zube-table-scroll">
        <table className="zube-table">
          <thead>
            <tr><th>rev</th><th>目标设备</th><th>指令内容</th><th>队列状态</th><th>操作</th></tr>
          </thead>
          <tbody>
            {sorted.length === 0 && (
              <tr><td colSpan={5} className="zube-muted-small">队列为空，暂无下发批次</td></tr>
            )}
            {sorted.map((entry) => {
              const cmds = entry.commands || (entry.command ? [entry.command] : []);
              const targets = entry.device_id === undefined || entry.device_id === null
                ? "全部广播"
                : Array.isArray(entry.device_id)
                  ? entry.device_id.join(", ")
                  : String(entry.device_id);
              return (
                <tr key={entry.rev}>
                  <td><code>{entry.rev}</code></td>
                  <td className="zube-break-all">{targets}</td>
                  <td>
                    <ul className="zube-cmd-list">
                      {cmds.map((cmd, idx) => (
                        <li key={idx}>
                          {cmd.type === "delete_request_page" ? (
                            <span>删除远程页 tag={cmd.tag}</span>
                          ) : (
                            <span>
                              {cmd.tag !== undefined ? `[tag=${cmd.tag}]` : ""} {cmd.name || "请求"}（kind={cmd.request?.kind}，{cmd.request?.refreshMin}分钟）<br />
                              <code className="zube-url-inline">{cmd.request?.url}</code>
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </td>
                  <td><span className="zube-badge">{batchStatusLabel(entry, devices)}</span></td>
                  <td>
                    <button type="button" className="quiet-button icon-only danger-text" onClick={() => removeRev(entry.rev)} aria-label={`删除 rev ${entry.rev}`}>
                      <Trash2 size={15} />
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
