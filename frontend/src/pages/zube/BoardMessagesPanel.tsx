import { useState } from "react";
import { Copy, Plus, Save, Send, Trash2 } from "lucide-react";
import { zubeRequest, type BoardData, type DispatchFormInput } from "../../zubeApi";

export function BoardMessagesPanel({
  board,
  messages,
  onRefresh,
  onNotify,
  onPrefillDispatch,
}: {
  board: BoardData;
  messages: Record<string, string>;
  onRefresh: () => void;
  onNotify: (text: string, isError?: boolean) => void;
  onPrefillDispatch: (prefill: Partial<DispatchFormInput>) => void;
}) {
  const [draft, setDraft] = useState<BoardData>({ title: board.title, messages: [...board.messages] });
  const [savingBoard, setSavingBoard] = useState(false);
  const [boardTick, setBoardTick] = useState(() => Date.now());
  const [newKey, setNewKey] = useState("");
  const [newText, setNewText] = useState("");

  async function saveBoard() {
    setSavingBoard(true);
    try {
      const result = await zubeRequest<{ board: BoardData }>("/admin/board", {
        method: "PUT",
        body: JSON.stringify(draft),
      });
      setDraft(result.board);
      setBoardTick(Date.now());
      onNotify("留言板已保存，图片缓存已刷新，设备下次拉取立即生效");
      onRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "保存留言板失败", true);
    } finally {
      setSavingBoard(false);
    }
  }

  async function saveMessage(key: string, text: string) {
    try {
      await zubeRequest(`/admin/messages/${encodeURIComponent(key)}`, {
        method: "PUT",
        body: JSON.stringify({ text }),
      });
      onNotify(`文案 ${key} 已保存`);
      onRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "保存文案失败", true);
    }
  }

  async function removeMessage(key: string) {
    if (!window.confirm(`确定删除文案编号 ${key} 吗？删除后设备请求该编号会收到 404。`)) return;
    try {
      await zubeRequest(`/admin/messages/${encodeURIComponent(key)}`, { method: "DELETE" });
      onNotify(`文案 ${key} 已删除`);
      onRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "删除文案失败", true);
    }
  }

  function boardUrl(): string {
    return `${window.location.origin}/api/zube/board`;
  }

  return (
    <div className="zube-stack">
      <div className="zube-panel">
        <div className="zube-panel-head">
          <div>
            <h2>留言板（board.json）</h2>
            <p>保存后服务端立即清除旧图缓存，对应接口 /api/zube/board 直接输出 240×240 PNG。</p>
          </div>
        </div>
        <div className="zube-board-layout">
          <div>
            <label className="zube-field">
              <span>标题</span>
              <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} />
            </label>
            <div className="zube-message-list">
              {draft.messages.map((msg, index) => (
                <div className="zube-message-item" key={index}>
                  <textarea
                    rows={2}
                    value={msg}
                    onChange={(e) => {
                      const next = [...draft.messages];
                      next[index] = e.target.value;
                      setDraft({ ...draft, messages: next });
                    }}
                  />
                  <button
                    type="button"
                    className="quiet-button icon-only danger-text"
                    aria-label={`删除第 ${index + 1} 条留言`}
                    onClick={() => setDraft({ ...draft, messages: draft.messages.filter((_, i) => i !== index) })}
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              ))}
            </div>
            <div className="zube-actions wrap">
              <button type="button" className="quiet-button" onClick={() => setDraft({ ...draft, messages: [...draft.messages, ""] })}>
                <Plus size={15} /> 添加一条留言
              </button>
              <button type="button" className="primary-button zube-auto-width" disabled={savingBoard} onClick={saveBoard}>
                <Save size={15} /> {savingBoard ? "保存中…" : "保存留言板"}
              </button>
              <button
                type="button"
                className="quiet-button"
                onClick={() =>
                  onPrefillDispatch({ url: boardUrl(), kind: 1, name: "留言板", refreshMin: "5", imageLimit: "1", mode: "add" })
                }
              >
                <Send size={15} /> 下发留言板到设备
              </button>
            </div>
          </div>
          <div className="zube-preview-pane">
            <p className="zube-preview-label">240×240 实时接口出图</p>
            <div className="zube-screen-frame">
              <img src={`/api/zube/board?preview=${boardTick}`} alt="留言板预览" width={240} height={240} />
            </div>
            <p className="zube-muted-small">注：预览显示的是服务端已保存的最新内容。</p>
          </div>
        </div>
      </div>

      <div className="zube-panel">
        <div className="zube-panel-head">
          <div>
            <h2>编号文案表（messages.json → /api/zube/message/编号）</h2>
            <p>每个编号对应一个固定文字接口，设备按 kind=0 文字 JSON 拉取。保存即生效。</p>
          </div>
        </div>
        <div className="zube-field-grid">
          <label className="zube-field">
            <span>新编号（如 0001、hello，不能含斜杠）</span>
            <input value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="0001" />
          </label>
          <label className="zube-field">
            <span>文字内容</span>
            <input value={newText} onChange={(e) => setNewText(e.target.value)} placeholder="你好，Zube！" />
          </label>
        </div>
        <div className="zube-actions">
          <button
            type="button"
            className="primary-button zube-auto-width"
            onClick={() => {
              const key = newKey.trim();
              if (!key) {
                onNotify("请填写文案编号", true);
                return;
              }
              saveMessage(key, newText).then(() => {
                setNewKey("");
                setNewText("");
              });
            }}
          >
            <Plus size={15} /> 新增文案
          </button>
        </div>

        <div className="zube-table-scroll">
          <table className="zube-table">
            <thead>
              <tr><th>编号</th><th>文字内容</th><th>接口 URL</th><th>操作</th></tr>
            </thead>
            <tbody>
              {Object.keys(messages).length === 0 && (
                <tr><td colSpan={4} className="zube-muted-small">文案表为空</td></tr>
              )}
              {Object.entries(messages).map(([key, value]) => (
                <tr key={key}>
                  <td><code>{key}</code></td>
                  <td>
                    <textarea
                      rows={2}
                      defaultValue={value}
                      onBlur={(e) => {
                        if (e.target.value !== value) saveMessage(key, e.target.value);
                      }}
                    />
                  </td>
                  <td>
                    <code className="zube-url-inline">{window.location.origin}/api/zube/message/{encodeURIComponent(key)}</code>
                  </td>
                  <td>
                    <div className="zube-actions">
                      <button
                        type="button"
                        className="quiet-button icon-only"
                        title="复制 URL"
                        onClick={() => {
                          navigator.clipboard.writeText(`${window.location.origin}/api/zube/message/${encodeURIComponent(key)}`);
                          onNotify("已复制接口 URL");
                        }}
                      >
                        <Copy size={14} />
                      </button>
                      <button
                        type="button"
                        className="quiet-button icon-only"
                        title="下发为文字页"
                        onClick={() =>
                          onPrefillDispatch({
                            url: `${window.location.origin}/api/zube/message/${encodeURIComponent(key)}`,
                            kind: 0,
                            name: `消息${key}`.slice(0, 12),
                            refreshMin: "5",
                            imageLimit: "10",
                            mode: "add",
                          })
                        }
                      >
                        <Send size={14} />
                      </button>
                      <button type="button" className="quiet-button icon-only danger-text" title="删除" onClick={() => removeMessage(key)}>
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
