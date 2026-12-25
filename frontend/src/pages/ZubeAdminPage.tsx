import { useCallback, useEffect, useState } from "react";
import { Cpu, Layers, MessageSquare, Monitor, RefreshCw, Terminal } from "lucide-react";
import { zubeRequest, type DispatchFormInput, type ZubeOverview } from "../zubeApi";
import { DevicesPanel } from "./zube/DevicesPanel";
import { FeedsPanel } from "./zube/FeedsPanel";
import { BoardMessagesPanel } from "./zube/BoardMessagesPanel";
import { CommandsPanel } from "./zube/CommandsPanel";
import { DispatchPanel } from "./zube/DispatchPanel";

type TabKey = "devices" | "feeds" | "board" | "commands";

export function ZubeAdminPage() {
  const [tab, setTab] = useState<TabKey>("devices");
  const [data, setData] = useState<ZubeOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<{ text: string; isError: boolean } | null>(null);
  const [prefill, setPrefill] = useState<Partial<DispatchFormInput> | undefined>(undefined);
  const [prefillKey, setPrefillKey] = useState(0);
  const [showDispatch, setShowDispatch] = useState(false);

  const notify = useCallback((text: string, isError = false) => {
    setToast({ text, isError });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 6000);
    return () => clearTimeout(timer);
  }, [toast]);

  const refresh = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const result = await zubeRequest<ZubeOverview>("/admin/overview");
      setData(result);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => refresh(true), 30000);
    return () => clearInterval(timer);
  }, [refresh]);

  function prefillDispatch(input: Partial<DispatchFormInput>) {
    setPrefill(input);
    setPrefillKey((k) => k + 1);
    setShowDispatch(true);
    window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
  }

  return (
    <div className="app-shell zube-admin-shell">
      <header className="page-header zube-header">
        <div>
          <p className="eyebrow">ZUBE MANAGEMENT</p>
          <h1>Zube 设备与内容管理</h1>
          <p>内网免登录页面。管理已上报设备、自定义 240×240 内容接口、留言板与远程下发队列。</p>
        </div>
        <div className="zube-actions">
          <button type="button" className="quiet-button" onClick={() => refresh()}>
            <RefreshCw size={16} className={loading ? "zube-spin" : ""} /> 刷新
          </button>
          <button type="button" className="primary-button zube-auto-width" onClick={() => prefillDispatch({})}>
            <Terminal size={16} /> 手动下发指令
          </button>
        </div>
      </header>

      <nav className="zube-tabs" aria-label="Zube 管理标签">
        {(
          [
            ["devices", "设备总览", Monitor, data?.devices.length ?? 0],
            ["feeds", "内容源接口", Layers, data?.feeds.length ?? 0],
            ["board", "留言板与文案", MessageSquare, Object.keys(data?.messages || {}).length],
            ["commands", "指令队列", Cpu, data?.entries.length ?? 0],
          ] as const
        ).map(([key, label, Icon, count]) => (
          <button key={key} type="button" className={tab === key ? "active" : ""} onClick={() => setTab(key)}>
            <Icon size={16} /> {label} <span className="zube-tab-count">{count}</span>
          </button>
        ))}
      </nav>

      {error && (
        <div className="zube-alert error">
          {error}
          <button type="button" className="quiet-button" onClick={() => refresh()}>重试</button>
        </div>
      )}

      {loading && !data ? (
        <div className="zube-panel zube-muted-small">正在加载 Zube 数据…</div>
      ) : data ? (
        <>
          {tab === "devices" && (
            <DevicesPanel
              devices={data.devices}
              onPrefillDispatch={(p) => {
                prefillDispatch(p);
              }}
            />
          )}
          {tab === "feeds" && (
            <FeedsPanel
              feeds={data.feeds}
              onRefresh={() => refresh(true)}
              onNotify={notify}
              onPrefillDispatch={prefillDispatch}
            />
          )}
          {tab === "board" && (
            <BoardMessagesPanel
              key={`${data.board.title}-${data.board.messages.join("|")}-${Object.keys(data.messages).length}`}
              board={data.board}
              messages={data.messages}
              onRefresh={() => refresh(true)}
              onNotify={notify}
              onPrefillDispatch={prefillDispatch}
            />
          )}
          {tab === "commands" && (
            <CommandsPanel
              entries={data.entries}
              devices={data.devices}
              onRefresh={() => refresh(true)}
              onNotify={notify}
            />
          )}
        </>
      ) : null}

      {showDispatch && data && (
        <section className="zube-dispatch-drawer">
          <DispatchPanel
            nextRev={data.nextRev}
            devices={data.devices}
            prefill={prefill}
            prefillKey={prefillKey}
            onDispatched={() => refresh(true)}
            onNotify={notify}
          />
          <button type="button" className="quiet-button" onClick={() => setShowDispatch(false)}>收起下发面板</button>
        </section>
      )}

      {toast && (
        <div className={`zube-toast ${toast.isError ? "error" : ""}`} role="status">
          {toast.text}
        </div>
      )}
    </div>
  );
}
