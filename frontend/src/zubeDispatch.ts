import type { DispatchFormInput, ZubeCommandPayload } from "./zubeApi";
import { truncateUtf8, utf8ByteLength } from "./zubeApi";

export const DEVICE_ID_REGEX = /^zube-[0-9a-f]{12}$/;

export interface DispatchBuildResult {
  payload: {
    device_id: string | string[] | null;
    commands?: ZubeCommandPayload[];
    rev?: number;
  };
  summary: string;
}

/**
 * 根据下发面板输入生成提交给 /api/zube/admin/commands 的请求体。
 * 支持广播（留空或填 all）、单台、多台（逗号/空格/换行分隔）。
 */
export function buildDispatchRequest(form: DispatchFormInput): DispatchBuildResult {
  const trimmedTargets = form.targetText.trim();
  let deviceIds: string[] | null = null;
  if (trimmedTargets && trimmedTargets.toLowerCase() !== "all") {
    const parts = trimmedTargets.split(/[\s,，;；]+/).filter(Boolean);
    for (const part of parts) {
      if (!DEVICE_ID_REGEX.test(part)) {
        throw new Error(`设备 ID 格式不正确：${part}（应为 zube- 加 12 位小写十六进制，或留空广播）`);
      }
    }
    deviceIds = Array.from(new Set(parts));
  }

  const device_id: string | string[] | null =
    deviceIds === null ? null : deviceIds.length === 1 ? deviceIds[0] : deviceIds;

  const payload: DispatchBuildResult["payload"] = { device_id };
  const revText = form.rev.trim();
  if (revText) {
    const rev = Number(revText);
    if (!Number.isInteger(rev) || rev < 1) throw new Error("rev 必须是正整数，或留空自动分配");
    payload.rev = rev;
  }

  if (form.mode === "raw") {
    let parsed: unknown;
    try {
      parsed = JSON.parse(form.rawJson);
    } catch {
      throw new Error("原始 JSON 格式不合法");
    }
    const list = Array.isArray(parsed) ? parsed : [parsed];
    if (!list.length || list.length > 40) throw new Error("原始指令数组需包含 1–40 条指令");
    payload.commands = list as ZubeCommandPayload[];
    return {
      payload,
      summary: `${device_id ? device_id.toString() : "全部设备"} · 原始指令 ${list.length} 条`,
    };
  }

  const tag = Number(form.tag.trim());
  if (!form.tag.trim() || !Number.isInteger(tag) || tag < 1 || tag > 255) {
    throw new Error("tag 必须是 1–255 的整数");
  }

  if (form.mode === "delete") {
    const command: ZubeCommandPayload = { type: "delete_request_page", tag };
    payload.commands = [command];
    return {
      payload,
      summary: `${device_id ? device_id.toString() : "全部设备"} · 删除远程页 tag=${tag}`,
    };
  }

  const url = form.url.trim();
  if (!url.startsWith("http://") && !url.startsWith("https://")) {
    throw new Error("URL 必须以 http:// 或 https:// 开头");
  }
  if (utf8ByteLength(url) >= 320) {
    throw new Error("URL 长度需少于 320 字节");
  }
  const refreshMin = Number(form.refreshMin.trim() || "5");
  if (!Number.isInteger(refreshMin) || refreshMin < 1 || refreshMin > 1440) {
    throw new Error("刷新间隔 refreshMin 必须是 1–1440 分钟的整数");
  }
  const imageLimit = Number(form.imageLimit.trim() || (form.kind === 1 ? "1" : "10"));
  if (!Number.isInteger(imageLimit) || imageLimit < 1 || imageLimit > 10) {
    throw new Error("imageLimit 必须是 1–10 的整数");
  }
  const rawName = form.name.trim() || "请求";
  if (utf8ByteLength(rawName) > 23) {
    throw new Error(`名称超出 23 字节上限（当前 ${utf8ByteLength(rawName)} 字节），已自动截断建议：${truncateUtf8(rawName, 23)}`);
  }

  const command: ZubeCommandPayload = {
    type: "add_request_page",
    tag,
    name: rawName,
    enabled: true,
    request: {
      kind: form.kind,
      url,
      method: 0,
      contentType: "",
      headers: "",
      body: "",
      refreshMin,
      imageLimit,
    },
  };
  payload.commands = [command];
  return {
    payload,
    summary: `${device_id ? device_id.toString() : "全部设备"} · 添加/更新页 tag=${tag}「${rawName}」`,
  };
}
