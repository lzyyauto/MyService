import { useEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import type { Scope } from "./types";
import { currentMonth } from "./utils";

// 登录时已请求目标看板。首屏直接复用，切换范围或刷新后不再复用旧数据。
export function useDashboard<T>(
  request: (token: string, scope: Scope, period: string, page: number) => Promise<T>,
  token: string, scope: Scope, period: string, page: number, initial?: T,
) {
  const [data, setData] = useState<T | undefined>(initial);
  const [loading, setLoading] = useState(!initial);
  const [error, setError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);
  const firstView = useRef({ period: currentMonth(), useInitial: !!initial });

  useEffect(() => {
    if (firstView.current.useInitial && refreshKey === 0 && scope === "month" &&
        period === firstView.current.period && page === 1) return;
    firstView.current.useInitial = false;
    let active = true;
    setLoading(true);
    setError("");
    request(token, scope, period, page)
      .then((value) => { if (active) setData(value); })
      .catch((cause: unknown) => {
        if (!active) return;
        setError(cause instanceof ApiError && cause.status === 401
          ? "当前 API Key 无效或已失效。请点击右上角“更换 API Key”后重新验证。"
          : cause instanceof Error ? cause.message : "未知错误");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [firstView, request, token, scope, period, page, refreshKey]);

  return { data, loading, error, setError, refresh: () => setRefreshKey((value) => value + 1) };
}
