const ZUBE_ROOT = "/api/zube";

export interface ZubeRemoteInfo {
  pages: number | null;
  max_pages: number;
  total_pages: number;
  max_total_pages: number;
  full: boolean | null;
  can_add: boolean | null;
  full_reason: string;
}

export interface ZubePageItem {
  id: number;
  type: string;
  enabled: boolean;
  name: string;
  tag?: number;
  url?: string;
  refreshMin?: number;
  runtime?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ZubeDevice {
  device_id: string;
  name: string;
  fw: string | null;
  online: boolean;
  last_seen_at: string | null;
  last_report_at: string | null;
  age_seconds: number | null;
  source_ip: string | null;
  uptime: number | null;
  wifi: { ssid?: string; rssi?: number; ip?: string };
  sys: { heap?: number; psram?: number; imu?: boolean; storage?: boolean };
  display: { active?: number; view?: number };
  rev: number;
  remote: ZubeRemoteInfo;
  last_command: { rev?: number; ok?: boolean; error?: string } | null;
  pages: ZubePageItem[];
}

export interface ZubeFeedSource {
  kind: "static" | "http_json" | "http_image";
  text: string;
  url: string;
  method: string;
  headers: string;
  body: string;
  jsonPath: string;
  watermark: string;
  cacheSeconds: number;
}

export interface ZubeFeedRender {
  template: string;
  title: string;
  bgColor: string;
  fgColor: string;
  accentColor: string;
  fontSize: number;
  align: string;
}

export interface ZubeFeed {
  slug: string;
  title: string;
  output: "image" | "text";
  source: ZubeFeedSource;
  render: ZubeFeedRender;
  tag: number;
  version: number;
  updatedAt?: string;
}

export interface CommandEntry {
  rev: number;
  device_id?: string | string[];
  command?: ZubeCommandPayload;
  commands?: ZubeCommandPayload[];
  [key: string]: unknown;
}

export interface ZubeCommandPayload {
  type: "add_request_page" | "delete_request_page" | string;
  tag: number;
  name?: string;
  enabled?: boolean;
  request?: {
    kind: number;
    url: string;
    method: number;
    contentType?: string;
    headers?: string;
    body?: string;
    refreshMin: number;
    imageLimit?: number;
  };
  [key: string]: unknown;
}

export interface BoardData {
  title: string;
  messages: string[];
}

export interface ZubeOverview {
  devices: ZubeDevice[];
  entries: CommandEntry[];
  nextRev: number;
  feeds: ZubeFeed[];
  board: BoardData;
  messages: Record<string, string>;
}

export interface DispatchFormInput {
  targetText: string;
  tag: string;
  name: string;
  kind: 0 | 1;
  url: string;
  refreshMin: string;
  imageLimit: string;
  rev: string;
  mode: "add" | "delete" | "raw";
  rawJson: string;
}

export async function zubeRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${ZUBE_ROOT}${path}`, { ...init, headers });
  if (!response.ok) {
    let message = `请求失败（HTTP ${response.status}）`;
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") message = data.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export function defaultFeedDraft(): Omit<ZubeFeed, "slug" | "version"> & { slug?: string } {
  return {
    slug: "",
    title: "",
    output: "image",
    source: {
      kind: "static",
      text: "",
      url: "",
      method: "GET",
      headers: "",
      body: "",
      jsonPath: "",
      watermark: "",
      cacheSeconds: 60,
    },
    render: {
      template: "card",
      title: "",
      bgColor: "#000000",
      fgColor: "#FFFFFF",
      accentColor: "#7DF9FF",
      fontSize: 26,
      align: "left",
    },
    tag: 1,
  };
}

export function feedDeviceUrl(slug: string): string {
  return `${window.location.origin}${ZUBE_ROOT}/feed/${encodeURIComponent(slug)}`;
}

export function feedPreviewUrl(slug: string, version: number): string {
  return `${ZUBE_ROOT}/feed/${encodeURIComponent(slug)}?t=${version}`;
}

export function utf8ByteLength(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function truncateUtf8(text: string, maxBytes: number): string {
  const encoder = new TextEncoder();
  let result = "";
  for (const char of Array.from(text)) {
    if (encoder.encode(result + char).length > maxBytes) break;
    result += char;
  }
  return result;
}

export function formatRelativeAge(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return "从未上报";
  if (seconds < 60) return `${Math.max(0, seconds)} 秒前`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  return `${Math.floor(seconds / 3600)} 小时前`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (!seconds && seconds !== 0) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}天${hours}时`;
  if (hours > 0) return `${hours}时${minutes}分`;
  return `${minutes}分`;
}
