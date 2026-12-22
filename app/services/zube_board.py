"""Zube 留言板 JSON 读取、240×240 图片绘制与内存缓存。"""

from __future__ import annotations

import io
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

BOARD_SIZE = 240
HEADER_HEIGHT = 42
PADDING_X = 12
CONTENT_TOP = HEADER_HEIGHT + 8
CONTENT_BOTTOM_PADDING = 10
TITLE_FONT_SIZE = 20
BODY_FONT_SIZE = 16
LINE_HEIGHT = 22
DEFAULT_TITLE = "留言板"
EMPTY_TEXT = "暂无留言"
ELLIPSIS = "…"

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
)


class BoardFormatError(ValueError):
    """留言板 JSON 缺失、结构无效或字段类型错误。"""


class BoardUnavailable(Exception):
    """留言板暂时无法提供图片。"""


@dataclass(frozen=True)
class BoardContent:
    title: str
    messages: tuple[str, ...]


@dataclass
class _CacheEntry:
    checked_at: float
    content: BoardContent
    png: bytes


_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str], _CacheEntry] = {}


def parse_board_content(raw: bytes) -> BoardContent:
    """解析留言板 JSON，要求根节点为对象且 messages 为字符串数组。"""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise BoardFormatError("留言板 JSON 无效") from error
    if not isinstance(payload, dict):
        raise BoardFormatError("留言板根节点必须是对象")

    title = payload.get("title", DEFAULT_TITLE)
    if title is None:
        title = DEFAULT_TITLE
    if not isinstance(title, str):
        raise BoardFormatError("留言板 title 必须是字符串")
    title = title.strip() or DEFAULT_TITLE

    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list):
        raise BoardFormatError("留言板 messages 必须是数组")
    messages: list[str] = []
    for item in raw_messages:
        if not isinstance(item, str):
            raise BoardFormatError("留言板 messages 条目必须是字符串")
        text = item.strip()
        if text:
            messages.append(text)

    return BoardContent(title=title, messages=tuple(messages))


def load_board_content(path: Path) -> BoardContent:
    """读取并解析留言板文件。"""
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise BoardFormatError("留言板文件不可读") from error
    return parse_board_content(raw)


def _find_font_path(font_path: str | None) -> str | None:
    candidates: list[str] = []
    if font_path:
        candidates.append(font_path)
    candidates.extend(_FONT_CANDIDATES)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _load_font(
    font_path: str | None,
    size: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path and not Path(font_path).is_file():
        logger.warning("Zube 留言板字体不存在，尝试自动查找：%s", font_path)
    resolved = _find_font_path(font_path)
    if resolved is not None:
        try:
            return ImageFont.truetype(resolved, size)
        except OSError:
            logger.warning("Zube 留言板字体加载失败，尝试自动查找：%s", resolved)
    else:
        logger.warning("未找到可用中文字体，留言板使用默认字体")
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> int:
    if not text:
        return 0
    try:
        return int(draw.textlength(text, font=font))
    except AttributeError:
        bbox = draw.textbbox((0, 0), text, font=font)
        return bbox[2] - bbox[0]


def _truncate_to_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
    ellipsis: str = ELLIPSIS,
) -> str:
    if _text_width(draw, text, font) <= max_width:
        return text
    if _text_width(draw, ellipsis, font) >= max_width:
        return ellipsis
    result = ""
    for char in text:
        if _text_width(draw, result + char + ellipsis, font) > max_width:
            break
        result += char
    return result + ellipsis


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    max_width: int,
) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            candidate = current + char
            if current and _text_width(draw, candidate, font) > max_width:
                lines.append(current)
                current = char
            else:
                current = candidate
        lines.append(current)
    return lines


