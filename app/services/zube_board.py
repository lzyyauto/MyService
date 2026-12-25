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
PADDING_X = 14
TITLE_Y = 8
CONTENT_TOP = 58
CONTENT_BOTTOM_PADDING = 10
TITLE_FONT_SIZE = 26
BODY_FONT_SIZE = 19
LINE_HEIGHT = 26
MESSAGE_GAP = 4
DIVIDER_Y = 46
DEFAULT_TITLE = "留言板"
EMPTY_TEXT = "暂无留言"
ELLIPSIS = "…"

_BACKGROUND_COLOR = "#000000"
_TITLE_COLOR = "#FFFFFF"
_BODY_COLOR = "#F5F5F5"
_EMPTY_COLOR = "#888888"
_ELLIPSIS_COLOR = "#CCCCCC"
_DIVIDER_COLORS = ("#FF8FAB", "#FFD966", "#7DF9FF", "#A0FF9E")
_SPARKLE_COLOR = "#FFD966"
_SPARKLE_SMALL_COLOR = "#FF8FAB"

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/zcool/ZCOOLKuaiLe-Regular.ttf",
    "/usr/local/share/fonts/ZCOOLKuaiLe-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/Supplemental/Yuanti.ttc",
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
    # 原文已超宽，至少省略最后一个字符，无需再测整段原文加省略号。
    for end in range(1, len(text)):
        if _text_width(draw, text[:end] + ellipsis, font) > max_width:
            return text[:end - 1] + ellipsis
    return text[:-1] + ellipsis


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


def _draw_star(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    color: str,
) -> None:
    inner = radius * 0.28
    points = [
        (cx, cy - radius),
        (cx + inner, cy - inner),
        (cx + radius, cy),
        (cx + inner, cy + inner),
        (cx, cy + radius),
        (cx - inner, cy + inner),
        (cx - radius, cy),
        (cx - inner, cy - inner),
    ]
    draw.polygon(
        [(int(round(x)), int(round(y))) for x, y in points],
        fill=color,
    )


def _draw_divider(draw: ImageDraw.ImageDraw) -> None:
    """绘制标题下方的四色分隔线。"""
    start_x = PADDING_X
    end_x = BOARD_SIZE - PADDING_X
    segment_width = (end_x - start_x) / len(_DIVIDER_COLORS)
    for index, color in enumerate(_DIVIDER_COLORS):
        x0 = int(start_x + index * segment_width)
        x1 = int(start_x + (index + 1) * segment_width)
        draw.line((x0, DIVIDER_Y, x1, DIVIDER_Y), fill=color, width=3)
        draw.ellipse(
            (x0 - 1, DIVIDER_Y - 2, x0 + 2, DIVIDER_Y + 1),
            fill=color,
        )
        draw.ellipse(
            (x1 - 2, DIVIDER_Y - 2, x1 + 1, DIVIDER_Y + 1),
            fill=color,
        )


def render_board(content: BoardContent, font_path: str | None = None) -> bytes:
    """把留言内容绘制成 240×240 黑底 PNG。"""
    image = Image.new("RGB", (BOARD_SIZE, BOARD_SIZE), _BACKGROUND_COLOR)
    draw = ImageDraw.Draw(image)
    title_font = _load_font(font_path, TITLE_FONT_SIZE)
    body_font = _load_font(font_path, BODY_FONT_SIZE)

    _draw_star(draw, 222, 20, 6, _SPARKLE_COLOR)
    _draw_star(draw, 207, 34, 3, _SPARKLE_SMALL_COLOR)
    _draw_divider(draw)

    content_width = BOARD_SIZE - 2 * PADDING_X
    title = _truncate_to_width(
        draw,
        content.title,
        title_font,
        content_width - 44,
    )
    draw.text(
        (PADDING_X, TITLE_Y),
        title,
        font=title_font,
        fill=_TITLE_COLOR,
        stroke_width=1,
        stroke_fill=_TITLE_COLOR,
    )

    available_height = BOARD_SIZE - CONTENT_TOP - CONTENT_BOTTOM_PADDING
    lines: list[tuple[int, str]] = []
    for message_index, message in enumerate(content.messages):
        wrapped = _wrap_text(draw, message, body_font, content_width)
        for line_index, line_text in enumerate(wrapped):
            gap = MESSAGE_GAP if message_index > 0 and line_index == 0 else 0
            lines.append((gap, line_text))

    if not lines:
        empty_width = _text_width(draw, EMPTY_TEXT, body_font)
        empty_y = CONTENT_TOP + (available_height - LINE_HEIGHT) // 2
        draw.text(
            ((BOARD_SIZE - empty_width) // 2, empty_y),
            EMPTY_TEXT,
            font=body_font,
            fill=_EMPTY_COLOR,
            stroke_width=1,
            stroke_fill=_EMPTY_COLOR,
        )
    else:
        total_height = sum(LINE_HEIGHT + gap for gap, _ in lines)
        overflow = total_height > available_height
        budget = available_height - LINE_HEIGHT if overflow else available_height
        y = CONTENT_TOP
        used_height = 0
        for gap, line_text in lines:
            cost = gap + LINE_HEIGHT
            if used_height + cost > budget:
                break
            y += gap
            if line_text:
                draw.text(
                    (PADDING_X, y),
                    line_text,
                    font=body_font,
                    fill=_BODY_COLOR,
                    stroke_width=1,
                    stroke_fill=_BODY_COLOR,
                )
            y += LINE_HEIGHT
            used_height += cost

        if overflow:
            draw.text(
                (PADDING_X, y),
                ELLIPSIS,
                font=body_font,
                fill=_ELLIPSIS_COLOR,
                stroke_width=1,
                stroke_fill=_ELLIPSIS_COLOR,
            )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def invalidate_board_cache(path: Path | None = None) -> None:
    """清除指定留言板文件（或全部留言板）的内存缓存，使下次请求立即重绘。"""
    with _CACHE_LOCK:
        if path is None:
            _CACHE.clear()
            return
        target = str(path.resolve())
        for key in [key for key in _CACHE if key[0] == target]:
            del _CACHE[key]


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
