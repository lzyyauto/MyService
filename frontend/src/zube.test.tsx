import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { buildDispatchRequest } from "./zubeDispatch";
import {
  defaultFeedDraft,
  feedDeviceUrl,
  feedPreviewUrl,
  formatDuration,
  formatRelativeAge,
  truncateUtf8,
  utf8ByteLength,
  type DispatchFormInput,
} from "./zubeApi";
import { createDefaultDispatch, DispatchPanel } from "./pages/zube/DispatchPanel";
import { DevicesPanel } from "./pages/zube/DevicesPanel";
import { CommandsPanel, batchStatusLabel } from "./pages/zube/CommandsPanel";

function baseForm(overrides: Partial<DispatchFormInput> = {}): DispatchFormInput {
  return { ...createDefaultDispatch(10), url: "https://example.com/api/zube/feed/a", name: "测试", ...overrides };
}

describe("zubeDispatch", () => {
  it("builds broadcast add_request_page command", () => {
    const { payload, summary } = buildDispatchRequest(baseForm());
    expect(payload.device_id).toBeNull();
    expect(payload.rev).toBeUndefined();
    expect(payload.commands?.[0]).toMatchObject({
      type: "add_request_page",
      tag: 11,
      name: "测试",
      request: { kind: 1, url: "https://example.com/api/zube/feed/a", refreshMin: 5, imageLimit: 1 },
    });
    expect(summary).toContain("全部设备");
  });

  it("parses multi-target device ids and explicit rev", () => {
    const { payload } = buildDispatchRequest(baseForm({
      targetText: "zube-1c29043a8c64, zube-bbbbbbbbbbbb zube-1c29043a8c64",
      rev: "25",
    }));
    expect(payload.device_id).toEqual(["zube-1c29043a8c64", "zube-bbbbbbbbbbbb"]);
    expect(payload.rev).toBe(25);
  });

  it("parses single target device id and delete mode", () => {
    const { payload } = buildDispatchRequest(baseForm({
      targetText: "zube-1c29043a8c64",
      mode: "delete",
      tag: "7",
    }));
    expect(payload.device_id).toBe("zube-1c29043a8c64");
    expect(payload.commands).toEqual([{ type: "delete_request_page", tag: 7 }]);
  });

  it("supports raw JSON object and array", () => {
    const obj = buildDispatchRequest(baseForm({ mode: "raw", rawJson: '{"type":"delete_request_page","tag":2}' }));
    expect(obj.payload.commands).toHaveLength(1);
    const arr = buildDispatchRequest(baseForm({ mode: "raw", rawJson: '[{"type":"delete_request_page","tag":2}]' }));
    expect(arr.payload.commands).toHaveLength(1);
  });

  it("rejects invalid inputs with readable errors", () => {
    expect(() => buildDispatchRequest(baseForm({ targetText: "bad-id" }))).toThrow(/设备 ID/);
    expect(() => buildDispatchRequest(baseForm({ rev: "0" }))).toThrow(/rev/);
    expect(() => buildDispatchRequest(baseForm({ mode: "raw", rawJson: "{bad" }))).toThrow(/JSON/);
    expect(() => buildDispatchRequest(baseForm({ mode: "raw", rawJson: "[]" }))).toThrow(/1–40/);
    expect(() => buildDispatchRequest(baseForm({ tag: "0" }))).toThrow(/tag/);
    expect(() => buildDispatchRequest(baseForm({ url: "ftp://x" }))).toThrow(/http/);
    expect(() => buildDispatchRequest(baseForm({ url: "http://a/" + "x".repeat(330) }))).toThrow(/320/);
    expect(() => buildDispatchRequest(baseForm({ refreshMin: "0" }))).toThrow(/refreshMin/);
    expect(() => buildDispatchRequest(baseForm({ imageLimit: "20" }))).toThrow(/imageLimit/);
    expect(() => buildDispatchRequest(baseForm({ name: "很长的名字".repeat(5) }))).toThrow(/23 字节/);
  });

  it("defaults name and imageLimit for kind 0", () => {
    const { payload } = buildDispatchRequest(baseForm({ kind: 0, name: "  ", imageLimit: "" }));
    expect(payload.commands?.[0].name).toBe("请求");
    expect(payload.commands?.[0].request?.imageLimit).toBe(10);
  });
});

