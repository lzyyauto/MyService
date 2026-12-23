import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.api.v1.endpoints.zube import router as zube_router
from app.core.config import settings
from app.services import zube_board
from app.services.zube_board import (
    BoardFormatError,
    BoardUnavailable,
    get_board_image,
    parse_board_content,
    render_board,
    reset_board_cache,
)


@pytest.fixture(autouse=True)
def _clear_board_cache():
    reset_board_cache()
    yield
    reset_board_cache()


def _write_board(path: Path, payload) -> None:
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )


def _client(monkeypatch, tmp_path) -> TestClient:
    monkeypatch.setattr(settings, "ZUBE_BOARD_PATH", str(tmp_path / "board.json"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_REFRESH_SECONDS", 60)
    monkeypatch.setattr(settings, "ZUBE_BOARD_FONT_PATH", None)
    test_app = FastAPI()
    test_app.include_router(zube_router, prefix="/api/zube")
    return TestClient(test_app)


def test_parse_board_content_defaults_and_filters() -> None:
    content = parse_board_content(
        json.dumps(
            {
                "messages": ["  第一条  ", "", "   ", "第二条"],
            },
            ensure_ascii=False,
        ).encode("utf-8")
    )

    assert content.title == "留言板"
    assert content.messages == ("第一条", "第二条")


def test_parse_board_content_uses_custom_title() -> None:
    content = parse_board_content(
        json.dumps(
            {"title": "今日留言", "messages": ["你好"]},
            ensure_ascii=False,
        ).encode("utf-8")
    )

    assert content.title == "今日留言"
    assert content.messages == ("你好",)


@pytest.mark.parametrize(
    "raw",
    [
        b"{broken",
        b"[]",
        json.dumps({"title": 1, "messages": []}).encode(),
        json.dumps({"messages": "not-a-list"}).encode(),
        json.dumps({"messages": ["ok", 2]}).encode(),
        json.dumps({"title": "x"}).encode(),
    ],
)
def test_parse_board_content_rejects_invalid_payload(raw) -> None:
    with pytest.raises(BoardFormatError):
        parse_board_content(raw)


def test_render_board_returns_240_png() -> None:
    png = render_board(
        zube_board.BoardContent(
            title="留言板",
            messages=("第一条留言", "第二条留言"),
        )
    )

    image = Image.open(io.BytesIO(png))
    assert image.format == "PNG"
    assert image.size == (240, 240)
    assert image.mode == "RGB"
    assert image.getpixel((0, 0)) == (0, 0, 0)
    assert len(png) < 1572864


def test_render_board_handles_empty_and_long_content() -> None:
    empty = render_board(zube_board.BoardContent(title="留言板", messages=()))
    long_content = render_board(
        zube_board.BoardContent(
            title="非常非常非常非常非常非常非常长的留言板标题",
            messages=tuple(f"第 {index} 条留言内容很长很长很长" for index in range(20)),
        )
    )

    for png in (empty, long_content):
        image = Image.open(io.BytesIO(png))
        assert image.size == (240, 240)
    assert empty != long_content


def test_get_board_image_reuses_cache_and_skips_unchanged_render(
    monkeypatch,
    tmp_path,
) -> None:
    board_path = tmp_path / "board.json"
    _write_board(board_path, {"title": "留言板", "messages": ["第一条"]})
    calls = 0
    original_render = zube_board.render_board

    def counting_render(content, font_path=None):
        nonlocal calls
        calls += 1
        return original_render(content, font_path=font_path)

    monkeypatch.setattr(zube_board, "render_board", counting_render)

    first = get_board_image(board_path, refresh_seconds=60, now=0)
    assert calls == 1

    # 检查间隔内即使文件变化也不重新读取。
    _write_board(board_path, {"title": "留言板", "messages": ["第二条"]})
    assert get_board_image(board_path, refresh_seconds=60, now=30) == first
    assert calls == 1

    # 间隔后读取到新内容，重新绘制。
    second = get_board_image(board_path, refresh_seconds=60, now=61)
    assert calls == 2
    assert second != first

    # 间隔后内容没有变化，只更新时间，不重新绘制。
    assert get_board_image(board_path, refresh_seconds=60, now=122) == second
    assert calls == 2

    # 只改标题也会触发重新绘制。
    _write_board(board_path, {"title": "新标题", "messages": ["第二条"]})
    third = get_board_image(board_path, refresh_seconds=60, now=183)
    assert calls == 3
    assert third != second


def test_get_board_image_keeps_last_valid_on_invalid_json(tmp_path) -> None:
    board_path = tmp_path / "board.json"
    _write_board(board_path, {"messages": ["第一条"]})
    valid = get_board_image(board_path, refresh_seconds=60, now=0)

    _write_board(board_path, "{broken")
    assert get_board_image(board_path, refresh_seconds=60, now=61) == valid

    board_path.unlink()
    assert get_board_image(board_path, refresh_seconds=60, now=122) == valid


def test_get_board_image_missing_file_raises_unavailable(tmp_path) -> None:
    with pytest.raises(BoardUnavailable):
        get_board_image(tmp_path / "board.json", refresh_seconds=60, now=0)


def test_board_endpoint_returns_png_and_headers(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_board(tmp_path / "board.json", {"messages": ["你好", "世界"]})

    get_response = client.get("/api/zube/board")
    post_response = client.post("/api/zube/board")
    head_response = client.head("/api/zube/board")

    assert get_response.status_code == 200
    assert get_response.headers["content-type"] == "image/png"
    assert get_response.headers["cache-control"] == "no-store"
    assert get_response.headers["content-length"] == str(len(get_response.content))
    image = Image.open(io.BytesIO(get_response.content))
    assert image.size == (240, 240)

    assert post_response.status_code == 200
    assert post_response.content == get_response.content

    assert head_response.status_code == 200
    assert head_response.content == b""
    assert head_response.headers["content-type"] == "image/png"
    assert head_response.headers["content-length"] == get_response.headers["content-length"]


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "[]",
        json.dumps({"messages": "not-a-list"}),
        json.dumps({"messages": [1, 2]}),
    ],
)
def test_board_endpoint_invalid_json_returns_503_without_path(
    monkeypatch,
    tmp_path,
    content,
) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_board(tmp_path / "board.json", content)

    response = client.get("/api/zube/board")

    assert response.status_code == 503
    assert response.json() == {"detail": "留言板暂不可用"}
    assert str(tmp_path) not in response.text


def test_board_endpoint_missing_file_returns_503(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.get("/api/zube/board")

    assert response.status_code == 503
    assert response.json() == {"detail": "留言板暂不可用"}


def test_board_endpoint_keeps_last_image_when_json_becomes_invalid(
    monkeypatch,
    tmp_path,
) -> None:
    client = _client(monkeypatch, tmp_path)
    board_path = tmp_path / "board.json"
    _write_board(board_path, {"messages": ["第一条"]})
    monkeypatch.setattr(zube_board, "monotonic", lambda: 0.0)
    first = client.get("/api/zube/board")
    assert first.status_code == 200

    _write_board(board_path, "{broken")
    monkeypatch.setattr(zube_board, "monotonic", lambda: 1000.0)

    second = client.get("/api/zube/board")

    assert second.status_code == 200
    assert second.content == first.content


def test_null_title_and_blank_paragraphs_preserve_layout():
    content = parse_board_content(b'{"title":null,"messages":["first\\n\\nlast"]}')
    assert content.title == zube_board.DEFAULT_TITLE
    assert zube_board._wrap_text(None, "\n", None, 10) == ["", ""]
    with Image.open(io.BytesIO(render_board(content))) as image:
        assert image.size == (240, 240)


def test_font_selection_and_fallback_without_system_fonts(monkeypatch, tmp_path):
    path = tmp_path / "test.ttf"
    monkeypatch.setattr(zube_board, "_FONT_CANDIDATES", ())
    fallback = object()
    monkeypatch.setattr(zube_board.ImageFont, "load_default", lambda: fallback)
    assert zube_board._load_font(str(path), 18) is fallback

    path.touch()
    font = object()
    load = MagicMock(side_effect=[font, OSError("broken font")])
    monkeypatch.setattr(zube_board.ImageFont, "truetype", load)
    assert zube_board._load_font(str(path), 18) is font
    load.assert_called_once_with(str(path), 18)
    assert zube_board._load_font(str(path), 18) is fallback


def test_text_bounds_without_textlength():
    class Draw:
        def textbbox(self, origin, text, font):
            return (2, 1, 2 + len(text) * 8, 10)

    draw = Draw()
    assert zube_board._text_width(draw, "", None) == 0
    assert zube_board._text_width(draw, "AB", None) == 16
    assert zube_board._truncate_to_width(draw, "ABC", None, 8) == "…"
    assert zube_board._truncate_to_width(draw, "ABC", None, 16) == "A…"


def test_failed_render_preserves_last_good_image_until_retry(tmp_path, monkeypatch):
    path = tmp_path / "board.json"
    _write_board(path, {"messages": ["old"]})
    render = MagicMock(side_effect=[OSError(), b"old-png", OSError(), b"new-png"])
    monkeypatch.setattr(zube_board, "render_board", render)
    with pytest.raises(BoardUnavailable):
        get_board_image(path, now=0)
    assert get_board_image(path, now=1) == b"old-png"
    _write_board(path, {"messages": ["new"]})
    assert get_board_image(path, now=61) == b"old-png"
    assert get_board_image(path, now=120) == b"old-png"
    assert get_board_image(path, now=121) == b"new-png"
    assert render.call_count == 4


def test_title_only_replaces_wide_final_character():
    class Draw:
        def textlength(self, text, font):
            return sum(16 if char == "宽" else 8 for char in text)

    assert zube_board._truncate_to_width(Draw(), "AB宽", None, 24) == "AB…"
    assert zube_board._truncate_to_width(Draw(), "宽", None, 12) == "…"
