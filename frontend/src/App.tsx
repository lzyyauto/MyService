import { useState } from "react";
import { ApiError, getSleepDashboard, getSportDashboard, normalizeApiKey } from "./api";
import type { SleepDashboard, SportDashboard } from "./types";
import { AuthGate } from "./components/AuthGate";
import { SleepPage } from "./pages/SleepPage";
import { SportPage } from "./pages/SportPage";
import { ZubeAdminPage } from "./pages/ZubeAdminPage";
import { currentMonth } from "./utils";

const STORAGE_KEY = "z-dashboard-api-key";

function initialToken() {
  const stored = sessionStorage.getItem(STORAGE_KEY) ?? localStorage.getItem(STORAGE_KEY) ?? "";
  return normalizeApiKey(stored);
}

export default function App() {
  const [token, setToken] = useState(initialToken);
  const [first, setFirst] = useState<{ sport?: SportDashboard; sleep?: SleepDashboard }>({});
  const pathname = window.location.pathname.replace(/\/$/, "");
  const isSportPage = pathname === "/sport";
  const isZubePage = pathname === "/zube";
  document.title = isZubePage ? "Zube 设备与内容管理" : isSportPage ? "运动记录" : "睡眠状态";

  async function connect(value: string, remember: boolean) {
    const apiKey = normalizeApiKey(value);
    if (!apiKey) throw new Error("请输入 API Key");
    try {
      setFirst(isSportPage
        ? { sport: await getSportDashboard(apiKey, "month", currentMonth(), 1) }
        : { sleep: await getSleepDashboard(apiKey, "month", currentMonth(), 1) });
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 401) {
        throw new Error("API Key 无效，或粘贴内容不完整。请确认使用的是系统用户的 api_key。");
      }
      throw cause;
    }
    sessionStorage.removeItem(STORAGE_KEY);
    localStorage.removeItem(STORAGE_KEY);
    (remember ? localStorage : sessionStorage).setItem(STORAGE_KEY, apiKey);
    setToken(apiKey);
  }

  function disconnect() {
    sessionStorage.removeItem(STORAGE_KEY);
    localStorage.removeItem(STORAGE_KEY);
    setFirst({});
    setToken("");
  }

  if (isZubePage) return <ZubeAdminPage />;
  if (!token) return <AuthGate onConnect={connect} />;
  return isSportPage ? <SportPage initial={first.sport} token={token} onDisconnect={disconnect} /> : <SleepPage initial={first.sleep} token={token} onDisconnect={disconnect} />;
}
