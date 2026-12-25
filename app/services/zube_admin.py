"""Zube 管理页面的文件存储读写与内容源求值逻辑（不访问数据库）。"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.services.zube import (
    MAX_MESSAGE_BYTES,
    CommandValidationError,
    _atomic_write_json,
    _byte_length,
    _lock_for,
    normalize_message,
    validate_command,
)
from app.services.zube_board import BoardContent, invalidate_board_cache, load_board_content, render_board
from app.services.zube_render import RenderError, render_external_image, render_text_image

logger = logging.getLogger(__name__)

SLUG_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$")
MESSAGE_KEY_PATTERN = re.compile(r"^[^/\\\x00-\x1f]{1,64}$")
FEED_SOURCE_KINDS = {"static", "http_json", "http_image"}
MAX_UPSTREAM_RESPONSE_BYTES = 2 * 1024 * 1024
UPSTREAM_TIMEOUT_SECONDS = 5.0
ONLINE_THRESHOLD_SECONDS = 15 * 60

_CACHE_LOCK = threading.Lock()
_UPSTREAM_CACHE: dict[str, tuple[float, bytes]] = {}


class AdminStorageError(Exception):
    """配置文件损坏或存储读写失败。"""


class FeedValidationError(ValueError):
    """内容源定义校验失败。"""


class FeedNotFound(Exception):
    """内容源不存在。"""


class FeedEvaluateError(Exception):
    """内容源求值失败（上游不可用、图片解析失败等）。"""


def _write_json_safe(path: Path, payload: Any) -> None:
    try:
        _atomic_write_json(path, payload)
    except OSError as error:
        raise AdminStorageError(f"无法写入文件 {path.name}") from error


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, default: Any, *, kind: type) -> Any:
    if not path.exists():
        return default
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as error:
        logger.warning("Zube 配置文件读取失败：%s", path)
        raise AdminStorageError(f"配置文件损坏或不可读：{path.name}，请检查后再编辑") from error
    if not isinstance(payload, kind):
        raise AdminStorageError(f"配置文件结构无效：{path.name}")
    return payload


# ---------------------------------------------------------------------------
# 内容源（Feed）CRUD 与校验
# ---------------------------------------------------------------------------


def load_feeds(path: Path) -> list[dict[str, Any]]:
    feeds = _read_json(path, [], kind=list)
    result: list[dict[str, Any]] = []
    for item in feeds:
        if isinstance(item, dict) and isinstance(item.get("slug"), str):
            result.append(item)
    return result


def _slugify(raw: Any, existing_slugs: set[str]) -> str:
    if raw is not None and raw != "":
        if not isinstance(raw, str) or not SLUG_PATTERN.match(raw):
            raise FeedValidationError("接口标识只能包含字母、数字、下划线或中划线（1–32 位）")
        if raw in existing_slugs:
            raise FeedValidationError("接口标识已存在")
        return raw
    while True:
        candidate = f"f-{secrets.token_hex(3)}"
        if candidate not in existing_slugs:
            return candidate


def _next_tag(feeds: list[dict[str, Any]]) -> int:
    used = {
        item["tag"]
        for item in feeds
        if isinstance(item.get("tag"), int) and 1 <= item["tag"] <= 255
    }
    for tag in range(1, 256):
        if tag not in used:
            return tag
    return 1


def normalize_feed(
    payload: Any,
    *,
    existing_slugs: set[str],
    default_tag: int,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise FeedValidationError("内容源必须是对象")

    slug = _slugify(payload.get("slug"), existing_slugs)

    title = payload.get("title", "")
    if title is None:
        title = ""
    if not isinstance(title, str) or len(title.strip()) > 40:
        raise FeedValidationError("名称需为不超过 40 字的字符串")
    title = title.strip() or slug

    output = payload.get("output", "image")
    if output not in {"image", "text"}:
        raise FeedValidationError("输出类型只支持 image 或 text")

    raw_source = payload.get("source")
    if not isinstance(raw_source, dict):
        raise FeedValidationError("来源配置 source 必须是对象")
    source_kind = raw_source.get("kind", "static")
    if source_kind not in FEED_SOURCE_KINDS:
        raise FeedValidationError("来源类型只支持 static、http_json、http_image")

    source_text = raw_source.get("text", "")
    url = raw_source.get("url", "")
    method = str(raw_source.get("method") or "GET").upper()
    headers = raw_source.get("headers", "") or ""
    body = raw_source.get("body", "") or ""
    json_path = raw_source.get("jsonPath", "") or ""
    watermark = raw_source.get("watermark", "") or ""

    for field_name, value, max_len in (
        ("静态内容", source_text, 20000),
        ("URL", url, 2000),
        ("请求头", headers, 2000),
        ("请求体", body, 8192),
        ("提取路径", json_path, 300),
        ("水印文字", watermark, 80),
    ):
        if not isinstance(value, str) or len(value) > max_len:
            raise FeedValidationError(f"{field_name}格式或长度无效")

    if source_kind == "static":
        url = ""
    else:
        if not url.strip().startswith(("http://", "https://")) or _byte_length(url) >= 2000:
            raise FeedValidationError("链接必须以 http:// 或 https:// 开头且少于 2000 字节")
        if method not in {"GET", "POST"}:
            raise FeedValidationError("请求方法只支持 GET 或 POST")
        if headers.strip():
            lines = headers.splitlines()
            if len(lines) > 16 or any(":" not in line for line in lines):
                raise FeedValidationError("请求头每行必须为 Name: Value 格式（最多 16 行）")

    if source_kind == "http_image":
        output = "image"

    cache_seconds = raw_source.get("cacheSeconds", 60)
    if isinstance(cache_seconds, bool) or not isinstance(cache_seconds, int) or not 0 <= cache_seconds <= 3600:
        raise FeedValidationError("缓存秒数需在 0–3600 之间")

    raw_render = payload.get("render") or {}
    if not isinstance(raw_render, dict):
        raise FeedValidationError("绘图配置 render 必须是对象")
    render = {
        "template": raw_render.get("template") or "card",
        "title": raw_render.get("title", "") if raw_render.get("title") is not None else "",
        "bgColor": raw_render.get("bgColor") or "#000000",
        "fgColor": raw_render.get("fgColor") or "#FFFFFF",
        "accentColor": raw_render.get("accentColor") or "#7DF9FF",
        "fontSize": raw_render.get("fontSize", 26),
        "align": raw_render.get("align") or "left",
    }
    if not isinstance(render["title"], str) or len(render["title"]) > 40:
        raise FeedValidationError("图片标题需为不超过 40 字的字符串")

    tag = payload.get("tag", default_tag)
    if isinstance(tag, bool) or not isinstance(tag, int) or not 1 <= tag <= 255:
        raise FeedValidationError("默认 tag 必须是 1-255 的整数")

    return {
        "slug": slug,
        "title": title,
        "output": output,
        "source": {
            "kind": source_kind,
            "text": source_text,
            "url": url.strip(),
            "method": method,
            "headers": headers,
            "body": body,
            "jsonPath": json_path.strip(),
            "watermark": watermark,
            "cacheSeconds": cache_seconds,
        },
        "render": render,
        "tag": tag,
    }


def create_feed(path: Path, payload: Any) -> dict[str, Any]:
    with _lock_for(path):
        feeds = load_feeds(path)
        slugs = {item["slug"] for item in feeds}
        feed = normalize_feed(payload, existing_slugs=slugs, default_tag=_next_tag(feeds))
        now = _now_iso()
        feed["version"] = 1
        feed["updatedAt"] = now
        feeds.append(feed)
        _write_json_safe(path, feeds)
        return feed


def update_feed(path: Path, slug: str, payload: Any) -> dict[str, Any]:
    with _lock_for(path):
        feeds = load_feeds(path)
        target_index = next((i for i, item in enumerate(feeds) if item["slug"] == slug), None)
        if target_index is None:
            raise FeedNotFound(slug)
        other_slugs = {item["slug"] for i, item in enumerate(feeds) if i != target_index}
        incoming = dict(payload) if isinstance(payload, dict) else {}
        incoming["slug"] = slug
        feed = normalize_feed(incoming, existing_slugs=other_slugs, default_tag=feeds[target_index].get("tag", 1))
        old = feeds[target_index]
        changed = any(feed[key] != old.get(key) for key in ("title", "output", "source", "render", "tag"))
        feed["version"] = int(old.get("version") or 1) + (1 if changed else 0)
        feed["updatedAt"] = _now_iso()
        feeds[target_index] = feed
        _write_json_safe(path, feeds)
        return feed


def delete_feed(path: Path, slug: str) -> None:
    with _lock_for(path):
        feeds = load_feeds(path)
        remaining = [item for item in feeds if item["slug"] != slug]
        if len(remaining) == len(feeds):
            raise FeedNotFound(slug)
        _write_json_safe(path, remaining)


# ---------------------------------------------------------------------------
# 内容源求值
# ---------------------------------------------------------------------------


def _fetch_url_bytes(
    url: str,
    *,
    method: str = "GET",
    headers: str = "",
    body: str = "",
    cache_seconds: int = 60,
) -> bytes:
    key = json.dumps([method, url, headers, body], ensure_ascii=False)
    now = datetime.now(timezone.utc).timestamp()
    if cache_seconds > 0:
        with _CACHE_LOCK:
            entry = _UPSTREAM_CACHE.get(key)
            if entry is not None and now - entry[0] < cache_seconds:
                return entry[1]

    header_dict: dict[str, str] = {}
    for line in headers.splitlines():
        if ":" in line:
            name, _, value = line.partition(":")
            header_dict[name.strip()] = value.strip()

    try:
        with httpx.Client(timeout=UPSTREAM_TIMEOUT_SECONDS, follow_redirects=True) as client:
            response = client.request(
                method,
                url,
                headers=header_dict,
                content=body.encode("utf-8") if method == "POST" else None,
            )
            response.raise_for_status()
            content = response.content
    except httpx.HTTPError as error:
        raise FeedEvaluateError(f"上游请求失败：{error.__class__.__name__}") from error

    if len(content) > MAX_UPSTREAM_RESPONSE_BYTES:
        raise FeedEvaluateError("上游响应超过 2MB 限制")
    if cache_seconds > 0:
        with _CACHE_LOCK:
            _UPSTREAM_CACHE[key] = (now, content)
    return content


def _lookup_path(value: Any, path_expr: str) -> Any:
    current = value
    for raw_part in path_expr.split("."):
        part = raw_part.strip()
        if not part:
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise FeedEvaluateError(f"JSON 中找不到路径节点：{part}")
    return current


def _stringify_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def extract_json_text(raw: bytes, path_expr: str) -> str:
    text = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except ValueError:
        return text

    path_expr = path_expr.strip()
    if path_expr:
        if "{{" in path_expr and "}}" in path_expr:
            pattern = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")

            def _replace(match: re.Match[str]) -> str:
                return _stringify_value(_lookup_path(data, match.group(1)))

            return pattern.sub(_replace, path_expr)
        return _stringify_value(_lookup_path(data, path_expr))

    if isinstance(data, str):
        return data
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        return data["message"]
    return json.dumps(data, ensure_ascii=False, indent=2)


def clear_upstream_cache() -> None:
    with _CACHE_LOCK:
        _UPSTREAM_CACHE.clear()


def evaluate_feed(
    feed: dict[str, Any],
    *,
    font_path: str | None = None,
) -> tuple[str, bytes]:
    """求值内容源，返回 (Content-Type, 响应字节)。失败抛 FeedEvaluateError。"""
    try:
        return _evaluate_feed_inner(feed, font_path=font_path)
    except FeedEvaluateError:
        raise
    except RenderError as error:
        raise FeedEvaluateError(str(error)) from error
    except Exception as error:  # noqa: BLE001 - 保证设备侧拿到明确 503 而不是非预期异常
        logger.warning("Zube 内容源求值异常（slug=%s）：%s", feed.get("slug"), error)
        raise FeedEvaluateError("内容源渲染失败") from error


def _evaluate_feed_inner(feed: dict[str, Any], *, font_path: str | None) -> tuple[str, bytes]:
    source = feed["source"]
    kind = source.get("kind", "static")
    render_opts = feed.get("render") or {}

    if kind == "static":
        text = source.get("text", "")
        if feed.get("output") == "text":
            return "application/json; charset=utf-8", _encode_message(text)
        return "image/png", render_text_image(text, render_opts, font_path=font_path)

    cache_seconds = source.get("cache_seconds", source.get("cacheSeconds", 60))
    raw = _fetch_url_bytes(
        source.get("url", ""),
        method=source.get("method") or "GET",
        headers=source.get("headers") or "",
        body=source.get("body") or "",
        cache_seconds=cache_seconds,
    )
    if kind == "http_image":
        return "image/png", render_external_image(
            raw,
            watermark=source.get("watermark") or "",
            accent_color=render_opts.get("accentColor") or "#7DF9FF",
            font_path=font_path,
        )

    text = extract_json_text(raw, source.get("jsonPath") or "")
    if feed.get("output") == "text":
        return "application/json; charset=utf-8", _encode_message(text)
    return "image/png", render_text_image(text, render_opts, font_path=font_path)


def _encode_message(text: str) -> bytes:
    return json.dumps(
        {"message": normalize_message(text, MAX_MESSAGE_BYTES)},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# 编号文案表
# ---------------------------------------------------------------------------


def validate_message_key(key: str) -> str:
    if not isinstance(key, str) or not MESSAGE_KEY_PATTERN.match(key):
        raise FeedValidationError("编号需为 1–64 位字符，且不能包含斜杠或控制字符")
    return key


def save_message(path: Path, key: str, text: Any) -> dict[str, str]:
    validate_message_key(key)
    if not isinstance(text, str) or _byte_length(text) > 100_000:
        raise FeedValidationError("文案必须是不超过 100KB 的字符串")
    with _lock_for(path):
        table = _read_json(path, {}, kind=dict)
        table[key] = text
        _write_json_safe(path, table)
    return {key: text}


def delete_message(path: Path, key: str) -> None:
    validate_message_key(key)
    with _lock_for(path):
        table = _read_json(path, {}, kind=dict)
        if key not in table:
            raise FeedNotFound(key)
        del table[key]
        _write_json_safe(path, table)


# ---------------------------------------------------------------------------
# 留言板
# ---------------------------------------------------------------------------


def load_board_for_admin(path: Path) -> dict[str, Any]:
    try:
        content = load_board_content(path)
        return {"title": content.title, "messages": list(content.messages)}
    except Exception:  # noqa: BLE001 - 文件不存在或无效时给前端默认空表单
        return {"title": "留言板", "messages": []}


def save_board(path: Path, payload: Any, *, font_path: str | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise FeedValidationError("留言板必须是对象")
    title = payload.get("title", "留言板")
    if title is None:
        title = "留言板"
    if not isinstance(title, str) or len(title) > 40:
        raise FeedValidationError("留言板标题需为不超过 40 字的字符串")
    title = title.strip() or "留言板"
    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list) or len(raw_messages) > 100:
        raise FeedValidationError("messages 必须是数组（最多 100 条）")
    messages: list[str] = []
    for item in raw_messages:
        if not isinstance(item, str):
            raise FeedValidationError("留言条目必须是字符串")
        if len(item) > 2000:
            raise FeedValidationError("单条留言不能超过 2000 字")
        if item.strip():
            messages.append(item.strip())

    # 先校验能正常绘制，再原子落盘并清理缓存
    render_board(BoardContent(title=title, messages=tuple(messages)), font_path=font_path)
    with _lock_for(path):
        _write_json_safe(path, {"title": title, "messages": messages})
    invalidate_board_cache(path)
    return {"title": title, "messages": messages}


# ---------------------------------------------------------------------------
# 指令队列
# ---------------------------------------------------------------------------


def _valid_rev(item: Any) -> int | None:
    if not isinstance(item, dict):
        return None
    rev = item.get("rev")
    if isinstance(rev, int) and not isinstance(rev, bool) and rev >= 1:
        return rev
    return None


def list_command_entries(path: Path) -> list[dict[str, Any]]:
    return _read_json(path, [], kind=list)


def compute_next_rev(command_path: Path, state_dir: Path) -> int:
    max_rev = 0
    for entry in list_command_entries(command_path):
        rev = _valid_rev(entry)
        if rev is not None:
            max_rev = max(max_rev, rev)
    if state_dir.exists():
        for file in state_dir.glob("device_*.json"):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            if isinstance(data, dict):
                rev = data.get("rev")
                if isinstance(rev, int) and not isinstance(rev, bool):
                    max_rev = max(max_rev, rev)
                remote_rev = (data.get("remote") or {}).get("rev")
                if isinstance(remote_rev, int) and not isinstance(remote_rev, bool):
                    max_rev = max(max_rev, remote_rev)
    return max_rev + 1


def _normalize_target_device_ids(raw: Any) -> list[str] | None:
    from app.schemas.zube import DEVICE_ID_PATTERN

    if raw is None or raw == "" or raw == []:
        return None
    values = [raw] if isinstance(raw, str) else raw
    if not isinstance(values, list) or not values or len(values) > 50:
        raise FeedValidationError("目标设备格式无效")
    for item in values:
        if not isinstance(item, str) or not re.match(DEVICE_ID_PATTERN, item):
            raise FeedValidationError(f"设备 ID 格式无效：{item}")
    return list(dict.fromkeys(values))


def append_command_batch(
    path: Path,
    payload: Any,
    *,
    state_dir: Path,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise FeedValidationError("请求体必须是对象")
    target_ids = _normalize_target_device_ids(payload.get("device_id"))

    raw_commands = payload.get("commands")
    single = payload.get("command")
    if raw_commands is None and single is not None:
        raw_commands = [single]
    if not isinstance(raw_commands, list) or not 1 <= len(raw_commands) <= 40:
        raise FeedValidationError("commands 必须包含 1–40 条指令")

    try:
        commands = [validate_command(item) for item in raw_commands]
    except CommandValidationError as error:
        raise FeedValidationError(str(error)) from error

    with _lock_for(path):
        entries = list_command_entries(path)
        existing_revs = {r for e in entries if (r := _valid_rev(e)) is not None}

        raw_rev = payload.get("rev")
        if raw_rev is not None and raw_rev != "":
            if isinstance(raw_rev, bool) or not isinstance(raw_rev, int) or raw_rev < 1:
                raise FeedValidationError("rev 必须是正整数")
            start_rev = raw_rev
        else:
            start_rev = compute_next_rev(path, state_dir)

        created: list[dict[str, Any]] = []
        current_rev = start_rev
        for start in range(0, len(commands), 2):
            if current_rev in existing_revs:
                raise FeedValidationError(f"rev={current_rev} 与现有批次冲突")
            chunk = commands[start:start + 2]
            entry: dict[str, Any] = {"rev": current_rev}
            if target_ids is not None:
                entry["device_id"] = target_ids[0] if len(target_ids) == 1 else target_ids
            if len(chunk) == 1:
                entry["command"] = chunk[0]
            else:
                entry["commands"] = chunk
            entries.append(entry)
            created.append(entry)
            existing_revs.add(current_rev)
            current_rev += 1

        entries.sort(key=lambda e: (_valid_rev(e) or 0))
        _write_json_safe(path, entries)
        return created


def delete_command_rev(path: Path, rev: int) -> int:
    with _lock_for(path):
        entries = list_command_entries(path)
        remaining = [e for e in entries if _valid_rev(e) != rev]
        removed = len(entries) - len(remaining)
        if removed == 0:
            raise FeedNotFound(str(rev))
        _write_json_safe(path, remaining)
        return removed


# ---------------------------------------------------------------------------
# 设备汇总
# ---------------------------------------------------------------------------


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def list_devices(state_dir: Path, *, now: datetime | None = None) -> list[dict[str, Any]]:
    if not state_dir.exists():
        return []
    current = now or datetime.now(timezone.utc)
    devices: list[dict[str, Any]] = []
    for file in sorted(state_dir.glob("device_*.json")):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict) or not isinstance(data.get("device_id"), str):
            continue
        seen_at = _parse_iso(data.get("last_seen_at"))
        age_seconds = (current - seen_at).total_seconds() if seen_at is not None else None
        online = age_seconds is not None and 0 <= age_seconds <= ONLINE_THRESHOLD_SECONDS
        remote = data.get("remote") or {}
        report = data.get("last_full_report") or {}
        pages = report.get("pages") if isinstance(report.get("pages"), list) else []
        devices.append({
            "device_id": data["device_id"],
            "name": data.get("name") or data["device_id"],
            "fw": data.get("fw"),
            "online": online,
            "last_seen_at": data.get("last_seen_at"),
            "last_report_at": data.get("last_report_at"),
            "age_seconds": int(age_seconds) if age_seconds is not None else None,
            "source_ip": data.get("source_ip"),
            "uptime": data.get("uptime"),
            "wifi": data.get("wifi") or {},
            "sys": report.get("sys") or data.get("sys") or {},
            "display": report.get("display") or {},
            "rev": data.get("rev") if isinstance(data.get("rev"), int) else 0,
            "remote": {
                "pages": remote.get("pages"),
                "max_pages": remote.get("max_pages") or 6,
                "total_pages": remote.get("total_pages") or len(pages),
                "max_total_pages": remote.get("max_total_pages") or 12,
                "full": remote.get("full"),
                "can_add": remote.get("can_add"),
                "full_reason": remote.get("full_reason") or "",
            },
            "last_command": data.get("last_command") or remote.get("last_command"),
            "pages": pages,
        })
    devices.sort(key=lambda item: (not item["online"], item["name"], item["device_id"]))
    return devices