def render_board(content: BoardContent, font_path: str | None = None) -> bytes:
    """把留言内容绘制成 240×240 PNG。"""
    image = Image.new("RGB", (BOARD_SIZE, BOARD_SIZE), "#FBF7EE")
    draw = ImageDraw.Draw(image)
    title_font = _load_font(font_path, TITLE_FONT_SIZE)
    body_font = _load_font(font_path, BODY_FONT_SIZE)

    draw.rectangle((0, 0, BOARD_SIZE, HEADER_HEIGHT), fill="#2F5D50")
    content_width = BOARD_SIZE - 2 * PADDING_X
    title = _truncate_to_width(draw, content.title, title_font, content_width)
    title_width = _text_width(draw, title, title_font)
    title_bbox = draw.textbbox((0, 0), title, font=title_font)
    title_height = title_bbox[3] - title_bbox[1]
    title_y = (HEADER_HEIGHT - title_height) // 2 - title_bbox[1]
    draw.text(
        ((BOARD_SIZE - title_width) // 2, title_y),
        title,
        font=title_font,
        fill="#FFFFFF",
    )

    available_height = BOARD_SIZE - CONTENT_TOP - CONTENT_BOTTOM_PADDING
    max_lines = max(1, available_height // LINE_HEIGHT)
    bullet = "•"
    bullet_width = _text_width(draw, bullet + " ", body_font)

    lines: list[tuple[bool, str]] = []
    for message in content.messages:
        wrapped = _wrap_text(
            draw,
            message,
            body_font,
            content_width - bullet_width,
        )
        for index, line_text in enumerate(wrapped):
            lines.append((index == 0, line_text))

    if not lines:
        empty_width = _text_width(draw, EMPTY_TEXT, body_font)
        empty_y = CONTENT_TOP + (available_height - LINE_HEIGHT) // 2
        draw.text(
            ((BOARD_SIZE - empty_width) // 2, empty_y),
            EMPTY_TEXT,
            font=body_font,
            fill="#888888",
        )
    else:
        overflow = len(lines) > max_lines
        displayed = lines[: max_lines - 1] if overflow else lines
        y = CONTENT_TOP
        for is_first, line_text in displayed:
            if is_first:
                draw.text(
                    (PADDING_X, y),
                    bullet,
                    font=body_font,
                    fill="#2F5D50",
                )
            draw.text(
                (PADDING_X + bullet_width, y),
                line_text,
                font=body_font,
                fill="#222222",
            )
            y += LINE_HEIGHT
        if overflow:
            draw.text(
                (PADDING_X, y),
                ELLIPSIS,
                font=body_font,
                fill="#666666",
            )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def reset_board_cache() -> None:
    """清空留言板缓存，供测试使用。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def get_board_image(
    path: Path,
    *,
    refresh_seconds: int = 60,
    font_path: str | None = None,
    now: float | None = None,
) -> bytes:
    """返回留言板 PNG；检查间隔内复用缓存，JSON 内容未变化时不重新绘制。"""
    cache_key = (str(path.resolve()), font_path or "")
    current = monotonic() if now is None else now
    interval = max(0, int(refresh_seconds))

    with _CACHE_LOCK:
        entry = _CACHE.get(cache_key)
        if entry is not None and current - entry.checked_at < interval:
            return entry.png

        try:
            content = load_board_content(path)
        except BoardFormatError as error:
            logger.warning("Zube 留言板不可用：%s（%s）", path, error)
            if entry is not None:
                entry.checked_at = current
                return entry.png
            raise BoardUnavailable("留言板暂不可用") from error

        if entry is not None and entry.content == content:
            entry.checked_at = current
            return entry.png

        try:
            png = render_board(content, font_path=font_path)
        except Exception as error:  # noqa: BLE001 - 绘制失败时保留旧图
            logger.warning("Zube 留言板绘制失败：%s（%s）", path, error)
            if entry is not None:
                entry.checked_at = current
                return entry.png
            raise BoardUnavailable("留言板暂不可用") from error

        _CACHE[cache_key] = _CacheEntry(
            checked_at=current,
            content=content,
            png=png,
        )
        return png