describe("zubeApi helpers", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("formats utf8 byte limits and relative times", () => {
    expect(utf8ByteLength("中文")).toBe(6);
    expect(truncateUtf8("你好世界", 7)).toBe("你好");
    expect(formatRelativeAge(null)).toBe("从未上报");
    expect(formatRelativeAge(5)).toBe("5 秒前");
    expect(formatRelativeAge(120)).toBe("2 分钟前");
    expect(formatRelativeAge(7200)).toBe("2 小时前");
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(90000)).toBe("1天1时");
    expect(formatDuration(7200)).toBe("2时0分");
    expect(formatDuration(120)).toBe("2分");
  });

  it("builds feed URLs and default drafts", () => {
    vi.stubGlobal("window", { location: { origin: "http://192.168.1.5:3000" } });
    expect(feedDeviceUrl("abc")).toBe("http://192.168.1.5:3000/api/zube/feed/abc");
    expect(feedPreviewUrl("abc", 3)).toBe("/api/zube/feed/abc?t=3");
    const draft = defaultFeedDraft();
    expect(draft.output).toBe("image");
    expect(draft.source.kind).toBe("static");
  });
});

describe("Zube panels SSR smoke", () => {
  it("renders DispatchPanel", () => {
    const html = renderToStaticMarkup(
      <DispatchPanel nextRev={5} devices={[]} onDispatched={() => {}} onNotify={() => {}} />,
    );
    expect(html).toContain("远程指令下发");
  });

  it("renders DevicesPanel with device and empty states", () => {
    const emptyHtml = renderToStaticMarkup(<DevicesPanel devices={[]} onPrefillDispatch={() => {}} />);
    expect(emptyHtml).toContain("还没有设备上报");

    const html = renderToStaticMarkup(
      <DevicesPanel
        devices={[{
          device_id: "zube-1c29043a8c64",
          name: "客厅电视",
          fw: "0.4.0",
          online: true,
          last_seen_at: "2026-12-25T00:00:00Z",
          last_report_at: null,
          age_seconds: 30,
          source_ip: "10.0.0.1",
          uptime: 120,
          wifi: { ssid: "home", rssi: -55, ip: "10.0.0.5" },
          sys: {},
          display: { active: 0 },
          rev: 3,
          remote: { pages: 1, max_pages: 6, total_pages: 4, max_total_pages: 12, full: false, can_add: true, full_reason: "" },
          last_command: { rev: 3, ok: true, error: "" },
          pages: [{ id: 0, type: "status", enabled: true, name: "状态", tag: 0 }],
        }]}
        onPrefillDispatch={() => {}}
      />,
    );
    expect(html).toContain("客厅电视");
    expect(html).toContain("1 / 6");
  });

  it("computes batch status and renders CommandsPanel", () => {
    const devices = [{
      device_id: "zube-1c29043a8c64", name: "a", fw: null, online: true, last_seen_at: null, last_report_at: null,
      age_seconds: 1, source_ip: null, uptime: 1, wifi: {}, sys: {}, display: {}, rev: 5, pages: [],
      remote: { pages: 0, max_pages: 6, total_pages: 1, max_total_pages: 12, full: false, can_add: true, full_reason: "" },
      last_command: { rev: 5, ok: false, error: "full" },
    }];
    expect(batchStatusLabel({ rev: 6 }, devices)).toBe("待设备轮询");
    expect(batchStatusLabel({ rev: 5 }, devices)).toContain("失败");
    expect(batchStatusLabel({ rev: 5 }, [])).toBe("无设备上报");

    const html = renderToStaticMarkup(
      <CommandsPanel
        entries={[{ rev: 5, device_id: "zube-1c29043a8c64", command: { type: "delete_request_page", tag: 3 } }]}
        devices={devices}
        onRefresh={() => {}}
        onNotify={() => {}}
      />,
    );
    expect(html).toContain("删除远程页 tag=3");
  });
});
