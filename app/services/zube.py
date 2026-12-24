"""Zube 设备状态文件和指令文件的读写与校验。

当前阶段只使用本地 JSON 文件：
- 状态目录由上报接口读写，每台设备保存为独立的 device_<device_id>.json；
- 指令文件由人工维护，下发接口每次请求重新读取，按 device_id 与 rev 选择一批指令。
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_REPORT_BODY_BYTES = 256 * 1024
MAX_COMMAND_BODY_BYTES = 16 * 1024
MAX_POLL_RESPONSE_BYTES = 8192
MAX_REMOTE_PAGES = 6
MAX_TOTAL_PAGES = 12
MAX_MESSAGE_BYTES = 767
MAX_IMAGE_BYTES = 1572864

_DEVICE_ID_PATTERN = re.compile(r"^zube-[0-9a-f]{12}$")

_HEADER_NAME_PATTERN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class CommandValidationError(ValueError):
    """指令文件中的单条指令不符合约束。"""


class MessageTableError(Exception):
    """文案表缺失、结构无效或条目值无效。"""


class MessageKeyNotFound(Exception):
    """文案表中不存在请求的编号。"""


class ImageAssetError(Exception):
    """图片资源缺失、不可读、超限或格式不受支持。"""


class ImageNotFound(Exception):
    """请求的图片名称无效或文件不存在。"""


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _backup_corrupt_file(path: Path) -> None:
    if not path.exists():
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        os.replace(path, backup)
    except OSError:
        logger.warning("Zube 状态文件损坏且无法备份：%s", path)


def device_state_file(state_dir: Path, device_id: str) -> Path:
    if not _DEVICE_ID_PATTERN.match(device_id):
        raise ValueError("device_id 格式无效")
    return state_dir / f"device_{device_id}.json"


def load_device_state(path: Path) -> dict[str, Any]:
    """读取单台设备状态；文件不存在返回空记录，损坏时备份后重置。"""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("device_id"), str):
            raise ValueError("设备状态文件结构无效")
    except (OSError, ValueError, UnicodeDecodeError):
        logger.warning("Zube 状态文件无效，已备份并重置：%s", path)
        _backup_corrupt_file(path)
        return {}
    return raw


def _merge_remote(
    existing: dict[str, Any],
    report: dict[str, Any],
) -> tuple[dict[str, Any], int | None, dict[str, Any] | None]:
    merged = dict(existing.get("remote") or {})
    incoming = report.get("remote")
    if isinstance(incoming, dict):
        for key, value in incoming.items():
            if value is not None:
                merged[key] = value

    rev = merged.get("rev") if isinstance(merged.get("rev"), int) else None
    if isinstance(incoming, dict) and incoming.get("rev") is not None:
        rev = incoming["rev"]
    elif isinstance(report.get("rev"), int):
        rev = report["rev"]
    elif existing.get("rev") is not None:
        rev = existing["rev"]
    if rev is not None:
        merged["rev"] = rev

    last_command = merged.get("last_command")
    if isinstance(incoming, dict) and isinstance(incoming.get("last_command"), dict):
        last_command = incoming["last_command"]
    elif isinstance(report.get("last_command"), dict):
        last_command = report["last_command"]
    elif isinstance(existing.get("last_command"), dict):
        last_command = existing["last_command"]
    if last_command is not None:
        merged["last_command"] = last_command
    return merged, rev, last_command if isinstance(last_command, dict) else None


def _merge_report(
    existing: dict[str, Any],
    report: dict[str, Any],
    source_ip: str | None,
    now_iso: str,
) -> dict[str, Any]:
    device = dict(existing)
    device["device_id"] = report["device_id"]
    if report.get("name") is not None:
        device["name"] = report["name"]
    if report.get("fw") is not None:
        device["fw"] = report["fw"]
    device["last_seen_at"] = now_iso
    if source_ip is not None:
        device["source_ip"] = source_ip
    if report.get("uptime") is not None:
        device["uptime"] = report["uptime"]
    if isinstance(report.get("wifi"), dict):
        device["wifi"] = report["wifi"]

    merged_remote, rev, last_command = _merge_remote(device, report)
    device["remote"] = merged_remote
    if rev is not None:
        device["rev"] = rev
    if last_command is not None:
        device["last_command"] = last_command

    if report.get("heartbeat") is True:
        # 心跳只更新在线信息、remote 容量与指令结果，保留上一次完整上报的 pages 等数据。
        device["last_heartbeat"] = report
    else:
        device["last_report_at"] = now_iso
        device["last_full_report"] = report
    return device


def record_report(
    report: dict[str, Any],
    *,
    source_ip: str | None,
    state_dir: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """把一次完整上报或心跳写入该设备独立的状态文件。"""
    now_iso = (now or datetime.now(timezone.utc)).isoformat()
    path = device_state_file(state_dir, report["device_id"])
    with _lock_for(path):
        existing = load_device_state(path)
        device = _merge_report(existing, report, source_ip, now_iso)
        _atomic_write_json(path, device)
        return device


def _byte_length(value: str) -> int:
    return len(value.encode("utf-8"))


def _required_int(
    mapping: dict[str, Any],
    field: str,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = mapping.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise CommandValidationError(f"{field} 必须是整数")
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise CommandValidationError(f"{field} 不能小于 {minimum}")
        raise CommandValidationError(f"{field} 必须在 {minimum}-{maximum} 之间")
    return value


def _optional_text(
    mapping: dict[str, Any],
    field: str,
    *,
    default: str,
    max_bytes: int,
) -> str:
    value = mapping.get(field, default)
    if value is None:
        value = default
    if not isinstance(value, str):
        raise CommandValidationError(f"{field} 必须是字符串")
    if _byte_length(value) >= max_bytes:
        raise CommandValidationError(f"{field} 必须少于 {max_bytes} 字节")
    return value


def _validate_headers(value: str) -> None:
    if not value.strip():
        return
    lines = value.splitlines()
    if len(lines) > 16:
        raise CommandValidationError("request.headers 最多 16 行")
    for line in lines:
        if ":" not in line:
            raise CommandValidationError("request.headers 每行必须为 Name: Value")
        name, _, header_value = line.partition(":")
        name = name.strip()
        if not name or not _HEADER_NAME_PATTERN.match(name):
            raise CommandValidationError("request.headers 包含非法名称")
        if not header_value.strip():
            raise CommandValidationError("request.headers 每行必须包含值")


def _validate_tag(mapping: dict[str, Any]) -> int:
    return _required_int(mapping, "tag", 1, 255)


def validate_command(command: Any) -> dict[str, Any]:
    """校验并规范化一条下发指令；支持 add_request_page 和 delete_request_page。"""
    if not isinstance(command, dict):
        raise CommandValidationError("指令必须是对象")
    command_type = command.get("type")
    if command_type == "delete_request_page":
        return {"type": "delete_request_page", "tag": _validate_tag(command)}
    if command_type != "add_request_page":
        raise CommandValidationError("当前只支持 add_request_page 和 delete_request_page 指令")

    tag = _validate_tag(command)

    raw_name = command.get("name")
    if raw_name is None:
        name = "请求"
    elif not isinstance(raw_name, str):
        raise CommandValidationError("name 必须是字符串")
    else:
        name = raw_name
    if not 1 <= _byte_length(name) <= 23:
        raise CommandValidationError("name 必须为 1-23 字节")

    enabled = command.get("enabled", True)
    if not isinstance(enabled, bool):
        raise CommandValidationError("enabled 必须是布尔值")

    request = command.get("request")
    if not isinstance(request, dict):
        raise CommandValidationError("request 必须是对象")

    kind = _required_int(request, "kind", 0, 1)
    url = request.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise CommandValidationError("request.url 必须以 http:// 或 https:// 开头")
    if len(url) <= len("https://") or _byte_length(url) >= 320:
        raise CommandValidationError("request.url 必须少于 320 字节")
    method = _required_int(request, "method", 0, 1)
    content_type = _optional_text(request, "contentType", default="", max_bytes=48)
    headers = _optional_text(request, "headers", default="", max_bytes=512)
    _validate_headers(headers)
    body = _optional_text(request, "body", default="", max_bytes=512)
    refresh_min = _required_int(request, "refreshMin", 1, 1440)

    raw_image_limit = request.get("imageLimit", 10)
    if raw_image_limit is None:
        raw_image_limit = 10
    if isinstance(raw_image_limit, bool) or not isinstance(raw_image_limit, int):
        raise CommandValidationError("request.imageLimit 必须是整数")
    if not 1 <= raw_image_limit <= 10:
        raise CommandValidationError("request.imageLimit 必须在 1-10 之间")

    return {
        "type": "add_request_page",
        "tag": tag,
        "name": name,
        "enabled": enabled,
        "request": {
            "kind": kind,
            "url": url,
            "method": method,
            "contentType": content_type,
            "headers": headers,
            "body": body,
            "refreshMin": refresh_min,
            "imageLimit": raw_image_limit,
        },
    }


@dataclass(frozen=True)
class CommandBatch:
    rev: int
    device_ids: frozenset[str] | None  # None 表示面向所有设备
    commands: list[dict[str, Any]]

    def matches(self, device_id: str) -> bool:
        return self.device_ids is None or device_id in self.device_ids


def _target_device_ids(entry: dict[str, Any]) -> frozenset[str] | None:
    raw = entry.get("device_id")
    if raw is None:
        return None
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list) and raw and all(isinstance(v, str) for v in raw):
        values = raw
    else:
        raise CommandValidationError("device_id 必须是非空字符串或非空字符串数组")
    for value in values:
        if not _DEVICE_ID_PATTERN.match(value):
            raise CommandValidationError("device_id 格式无效")
    return frozenset(values)


def _validate_batch(entry: Any) -> CommandBatch:
    if not isinstance(entry, dict):
        raise CommandValidationError("指令条目必须是对象")
    rev = _required_int(entry, "rev", 1)
    target_ids = _target_device_ids(entry)
    has_commands = "commands" in entry
    has_command = "command" in entry
    if has_commands == has_command:
        raise CommandValidationError("每个条目必须且只能包含 command 或 commands 之一")
    if has_command:
        commands = [validate_command(entry["command"])]
    else:
        raw_commands = entry["commands"]
        if not isinstance(raw_commands, list) or not 1 <= len(raw_commands) <= 2:
            raise CommandValidationError("commands 必须包含 1-2 条指令")
        commands = [validate_command(item) for item in raw_commands]
    return CommandBatch(rev=rev, device_ids=target_ids, commands=commands)


def load_command_batches(path: Path) -> list[CommandBatch]:
    """读取并校验指令文件中的批次队列；非法批次跳过并记日志。"""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        logger.error("Zube 指令文件无效，本次不下发指令：%s", path)
        return []
    if not isinstance(raw, list):
        logger.error("Zube 指令文件根节点必须是数组，本次不下发指令：%s", path)
        return []

    batches: list[CommandBatch] = []
    for index, entry in enumerate(raw, start=1):
        try:
            batches.append(_validate_batch(entry))
        except CommandValidationError as error:
            logger.error("Zube 指令文件第 %s 条无效，已跳过：%s", index, error)
    batches.sort(key=lambda item: item.rev)
    return batches


def _remote_page_tags(device: dict[str, Any]) -> set[int] | None:
    report = device.get("last_full_report")
    pages = report.get("pages") if isinstance(report, dict) else None
    if not isinstance(pages, list):
        return None
    tags: set[int] = set()
    for page in pages:
        if not isinstance(page, dict) or page.get("type") != "request":
            continue
        tag = page.get("tag", 0)
        if isinstance(tag, int) and not isinstance(tag, bool) and tag > 0:
            tags.add(tag)
    return tags


def _int_field(mapping: Any, key: str) -> int | None:
    if not isinstance(mapping, dict):
        return None
    value = mapping.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _capacity_can_add(device: dict[str, Any], extra_pages: int) -> bool:
    remote = device.get("remote")
    if isinstance(remote, dict) and remote.get("can_add") is False:
        return False
    report = device.get("last_full_report")
    pages = report.get("pages") if isinstance(report, dict) else None
    remote_count = _int_field(remote, "pages")
    if remote_count is None and isinstance(pages, list):
        remote_count = len(_remote_page_tags(device) or set())
    total_count = _int_field(remote, "total_pages")
    if total_count is None and isinstance(pages, list):
        total_count = len(pages)
    if remote_count is not None and remote_count + extra_pages > MAX_REMOTE_PAGES:
        return False
    if total_count is not None and total_count + extra_pages > MAX_TOTAL_PAGES:
        return False
    return True


def is_batch_blocked_by_capacity(batch: CommandBatch, device: dict[str, Any]) -> bool:
    """同批无删除腾位且新增不存在的新 tag 时，若容量已满则拦截。"""
    if not device or any(cmd["type"] == "delete_request_page" for cmd in batch.commands):
        return False
    add_tags = [cmd["tag"] for cmd in batch.commands if cmd["type"] == "add_request_page"]
    existing_tags = _remote_page_tags(device) or set()
    new_tags = {tag for tag in add_tags if tag not in existing_tags}
    if not new_tags:
        return False
    return not _capacity_can_add(device, extra_pages=len(new_tags))


def select_command(
    path: Path,
    device_id: str,
    device_rev: int,
    device: dict[str, Any] | None = None,
) -> tuple[int, list[dict[str, Any]]] | None:
    """按设备选择 rev 大于设备已处理版本的最小 rev 批次，跳过被容量拦截的批次。"""
    device = device or {}
    for batch in load_command_batches(path):
        if batch.rev <= device_rev or not batch.matches(device_id):
            continue
        if is_batch_blocked_by_capacity(batch, device):
            logger.warning(
                "Zube 设备远程容量已满，跳过批次 rev=%s（device=%s）",
                batch.rev,
                device_id,
            )
            continue
        return batch.rev, batch.commands
    return None


def load_message(path: Path, key: str) -> str:
    """按编号从文案表读取文字；每次请求重新读取文件。"""
    if not path.exists():
        logger.warning("Zube 文案表不存在：%s", path)
        raise MessageTableError("文案表不存在")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        logger.warning("Zube 文案表无效：%s", path)
        raise MessageTableError("文案表无效")
    if not isinstance(raw, dict):
        logger.warning("Zube 文案表根节点必须是对象：%s", path)
        raise MessageTableError("文案表根节点必须是对象")
    if key not in raw:
        raise MessageKeyNotFound(key)
    value = raw[key]
    if not isinstance(value, str):
        logger.warning("Zube 文案表条目值必须是字符串：%s", path)
        raise MessageTableError("文案表条目值必须是字符串")
    return value


def normalize_message(text: str, max_bytes: int = MAX_MESSAGE_BYTES) -> str:
    """规范换行并按 UTF-8 字节上限在字符边界截断。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    encoded = normalized.encode("utf-8")
    if len(encoded) <= max_bytes:
        return normalized
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def detect_image_media_type(data: bytes) -> str | None:
    """根据文件头魔数识别设备支持的图片类型。"""
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"BM"):
        return "image/bmp"
    return None


