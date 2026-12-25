import { useEffect, useState } from "react";
import { Copy, ExternalLink, Image as ImageIcon, Pencil, Plus, Send, Trash2, X } from "lucide-react";
import {
  defaultFeedDraft,
  feedDeviceUrl,
  feedPreviewUrl,
  zubeRequest,
  type DispatchFormInput,
  type ZubeFeed,
} from "../../zubeApi";

type FeedDraft = Omit<ZubeFeed, "slug" | "version"> & { slug?: string };

function draftFromFeed(feed: ZubeFeed): FeedDraft {
  return JSON.parse(JSON.stringify(feed)) as FeedDraft;
}

function FeedEditorModal({
  initial,
  isNew,
  onClose,
  onSaved,
  onNotify,
}: {
  initial: FeedDraft;
  isNew: boolean;
  onClose: () => void;
  onSaved: (feed: ZubeFeed, push: boolean) => void;
  onNotify: (text: string, isError?: boolean) => void;
}) {
  const [draft, setDraft] = useState<FeedDraft>(initial);
  const [previewUrl, setPreviewUrl] = useState<string>("");
  const [previewText, setPreviewText] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [pushAfterSave, setPushAfterSave] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(async () => {
      setPreviewBusy(true);
      setPreviewError(null);
      try {
        const response = await fetch("/api/zube/admin/feeds/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(draft),
        });
        if (cancelled) return;
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          setPreviewError(typeof data?.detail === "string" ? data.detail : `预览失败（${response.status}）`);
          setPreviewUrl("");
          return;
        }
        const contentType = response.headers.get("Content-Type") || "";
        if (contentType.includes("json")) {
          const json = await response.json();
          setPreviewText(JSON.stringify(json, null, 2));
          setPreviewUrl("");
        } else {
          const blob = await response.blob();
          setPreviewText(null);
          setPreviewUrl((old) => {
            if (old.startsWith("blob:")) URL.revokeObjectURL(old);
            return URL.createObjectURL(blob);
          });
        }
      } catch {
        if (!cancelled) setPreviewError("预览请求网络失败");
      } finally {
        if (!cancelled) setPreviewBusy(false);
      }
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [draft]);

  function setSource<K extends keyof ZubeFeed["source"]>(key: K, value: ZubeFeed["source"][K]) {
    setDraft((prev) => ({ ...prev, source: { ...prev.source, [key]: value } }));
  }

  function setRender<K extends keyof ZubeFeed["render"]>(key: K, value: ZubeFeed["render"][K]) {
    setDraft((prev) => ({ ...prev, render: { ...prev.render, [key]: value } }));
  }

  async function save() {
    setSaving(true);
    try {
      const result = isNew
        ? await zubeRequest<{ feed: ZubeFeed }>("/admin/feeds", { method: "POST", body: JSON.stringify(draft) })
        : await zubeRequest<{ feed: ZubeFeed }>(`/admin/feeds/${encodeURIComponent(draft.slug || "")}`, {
            method: "PUT",
            body: JSON.stringify(draft),
          });
      onSaved(result.feed, pushAfterSave);
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "保存失败", true);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="zube-modal-backdrop" onClick={onClose}>
      <div className="zube-modal" onClick={(e) => e.stopPropagation()}>
        <div className="zube-panel-head">
          <div>
            <h2>{isNew ? "新建内容接口" : `编辑内容源 · ${draft.slug}`}</h2>
            <p>保存后立即生成标准接口。右侧实时预览实际返回给访问者的 240×240 图片或 JSON。</p>
          </div>
          <button type="button" className="quiet-button icon-only" onClick={onClose} aria-label="关闭">
            <X size={18} />
          </button>
        </div>

        <div className="zube-editor-layout">
          <div className="zube-editor-form">
            <div className="zube-field-grid">
              <label className="zube-field">
                <span>内容源名称（给自己看的备注）</span>
                <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="例如：今日提醒" />
              </label>
              <label className="zube-field">
                <span>接口路径标识 slug（留空自动生成）</span>
                <input
                  value={draft.slug || ""}
                  disabled={!isNew}
                  onChange={(e) => setDraft({ ...draft, slug: e.target.value })}
                  placeholder="f-xxxxxx"
                />
              </label>
              <label className="zube-field">
                <span>输出格式</span>
                <select
                  value={draft.output}
                  disabled={draft.source.kind === "http_image"}
                  onChange={(e) => setDraft({ ...draft, output: e.target.value as "image" | "text" })}
                >
                  <option value="image">240×240 PNG 图片（推荐，画成图）</option>
                  <option value="text">文字 JSON {"{\"message\":...}"}</option>
                </select>
              </label>
              <label className="zube-field">
                <span>默认建议 tag（仅做下发预填参考）</span>
                <input type="number" min={1} max={255} value={draft.tag} onChange={(e) => setDraft({ ...draft, tag: Number(e.target.value) })} />
              </label>
            </div>

            <div className="zube-segment wrap">
              {(
                [
                  ["static", "手动填文字"],
                  ["http_json", "拉取链接 / JSON"],
                  ["http_image", "外部图片链接"],
                ] as const
              ).map(([key, label]) => (
                <button
                  type="button"
                  key={key}
                  className={draft.source.kind === key ? "active" : ""}
                  onClick={() => setSource("kind", key)}
                >
                  {label}
                </button>
              ))}
            </div>

            {draft.source.kind === "static" ? (
              <label className="zube-field">
                <span>文字内容（支持换行，输入什么就排成一张 240×240 图）</span>
                <textarea
                  rows={6}
                  value={draft.source.text}
                  onChange={(e) => setSource("text", e.target.value)}
                  placeholder={"多喝水\n早点睡"}
                />
              </label>
            ) : (
              <>
                <div className="zube-field-grid">
                  <label className="zube-field span-2">
                    <span>链接 URL（http:// 或 https://）</span>
                    <input value={draft.source.url} onChange={(e) => setSource("url", e.target.value)} placeholder="https://example.com/api" />
                  </label>
                  <label className="zube-field">
                    <span>请求方法</span>
                    <select value={draft.source.method} onChange={(e) => setSource("method", e.target.value)}>
                      <option value="GET">GET</option>
                      <option value="POST">POST</option>
                    </select>
                  </label>
                  <label className="zube-field">
                    <span>抓取结果缓存秒数（0–3600）</span>
                    <input
                      type="number"
                      min={0}
                      max={3600}
                      value={draft.source.cacheSeconds}
                      onChange={(e) => setSource("cacheSeconds", Number(e.target.value))}
                    />
                  </label>
                  {draft.source.kind === "http_json" ? (
                    <label className="zube-field span-2">
                      <span>{"JSON 提取路径（如 data.title；或模板 “{{data.name}}” ；留空自动）"}</span>
                      <input value={draft.source.jsonPath} onChange={(e) => setSource("jsonPath", e.target.value)} placeholder="data.items.0.title" />
                    </label>
                  ) : (
                    <label className="zube-field span-2">
                      <span>底部水印文字（可选）</span>
                      <input value={draft.source.watermark} onChange={(e) => setSource("watermark", e.target.value)} placeholder="如：客厅摄像头" />
                    </label>
                  )}
                </div>
                <details className="zube-details">
                  <summary>高级：自定义请求头与 POST Body</summary>
                  <label className="zube-field">
                    <span>请求头（每行 Name: Value）</span>
                    <textarea rows={3} value={draft.source.headers} onChange={(e) => setSource("headers", e.target.value)} />
                  </label>
                  <label className="zube-field">
                    <span>POST 请求体</span>
                    <textarea rows={3} value={draft.source.body} onChange={(e) => setSource("body", e.target.value)} />
                  </label>
                </details>
              </>
            )}

            {draft.output === "image" && (
              <details className="zube-details" open={draft.source.kind === "static"}>
                <summary>图片样式（模板、标题、字号、配色、对齐）</summary>
                <div className="zube-field-grid cols-3">
                  <label className="zube-field">
                    <span>模板</span>
                    <select value={draft.render.template} onChange={(e) => setRender("template", e.target.value)}>
                      <option value="card">卡片（带标题栏）</option>
                      <option value="poster">海报（全屏大字）</option>
                    </select>
                  </label>
                  <label className="zube-field">
                    <span>图片标题（卡片模式）</span>
                    <input value={draft.render.title} onChange={(e) => setRender("title", e.target.value)} />
                  </label>
                  <label className="zube-field">
                    <span>正文字号（14–48）</span>
                    <input type="number" min={14} max={48} value={draft.render.fontSize} onChange={(e) => setRender("fontSize", Number(e.target.value))} />
                  </label>
                  <label className="zube-field">
                    <span>背景色</span>
                    <div className="zube-color-field">
                      <input type="color" value={draft.render.bgColor} onChange={(e) => setRender("bgColor", e.target.value)} />
                      <input value={draft.render.bgColor} onChange={(e) => setRender("bgColor", e.target.value)} />
                    </div>
                  </label>
                  <label className="zube-field">
                    <span>文字颜色</span>
                    <div className="zube-color-field">
                      <input type="color" value={draft.render.fgColor} onChange={(e) => setRender("fgColor", e.target.value)} />
                      <input value={draft.render.fgColor} onChange={(e) => setRender("fgColor", e.target.value)} />
                    </div>
                  </label>
                  <label className="zube-field">
                    <span>强调色</span>
                    <div className="zube-color-field">
                      <input type="color" value={draft.render.accentColor} onChange={(e) => setRender("accentColor", e.target.value)} />
                      <input value={draft.render.accentColor} onChange={(e) => setRender("accentColor", e.target.value)} />
                    </div>
                  </label>
                  <label className="zube-field">
                    <span>对齐方式</span>
                    <select value={draft.render.align} onChange={(e) => setRender("align", e.target.value)}>
                      <option value="left">左对齐</option>
                      <option value="center">居中</option>
                      <option value="right">右对齐</option>
                    </select>
                  </label>
                </div>
              </details>
            )}
          </div>

          <div className="zube-preview-pane">
            <p className="zube-preview-label">实时预览（240×240）{previewBusy ? " · 渲染中…" : ""}</p>
            <div className="zube-screen-frame">
              {previewError ? (
                <div className="zube-preview-error">{previewError}</div>
              ) : previewUrl ? (
                <img src={previewUrl} alt="内容预览" width={240} height={240} />
              ) : previewText !== null ? (
                <pre className="zube-json-preview">{previewText}</pre>
              ) : (
                <span className="zube-muted-small">等待输入内容…</span>
              )}
            </div>
            <div className="zube-checkbox-row">
              <label>
                <input type="checkbox" checked={pushAfterSave} onChange={(e) => setPushAfterSave(e.target.checked)} />
                保存后去下发面板（预填 URL）
              </label>
            </div>
            <button type="button" className="primary-button" disabled={saving} onClick={save}>
              {saving ? "保存中…" : isNew ? "保存并生成接口" : "保存修改"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export function FeedsPanel({
  feeds,
  onRefresh,
  onNotify,
  onPrefillDispatch,
}: {
  feeds: ZubeFeed[];
  onRefresh: () => void;
  onNotify: (text: string, isError?: boolean) => void;
  onPrefillDispatch: (prefill: Partial<DispatchFormInput>) => void;
}) {
  const [editing, setEditing] = useState<{ draft: FeedDraft; isNew: boolean } | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    setTick(Date.now());
  }, [feeds]);

  async function copyText(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      onNotify("已复制到剪贴板");
    } catch {
      onNotify(`复制失败，请手动复制：${text}`, true);
    }
  }

  async function removeFeed(feed: ZubeFeed) {
    if (!window.confirm(`确定删除内容源「${feed.title}」吗？删除后接口 /api/zube/feed/${feed.slug} 将返回 404（不会自动删除设备上已添加的页面）。`)) return;
    try {
      await zubeRequest(`/admin/feeds/${encodeURIComponent(feed.slug)}`, { method: "DELETE" });
      onNotify(`已删除内容源「${feed.title}」`);
      onRefresh();
    } catch (error) {
      onNotify(error instanceof Error ? error.message : "删除失败", true);
    }
  }

  return (
    <div>
      <div className="zube-toolbar">
        <div>
          <h2>内容源接口（Feeds）</h2>
          <p className="zube-muted-small">每个内容源就是一个独立接口：输入文字或链接，都能变成一张 240×240 图片（或 message JSON）。接口生成和下发互不强绑。</p>
        </div>
        <button
          type="button"
          className="primary-button zube-auto-width"
          onClick={() => {
            const draft = defaultFeedDraft();
            draft.render.title = "提醒";
            draft.source.text = "在这里输入内容";
            setEditing({ draft, isNew: true });
          }}
        >
          <Plus size={16} /> 新建内容源
        </button>
      </div>

      {feeds.length === 0 ? (
        <div className="zube-empty">
          <ImageIcon size={32} />
          <p>还没有内容源。点击右上角「新建内容源」，随手输入几个字就能生成一个 240×240 图片接口。</p>
        </div>
      ) : (
        <div className="zube-feed-grid">
          {feeds.map((feed) => {
            const url = feedDeviceUrl(feed.slug);
            const isImage = feed.output === "image" || feed.source.kind === "http_image";
            return (
              <div className="zube-panel zube-feed-card" key={feed.slug}>
                <div className="zube-feed-card-head">
                  <strong>{feed.title}</strong>
                  <span className="zube-badge">{feed.source.kind === "static" ? "手动文字" : feed.source.kind === "http_json" ? "链接抓取" : "外部图片"} · {isImage ? "PNG" : "JSON"}</span>
                </div>
                <div className="zube-feed-preview">
                  {isImage ? (
                    <img src={`${feedPreviewUrl(feed.slug, feed.version)}&now=${tick}`} alt={feed.title} width={240} height={240} loading="lazy" />
                  ) : (
                    <div className="zube-text-tile">{feed.source.kind === "static" ? feed.source.text : feed.source.jsonPath || feed.source.url}</div>
                  )}
                </div>
                <div className="zube-url-row">
                  <code title={url}>{url}</code>
                  <button type="button" className="quiet-button icon-only" onClick={() => copyText(url)} title="复制接口 URL" aria-label="复制接口 URL">
                    <Copy size={15} />
                  </button>
                  <a className="quiet-button icon-only inline-flex-center" href={`/api/zube/feed/${encodeURIComponent(feed.slug)}`} target="_blank" rel="noreferrer" title="打开接口" aria-label="打开接口">
                    <ExternalLink size={15} />
                  </a>
                </div>
                <div className="zube-actions wrap">
                  <button
                    type="button"
                    className="quiet-button"
                    onClick={() =>
                      onPrefillDispatch({
                        url,
                        kind: isImage ? 1 : 0,
                        name: feed.title,
                        tag: String(feed.tag),
                        imageLimit: isImage ? "1" : "10",
                        mode: "add",
                      })
                    }
                  >
                    <Send size={14} /> 去下发
                  </button>
                  <button type="button" className="quiet-button" onClick={() => setEditing({ draft: draftFromFeed(feed), isNew: false })}>
                    <Pencil size={14} /> 编辑
                  </button>
                  <button type="button" className="quiet-button danger-text" onClick={() => removeFeed(feed)}>
                    <Trash2 size={14} /> 删除
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {editing && (
        <FeedEditorModal
          initial={editing.draft}
          isNew={editing.isNew}
          onClose={() => setEditing(null)}
          onNotify={onNotify}
          onSaved={(feed, push) => {
            setEditing(null);
            onNotify(`接口已就绪：${feedDeviceUrl(feed.slug)}`);
            onRefresh();
            if (push) {
              onPrefillDispatch({
                url: feedDeviceUrl(feed.slug),
                kind: feed.output === "image" || feed.source.kind === "http_image" ? 1 : 0,
                name: feed.render.title || feed.title,
                tag: String(feed.tag),
                imageLimit: feed.output === "image" ? "1" : "10",
                mode: "add",
              });
            }
          }}
        />
      )}
    </div>
  );
}
