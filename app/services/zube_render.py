"""Zube 240×240 内容图片绘制与外部图片处理。"""

from __future__ import annotations

import io
import re
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from app.services.zube_board import (
    BOARD_SIZE,
    _load_font,
    _text_width,
    _truncate_to_width,
    _wrap_text,
)

COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


class RenderError(Exception):
    """图片渲染参数或源图片内容无效。"""


def _color(value: Any, default: str) -> str:
    if value is None or value == "":
        return default
    if not isinstance(value, str) or not COLOR_PATTERN.match(value):
        raise RenderError(f"颜色格式无效：{value!r}（应为 #RRGGBB）")
    return value


def _int_between(value: Any, default: int, minimum: int, maximum: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise RenderError("数值字段必须是整数")
    if not minimum <= value <= maximum:
        raise RenderError(f"数值必须在 {minimum}-{maximum} 之间")
    return value


def _draw_text_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    *,
    box: tuple[int, int, int, int],
    line_height: int,
    fill: str,
    align: str,
) -> None:
    left, top, right, bottom = box
    max_width = right - left
    lines = _wrap_text(draw, text, font, max_width) if text else []
    if not lines:
        return

    visible_count = max(1, (bottom - top) // line_height)
    overflow = len(lines) > visible_count
    shown = lines[:visible_count]
    if overflow and shown:
        shown[-1] = _truncate_to_width(draw, shown[-1] + "…", font, max_width)

    for index, line in enumerate(shown):
        x = left
        if align == "center":
            x = left + max(0, (max_width - _text_width(draw, line, font)) // 2)
        elif align == "right":
            x = right - _text_width(draw, line, font)
        draw.text((x, top + index * line_height), line, font=font, fill=fill)


def _draw_bottom_watermark(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: Any,
    color: str,
) -> None:
    clean = " ".join(text.split())
    if not clean:
        return
    max_width = BOARD_SIZE - 20
    label = _truncate_to_width(draw, clean, font, max_width - 8)
    width = _text_width(draw, label, font)
    bar_height = 30
    top = BOARD_SIZE - bar_height
    draw.rectangle((0, top, BOARD_SIZE, BOARD_SIZE), fill="#000000")
    draw.text(((BOARD_SIZE - width) // 2, top + 3), label, font=font, fill=color)


def render_text_image(
    text: str,
    render_options: dict[str, Any] | None = None,
    *,
    font_path: str | None = None,
) -> bytes:
    """把文字内容绘制成一张 240×240 的 PNG。"""
    opts = render_options or {}
    template = opts.get("template") or "card"
    if template not in {"card", "poster"}:
        raise RenderError("模板只支持 card 或 poster")
    align = opts.get("align") or "left"
    if align not in {"left", "center", "right"}:
        raise RenderError("对齐方式只支持 left、center、right")

    bg = _color(opts.get("bgColor"), "#000000")
    fg = _color(opts.get("fgColor"), "#FFFFFF")
    accent = _color(opts.get("accentColor"), "#7DF9FF")
    font_size = _int_between(opts.get("fontSize"), 26, 14, 48)
    title_size = _int_between(opts.get("titleFontSize"), 22, 14, 32)
    title = opts.get("title") or ""
    if not isinstance(title, str):
        raise RenderError("标题必须是字符串")

    image = Image.new("RGB", (BOARD_SIZE, BOARD_SIZE), bg)
    draw = ImageDraw.Draw(image)
    font = _load_font(font_path, font_size)

    if template == "card":
        draw.rectangle((0, 0, BOARD_SIZE, 6), fill=accent)
        top = 20
        if title.strip():
            title_font = _load_font(font_path, title_size)
            heading = _truncate_to_width(draw, title.strip(), title_font, BOARD_SIZE - 28)
            draw.text((14, 18), heading, font=title_font, fill=accent)
            draw.line((14, 50, BOARD_SIZE - 14, 50), fill=accent, width=2)
            top = 62
        _draw_text_block(
            draw,
            text,
            font,
            box=(14, top, BOARD_SIZE - 14, BOARD_SIZE - 14),
            line_height=int(font_size * 1.38),
            fill=fg,
            align=align,
        )
    else:
        draw.rectangle((0, BOARD_SIZE - 6, BOARD_SIZE, BOARD_SIZE), fill=accent)
        _draw_text_block(
            draw,
            text,
            font,
            box=(14, 16, BOARD_SIZE - 14, BOARD_SIZE - 16),
            line_height=int(font_size * 1.38),
            fill=fg,
            align="center" if align == "left" else align,
        )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def render_external_image(
    data: bytes,
    *,
    watermark: str = "",
    accent_color: str = "#7DF9FF",
    font_path: str | None = None,
) -> bytes:
    """把外部图片居中裁切缩放为 240×240 RGB PNG，可叠加底部文字条。"""
    try:
        source = Image.open(io.BytesIO(data))
        rgb = source.convert("RGB")
        fitted = ImageOps.fit(rgb, (BOARD_SIZE, BOARD_SIZE), method=Image.Resampling.LANCZOS)
    except Exception as error:  # noqa: BLE001 - 上游图片格式异常统一转为 RenderError
        raise RenderError("外部图片无法解析或格式不受支持") from error

    if watermark and watermark.strip():
        accent = _color(accent_color, "#7DF9FF")
        draw = ImageDraw.Draw(fitted)
        _draw_bottom_watermark(draw, watermark, _load_font(font_path, 18), accent)

    buffer = io.BytesIO()
    fitted.save(buffer, format="PNG")
    return buffer.getvalue()