def resolve_image_path(directory: Path, name: str) -> Path:
    """把图片名称解析为目录内的文件路径，拒绝路径穿越和隐藏文件。"""
    if (
        not name
        or name in {".", ".."}
        or name.startswith(".")
        or "/" in name
        or "\\" in name
        or "\x00" in name
    ):
        raise ImageNotFound("图片名称无效")
    base = directory.resolve()
    candidate = (base / name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as error:
        raise ImageNotFound("图片名称超出目录") from error
    if not candidate.is_file():
        raise ImageNotFound("图片不存在")
    return candidate


def load_named_image(directory: Path, name: str) -> tuple[bytes, str]:
    """按名称读取图片资源并校验大小与格式；每次请求重新读取文件。"""
    path = resolve_image_path(directory, name)
    try:
        data = path.read_bytes()
    except OSError as error:
        logger.warning("Zube 图片资源不可读：%s（%s）", path, error)
        raise ImageAssetError("图片资源不可读") from error
    if not data:
        logger.warning("Zube 图片资源为空：%s", path)
        raise ImageAssetError("图片资源为空")
    if len(data) > MAX_IMAGE_BYTES:
        logger.warning("Zube 图片资源超过大小限制：%s", path)
        raise ImageAssetError("图片资源超过大小限制")
    media_type = detect_image_media_type(data)
    if media_type is None:
        logger.warning("Zube 图片资源格式不受支持：%s", path)
        raise ImageAssetError("图片资源格式不受支持")
    return data, media_type
