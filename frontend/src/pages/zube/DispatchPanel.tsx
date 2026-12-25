import { useEffect, useState } from "react";
import { Send, Trash2 } from "lucide-react";
import { zubeRequest, type DispatchFormInput, type ZubeDevice } from "../../zubeApi";
import { buildDispatchRequest } from "../../zubeDispatch";

export function createDefaultDispatch(nextRev: number, prefill?: Partial<DispatchFormInput>): DispatchFormInput {
  return {
    targetText: prefill?.targetText ?? "",
    tag: prefill?.tag ?? String((nextRev % 255) + 1),
    name: prefill?.name ?? "",
    kind: prefill?.kind ?? 1,
    url: prefill?.url ?? "",
    refreshMin: prefill?.refreshMin ?? "5",
    imageLimit: prefill?.imageLimit ?? "1",
    rev: prefill?.rev ?? "",
    mode: prefill?.mode ?? "add",
    rawJson: prefill?.rawJson ?? JSON.stringify({
      type: "add_request_page",
      tag: 1,
      name: "请求",
      enabled: true,
      request: { kind: 1, url: "https://example.com/api/zube/board", method: 0, contentType: "", headers: "", body: "", refreshMin: 5, imageLimit: 1 },
    }, null, 2),
  };
}

export function DispatchPanel({
  nextRev,
  devices,
  prefill,
  prefillKey,
  onDispatched,
  onNotify,
}: {
  nextRev: number;
  devices: ZubeDevice[];
  prefill?: Partial<DispatchFormInput>;
  prefillKey?: string | number;
  onDispatched: () => void;
  onNotify: (text: string, isError?: boolean) => void;
}) {
  const [form, setForm] = useState<DispatchFormInput>(() => createDefaultDispatch(nextRev, prefill));
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (prefill) {
      setForm((prev) => ({ ...prev, ...prefill, rev: prefill.rev ?? "" }));
    }
    // prefillKey 变化代表外部显式请求打开一次新下发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefillKey]);

  function set<K extends keyof DispatchFormInput>(key: K, value: DispatchFormInput[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    try {
      const { payload, summary } = buildDispatchRequest(form);
      const result = await zubeRequest<{ created: Array<{ rev: number }> }>("/admin/commands", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const revs = result.created.map((item) => item.rev).join(", ");
      onNotify(`已写入下发队列：${summary}（rev=${revs}）。设备下次轮询或手动触发轮询时生效。`);
      setForm((prev) => ({ ...prev, rev: "" }));
      onDispatched();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "下发失败", true);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className="zube-panel zube-dispatch-form" onSubmit={handleSubmit}>
      <div className="zube-panel-head">
        <div>
          <h2>远程指令下发</h2>
          <p>写入 commands.json，设备下次轮询时拉取。留空目标设备表示广播；rev 留空自动递增。</p>
        </div>
        <div className="zube-segment">
          {(["add", "delete", "raw"] as const).map((mode) => (
            <button
              type="button"
              key={mode}
              className={form.mode === mode ? "active" : ""}
              onClick={() => set("mode", mode)}
            >
              {mode === "add" ? "添加/更新页面" : mode === "delete" ? "删除远程页" : "原始 JSON"}
            </button>
          ))}
        </div>
      </div>

      <div className="zube-field-grid">
        <label className="zube-field span-2">
          <span>目标设备（留空 = 全部设备广播；多台用逗号或空格分隔）</span>
          <input
            value={form.targetText}
            onChange={(e) => set("targetText", e.target.value)}
            placeholder="zube-1c29043a8c64, zube-..."
            list="zube-known-devices"
          />
          <datalist id="zube-known-devices">
            {devices.map((d) => <option key={d.device_id} value={d.device_id}>{d.name}</option>)}
          </datalist>
        </label>
        <label className="zube-field">
          <span>rev（留空自动，当前建议 ≥ {nextRev}）</span>
          <input value={form.rev} onChange={(e) => set("rev", e.target.value)} placeholder="自动" inputMode="numeric" />
        </label>
      </div>

      {devices.length > 0 && (
        <div className="zube-chip-row">
          <span className="zube-muted-small">快捷选择：</span>
          {devices.map((d) => (
            <button
              type="button"
              key={d.device_id}
              className="zube-chip"
              onClick={() => {
                const current = form.targetText.split(/[\s,，;；]+/).filter(Boolean);
                const next = current.includes(d.device_id)
                  ? current.filter((v) => v !== d.device_id)
                  : [...current, d.device_id];
                set("targetText", next.join(", "));
              }}
            >
              {d.name}（{d.device_id.slice(-4)}）
            </button>
          ))}
          <button type="button" className="zube-chip" onClick={() => set("targetText", "")}>全部广播</button>
        </div>
      )}

      {form.mode === "raw" ? (
        <label className="zube-field">
          <span>原始指令 JSON（单条对象或 1–40 条数组，服务端自动校验并按每 2 条拆批）</span>
          <textarea rows={8} value={form.rawJson} onChange={(e) => set("rawJson", e.target.value)} spellCheck={false} />
        </label>
      ) : (
        <div className="zube-field-grid cols-4">
          <label className="zube-field">
            <span>tag（1–255）</span>
            <input value={form.tag} onChange={(e) => set("tag", e.target.value)} inputMode="numeric" />
          </label>
          {form.mode === "add" && (
            <>
              <label className="zube-field">
                <span>页面名称（≤23 字节）</span>
                <input value={form.name} onChange={(e) => set("name", e.target.value)} placeholder="例如：留言板" />
              </label>
              <label className="zube-field">
                <span>响应类型 kind</span>
                <select value={form.kind} onChange={(e) => set("kind", Number(e.target.value) as 0 | 1)}>
                  <option value={1}>1 · 图片 / 240×240 PNG</option>
                  <option value={0}>0 · 文字 JSON (message)</option>
                </select>
              </label>
              <label className="zube-field">
                <span>刷新间隔（分钟 1–1440）</span>
                <input value={form.refreshMin} onChange={(e) => set("refreshMin", e.target.value)} inputMode="numeric" />
              </label>
              <label className="zube-field span-2">
                <span>请求 URL（可填本服务接口或任意外部链接，少于 320 字节）</span>
                <input value={form.url} onChange={(e) => set("url", e.target.value)} placeholder="https://..." />
              </label>
              <label className="zube-field">
                <span>图片缓存数 imageLimit（1–10）</span>
                <input value={form.imageLimit} onChange={(e) => set("imageLimit", e.target.value)} inputMode="numeric" />
              </label>
            </>
          )}
        </div>
      )}

      <div className="zube-actions">
        <button type="submit" className="primary-button zube-auto-width" disabled={submitting}>
          {form.mode === "delete" ? <Trash2 size={16} /> : <Send size={16} />}
          {submitting ? "正在下发…" : "写入下发队列"}
        </button>
        <span className="zube-muted-small">设备轮询周期默认 10 分钟，下发后不会打断屏幕当前显示，只新增/更新远程页。</span>
      </div>
    </form>
  );
}
