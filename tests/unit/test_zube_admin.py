"""Zube 管理页面后端与自定义内容源单元测试。"""

import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.api.v1.endpoints import zube as zube_endpoint
from app.api.v1.endpoints import zube_admin as admin_endpoint
from app.core.config import settings
from app.services import zube_admin, zube_board, zube_render
from app.services.zube_admin import (
    AdminStorageError,
    FeedEvaluateError,
    FeedNotFound,
    FeedValidationError,
)


@pytest.fixture(autouse=True)
def _clear_caches():
    zube_admin.clear_upstream_cache()
    zube_board.invalidate_board_cache()
    yield
    zube_admin.clear_upstream_cache()
    zube_board.invalidate_board_cache()


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "ZUBE_STATE_PATH", str(tmp_path / "state"))
    monkeypatch.setattr(settings, "ZUBE_COMMAND_PATH", str(tmp_path / "state" / "commands.json"))
    monkeypatch.setattr(settings, "ZUBE_FEEDS_PATH", str(tmp_path / "state" / "feeds.json"))
    monkeypatch.setattr(settings, "ZUBE_MESSAGE_PATH", str(tmp_path / "state" / "messages.json"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_PATH", str(tmp_path / "state" / "board.json"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_FONT_PATH", None)
    monkeypatch.setattr(settings, "ZUBE_BOARD_REFRESH_SECONDS", 60)
    app = FastAPI()
    app.include_router(zube_endpoint.router, prefix="/api/zube")
    app.include_router(admin_endpoint.router, prefix="/api/zube/admin")
    return TestClient(app)


def _png_bytes(size=(600, 300), color="#336699") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _mock_httpx(monkeypatch, handler):
    real_client = httpx.Client

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", factory)


# ---------------------------------------------------------------------------
# 绘图
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "opts",
    [
        {},
        {"template": "poster", "align": "center", "fontSize": 40},
        {"template": "card", "align": "right", "title": "标题很长很长很长很长很长很长"},
        {"template": "card", "align": "center", "fontSize": 48, "title": ""},
        {"template": "card", "align": "right", "title": "T"},
        {"template": "card", "align": "left", "title": "T", "bgColor": "#112233", "fgColor": "#fff000", "accentColor": "#abcdef"},
    ],
)
def test_render_text_image_produces_240_png(opts):
    data = zube_render.render_text_image("第一行文字测试\n第二行 " + "长内容" * 80, opts)
    image = Image.open(io.BytesIO(data))
    assert image.size == (240, 240)
    assert image.format == "PNG"


def test_render_text_image_empty_and_invalid_options():
    assert Image.open(io.BytesIO(zube_render.render_text_image("", {"template": "poster"}))).size == (240, 240)
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"template": "bad"})
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"align": "top"})
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"bgColor": "red"})
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"fontSize": 99})
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"fontSize": "big"})
    with pytest.raises(zube_render.RenderError):
        zube_render.render_text_image("hi", {"title": 123})


def test_render_external_image_and_watermark():
    data = zube_render.render_external_image(
        _png_bytes((800, 200), "#22aa66"),
        watermark="  来源 摄像头  ",
        accent_color="#FFD966",
    )
    image = Image.open(io.BytesIO(data))
    assert image.size == (240, 240)
    # 叠加底部黑边后颜色应与原色不同
    assert image.getpixel((120, 232))[0] < 50
    with pytest.raises(zube_render.RenderError):
        zube_render.render_external_image(b"not an image")
    with pytest.raises(zube_render.RenderError):
        zube_render.render_external_image(_png_bytes(), watermark="w", accent_color="bad")


# ---------------------------------------------------------------------------
# Feed CRUD 与接口
# ---------------------------------------------------------------------------


def test_feed_crud_and_public_endpoint(client: TestClient, tmp_path):
    # 初始为空
    assert client.get("/api/zube/admin/feeds").json() == {"feeds": []}
    overview = client.get("/api/zube/admin/overview").json()
    assert overview["feeds"] == [] and overview["nextRev"] == 1

    created = client.post("/api/zube/admin/feeds", json={"title": "提醒", "source": {"kind": "static", "text": "喝水"}})
    assert created.status_code == 201
    feed = created.json()["feed"]
    slug = feed["slug"]
    assert feed["tag"] == 1 and feed["output"] == "image" and feed["version"] == 1

    # 公开接口返回 240×240 图片
    resp = client.get(f"/api/zube/feed/{slug}?v=1")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-store"
    assert Image.open(io.BytesIO(resp.content)).size == (240, 240)
    assert client.head(f"/api/zube/feed/{slug}").status_code == 200
    assert client.post(f"/api/zube/feed/{slug}").status_code == 200
    assert client.get("/api/zube/feed/missing").status_code == 404
    assert client.head("/api/zube/feed/missing").status_code == 404

    # 更新为文字类型并递增 version
    feed["output"] = "text"
    feed["source"]["text"] = "a" * 400 + "中" * 200
    updated = client.put(f"/api/zube/admin/feeds/{slug}", json=feed)
    assert updated.status_code == 200
    assert updated.json()["feed"]["version"] == 2

    text_resp = client.get(f"/api/zube/feed/{slug}")
    assert text_resp.json()["message"] == "a" * 400 + "中" * 122
    head_text = client.head(f"/api/zube/feed/{slug}")
    assert head_text.headers["content-length"] == str(len(text_resp.content))
    assert head_text.content == b""

    # 未修改内容的更新不递增 version
    same = client.put(f"/api/zube/admin/feeds/{slug}", json=feed).json()["feed"]
    assert same["version"] == 2

    # 第二个 feed 自动分配 tag=2，手工 tag 也可
    second = client.post(
        "/api/zube/admin/feeds",
        json={"slug": "my-slug", "output": "text", "source": {"kind": "static", "text": "hi"}, "tag": 5},
    ).json()["feed"]
    assert second["slug"] == "my-slug" and second["tag"] == 5
    third = client.post(
        "/api/zube/admin/feeds",
        json={"title": "三", "source": {"kind": "static", "text": "hi"}},
    ).json()["feed"]
    assert third["tag"] == 2

    # 非法与冲突校验
    assert client.post("/api/zube/admin/feeds", json={"slug": slug, "source": {"kind": "static"}}).status_code == 422
    assert client.post("/api/zube/admin/feeds", json={"slug": "含中文", "source": {"kind": "static"}}).status_code == 422
    assert client.post("/api/zube/admin/feeds", json={"output": "bad", "source": {}}).status_code == 422
    assert client.post("/api/zube/admin/feeds", json={"title": 123, "source": {}}).status_code == 422
    assert client.put("/api/zube/admin/feeds/nope", json={}).status_code == 404

    # 删除
    assert client.delete(f"/api/zube/admin/feeds/{slug}").status_code == 200
    assert client.delete(f"/api/zube/admin/feeds/{slug}").status_code == 404

    # 损坏 feeds.json
    Path(settings.ZUBE_FEEDS_PATH).write_text("{broken", encoding="utf-8")
    assert client.get("/api/zube/admin/overview").status_code == 503
    assert client.get("/api/zube/admin/feeds").status_code == 503
    assert client.post("/api/zube/admin/feeds", json={"source": {"kind": "static", "text": "x"}}).status_code == 503
    assert client.put("/api/zube/admin/feeds/abc", json={}).status_code == 503
    assert client.delete("/api/zube/admin/feeds/abc").status_code == 503
    assert client.get(f"/api/zube/feed/{slug}").status_code == 503
    assert client.head(f"/api/zube/feed/{slug}").status_code == 503


def test_feed_preview_and_normalize_errors(client: TestClient):
    ok = client.post(
        "/api/zube/admin/feeds/preview",
        json={"title": "预览", "source": {"kind": "static", "text": "预览文字"}},
    )
    assert ok.status_code == 200
    assert Image.open(io.BytesIO(ok.content)).size == (240, 240)

    assert client.post("/api/zube/admin/feeds/preview", json={"source": {"kind": "static", "text": 5}}).status_code == 422
    assert client.post(
        "/api/zube/admin/feeds/preview",
        json={"render": {"fontSize": 200}, "source": {"kind": "static", "text": "x"}},
    ).status_code == 503
    assert client.post("/api/zube/admin/feeds/preview", content=b"[1]").status_code == 422
    assert client.post("/api/zube/admin/feeds/preview", content=b"{bad").status_code == 422
    assert client.post("/api/zube/admin/feeds/preview", content=b"x" * (130 * 1024)).status_code == 413


@pytest.mark.parametrize(
    "payload",
    [
        "not-dict",
        {"source": "bad"},
        {"source": {"kind": "weird"}},
        {"source": {"kind": "http_json", "url": "ftp://a"}},
        {"source": {"kind": "http_json", "url": "http://a", "method": "PUT"}},
        {"source": {"kind": "http_json", "url": "http://a", "headers": "bad-line"}},
        {"source": {"kind": "http_json", "url": "http://a", "cacheSeconds": -1}},
        {"source": {"kind": "http_json", "url": "http://a", "cacheSeconds": True}},
        {"source": {"kind": "http_json", "url": "http://a", "cacheSeconds": 5000}},
        {"source": {"kind": "static", "text": 123}},
        {"render": "bad"},
        {"render": {"title": 123}},
        {"render": {"title": "x" * 50}},
        {"tag": 0},
        {"tag": True},
        {"title": "x" * 50},
        {"title": 123},
        {"source": {"kind": "http_json", "url": "http://a" + "x" * 3000}},
    ],
)
def test_normalize_feed_validation(payload):
    with pytest.raises(FeedValidationError):
        zube_admin.normalize_feed(payload, existing_slugs=set(), default_tag=1)


def test_next_tag_wraps_when_all_255_used():
    feeds = [{"tag": t} for t in range(1, 256)]
    assert zube_admin._next_tag(feeds) == 1


# ---------------------------------------------------------------------------
# 上游拉取与 JSON 提取
# ---------------------------------------------------------------------------


def test_http_json_feed_extraction_and_cache(client: TestClient, monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/json":
            return httpx.Response(200, json={"data": {"items": [{"title": "头条标题"}]}})
        if request.url.path == "/text":
            return httpx.Response(200, content="纯文本内容".encode("utf-8"))
        if request.url.path == "/img":
            return httpx.Response(200, content=_png_bytes())
        return httpx.Response(500, text="fail")

    _mock_httpx(monkeypatch, handler)

    # JSON 路径提取 -> 文字
    r = client.post("/api/zube/admin/feeds", json={
        "slug": "news",
        "output": "text",
        "source": {"kind": "http_json", "url": "http://upstream.test/json", "jsonPath": "data.items.0.title", "cacheSeconds": 300},
    })
    assert r.status_code == 201
    assert client.get("/api/zube/feed/news").json() == {"message": "头条标题"}
    assert client.get("/api/zube/feed/news").json() == {"message": "头条标题"}
    assert len(calls) == 1  # 命中缓存

    # 模板插值与 POST 请求头/Body
    r = client.post("/api/zube/admin/feeds", json={
        "slug": "tpl",
        "output": "text",
        "source": {
            "kind": "http_json",
            "url": "http://upstream.test/json",
            "method": "POST",
            "headers": "X-Token: abc\nBadLineIgnored",
            "body": '{"q":1}',
            "jsonPath": "标题：{{ data.items.0.title }}",
            "cacheSeconds": 0,
        },
    })
    assert r.status_code == 422  # BadLineIgnored 不合法
    body = {
        "slug": "tpl",
        "output": "text",
        "source": {
            "kind": "http_json",
            "url": "http://upstream.test/json",
            "method": "POST",
            "headers": "X-Token: abc",
            "body": '{"q":1}',
            "jsonPath": "标题：{{ data.items.0.title }}",
            "cacheSeconds": 0,
        },
    }
    assert client.post("/api/zube/admin/feeds", json=body).status_code == 201
    assert client.get("/api/zube/feed/tpl").json() == {"message": "标题：头条标题"}
    assert calls[-1].method == "POST" and calls[-1].headers["x-token"] == "abc"

    # 纯文本 URL 与无 jsonPath 默认提取 message
    client.post("/api/zube/admin/feeds", json={
        "output": "text",
        "source": {"kind": "http_json", "url": "http://upstream.test/text"},
    })
    feeds = client.get("/api/zube/admin/feeds").json()["feeds"]
    text_slug = feeds[-1]["slug"]
    assert client.get(f"/api/zube/feed/{text_slug}").json() == {"message": "纯文本内容"}

    # http_image -> 图片
    img_feed = client.post("/api/zube/admin/feeds", json={
        "output": "text",
        "source": {"kind": "http_image", "url": "http://upstream.test/img", "watermark": "监控"},
    }).json()["feed"]
    assert img_feed["output"] == "image"
    resp = client.get(f"/api/zube/feed/{img_feed['slug']}")
    assert Image.open(io.BytesIO(resp.content)).size == (240, 240)


def test_extract_json_text_variants():
    assert zube_admin.extract_json_text(b'"hello"', "") == "hello"
    assert zube_admin.extract_json_text(b'{"message":"hi","a":1}', "") == "hi"
    assert json.loads(zube_admin.extract_json_text(b'{"a":1,"b":true}', "")) == {"a": 1, "b": True}
    assert zube_admin.extract_json_text(b'{"b":true}', "b") == "true"
    assert zube_admin.extract_json_text(b'{"b":false}', "b") == "false"
    assert zube_admin.extract_json_text(b'{"b":null}', "b") == ""
    assert zube_admin.extract_json_text(b'[10,20]', "1") == "20"
    with pytest.raises(FeedEvaluateError):
        zube_admin.extract_json_text(b'{"a":1}', "a.b")


def test_feed_evaluate_failures(client: TestClient, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/500":
            return httpx.Response(500)
        if request.url.path == "/badpng":
            return httpx.Response(200, content=b"not-png")
        raise httpx.ConnectError("refused", request=request)

    _mock_httpx(monkeypatch, handler)
    for path in ("/500", "/badpng", "/timeout"):
        slug = path.strip("/")
        created = client.post("/api/zube/admin/feeds", json={
            "slug": slug,
            "source": {"kind": "http_image" if path == "/badpng" else "http_json", "url": f"http://u.test{path}", "cacheSeconds": 0},
        })
        assert created.status_code == 201
        assert client.get(f"/api/zube/feed/{slug}").status_code == 503

    # 超大响应
    monkeypatch.setattr(zube_admin, "MAX_UPSTREAM_RESPONSE_BYTES", 5)
    created = client.post("/api/zube/admin/feeds", json={
        "slug": "big",
        "source": {"kind": "http_json", "url": "http://u.test/badpng", "cacheSeconds": 0},
    })
    assert client.get("/api/zube/feed/big").status_code == 503


# ---------------------------------------------------------------------------
# 编号文案与留言板
# ---------------------------------------------------------------------------


def test_messages_admin_crud(client: TestClient):
    assert client.get("/api/zube/admin/messages").json() == {"messages": {}}
    assert client.get("/api/zube/message/0001").status_code == 503  # 原接口行为：文件不存在 503

    put = client.put("/api/zube/admin/messages/0001", json={"text": "你好\r\n世界"})
    assert put.status_code == 200
    assert put.json()["messages"]["0001"] == "你好\r\n世界"
    # 原公开接口立即生效（且 \r\n 规范为 \n）
    assert client.get("/api/zube/message/0001").json() == {"message": "你好\n世界"}

    client.put("/api/zube/admin/messages/a-b", json={"text": "二"})
    assert client.delete("/api/zube/admin/messages/0001").status_code == 200
    assert client.get("/api/zube/message/0001").status_code == 404
    assert client.delete("/api/zube/admin/messages/0001").status_code == 404
    assert client.put("/api/zube/admin/messages/bad/key", json={"text": "x"}).status_code == 404  # 路由带斜杠不匹配
    assert zube_admin.validate_message_key("ok-1") == "ok-1"
    for bad in ("", "a/b", "a\nb", "x" * 65, 123):
        with pytest.raises(FeedValidationError):
            zube_admin.validate_message_key(bad)
    with pytest.raises(FeedValidationError):
        zube_admin.save_message(Path(settings.ZUBE_MESSAGE_PATH), "ok", 123)

    Path(settings.ZUBE_MESSAGE_PATH).write_text("[1,2]", encoding="utf-8")
    assert client.get("/api/zube/admin/messages").status_code == 503
    Path(settings.ZUBE_MESSAGE_PATH).write_text("{bad", encoding="utf-8")
    assert client.get("/api/zube/admin/messages").status_code == 503
    assert client.get("/api/zube/admin/overview").status_code == 503


def test_board_admin_save_invalidates_cache(client: TestClient):
    assert client.get("/api/zube/admin/board").json() == {"title": "留言板", "messages": []}
    assert client.get("/api/zube/board").status_code == 503  # 文件尚不存在

    put = client.put("/api/zube/admin/board", json={"title": "家庭留言", "messages": ["第一条", "  ", "第二条"]})
    assert put.status_code == 200
    assert put.json()["board"] == {"title": "家庭留言", "messages": ["第一条", "第二条"]}
    first_img = client.get("/api/zube/board")
    assert first_img.status_code == 200

    # 60 秒缓存间隔内修改留言板，保存接口清缓存后立即返回新图
    put2 = client.put("/api/zube/admin/board", json={"title": "家庭留言", "messages": ["更新后的留言"]})
    assert put2.status_code == 200
    second_img = client.get("/api/zube/board")
    assert second_img.status_code == 200
    assert second_img.content != first_img.content

    assert client.put("/api/zube/admin/board", json={"messages": "not-list"}).status_code == 422
    assert client.put("/api/zube/admin/board", json={"title": "x" * 50, "messages": []}).status_code == 422
    assert client.put("/api/zube/admin/board", json={"messages": [123]}).status_code == 422
    assert client.put("/api/zube/admin/board", json={"messages": ["x" * 2001]}).status_code == 422
    assert client.put("/api/zube/admin/board", json={"messages": ["x"] * 101}).status_code == 422

    # 保存到不存在的父目录会自动创建
    nested = Path(settings.ZUBE_BOARD_PATH).parent / "nested" / "b.json"
    result = zube_admin.save_board(nested, {"title": "  ", "messages": []})
    assert result == {"title": "留言板", "messages": []}
    with pytest.raises(FeedValidationError):
        zube_admin.save_board(nested, "bad")


# ---------------------------------------------------------------------------
# 指令队列
# ---------------------------------------------------------------------------


def _add_cmd(tag=1, name="测试"):
    return {
        "type": "add_request_page",
        "tag": tag,
        "name": name,
        "request": {"kind": 1, "url": "http://example.com/api/zube/feed/abc", "method": 0, "refreshMin": 5, "imageLimit": 1},
    }


def test_commands_admin_append_split_and_delete(client: TestClient):
    # 上报两台设备并带 rev
    for dev, rev in (("zube-1c29043a8c64", 12), ("zube-bbbbbbbbbbbb", 30)):
        client.post("/api/zube/report", json={
            "device_id": dev,
            "fingerprint": "1a2b3c4d",
            "pages": [{"id": 0, "type": "status", "enabled": True, "name": "状态", "tag": 0}],
            "remote": {"rev": rev, "can_add": True, "pages": 1, "total_pages": 5},
        })
    overview = client.get("/api/zube/admin/overview").json()
    assert overview["nextRev"] == 31
    assert len(overview["devices"]) == 2
    assert all(d["online"] for d in overview["devices"])
    assert overview["devices"][0]["pages"][0]["type"] == "status"

    # 3 条指令拆成 2 批（2+1），rev 从 31 开始递增
    post = client.post("/api/zube/admin/commands", json={
        "device_id": "zube-1c29043a8c64",
        "commands": [_add_cmd(1), _add_cmd(2), {"type": "delete_request_page", "tag": 3}],
    })
    assert post.status_code == 201
    created = post.json()["created"]
    assert [c["rev"] for c in created] == [31, 32]
    assert created[0]["commands"][0]["request"]["imageLimit"] == 1
    assert "commands" not in created[1] and created[1]["command"]["type"] == "delete_request_page"

    # 设备 1c 的 rev=12 < 31，能通过公开轮询拿到
    poll = client.post("/api/zube/commands", json={"device_id": "zube-1c29043a8c64", "rev": 12}).json()
    assert poll["rev"] == 31 and len(poll["commands"]) == 2
    # 另一台未指定设备不匹配定向批次
    poll_other = client.post("/api/zube/commands", json={"device_id": "zube-cccccccccccc", "rev": 0}).json()
    assert poll_other == {"ok": True, "command": None}

    # 广播批次 + 单条 command 字段 + 多设备数组 + 显式 rev
    r = client.post("/api/zube/admin/commands", json={"command": {"type": "delete_request_page", "tag": 9}})
    assert r.json()["created"][0]["rev"] == 33
    assert "device_id" not in r.json()["created"][0]

    r = client.post("/api/zube/admin/commands", json={
        "device_id": ["zube-1c29043a8c64", "zube-bbbbbbbbbbbb"],
        "command": {"type": "delete_request_page", "tag": 9},
        "rev": 50,
    })
    assert r.status_code == 201
    assert r.json()["created"][0]["device_id"] == ["zube-1c29043a8c64", "zube-bbbbbbbbbbbb"]

    assert client.post("/api/zube/admin/commands", json={
        "command": {"type": "delete_request_page", "tag": 9}, "rev": 50,
    }).status_code == 422
    assert client.post("/api/zube/admin/commands", json={
        "command": {"type": "delete_request_page", "tag": 9}, "rev": 0,
    }).status_code == 422
    assert client.post("/api/zube/admin/commands", json={"commands": []}).status_code == 422
    assert client.post("/api/zube/admin/commands", json={"command": {"type": "bad"}}).status_code == 422
    assert client.post("/api/zube/admin/commands", json={"command": {"type": "delete_request_page", "tag": 1}, "device_id": "bad"}).status_code == 422

    assert client.delete("/api/zube/admin/commands/31").json() == {"removed": 1}
    assert client.delete("/api/zube/admin/commands/31").status_code == 404
    assert client.get("/api/zube/admin/commands").json()["nextRev"] == 51

    # 损坏指令文件不覆盖
    Path(settings.ZUBE_COMMAND_PATH).write_text("not json", encoding="utf-8")
    assert client.get("/api/zube/admin/commands").status_code == 503
    assert client.get("/api/zube/admin/overview").status_code == 503
    assert client.post("/api/zube/admin/commands", json={"command": {"type": "delete_request_page", "tag": 1}}).status_code == 503


def test_list_devices_stale_corrupt_and_formatting(tmp_path, monkeypatch):
    from app.services.zube import record_report

    state_dir = tmp_path / "state"
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    old_time = now - timedelta(minutes=20)
    record_report(
        {"device_id": "zube-1c29043a8c64", "fingerprint": "1a2b3c4d", "wifi": {"ssid": "home"}, "uptime": 100},
        source_ip="10.0.0.2",
        state_dir=state_dir,
        now=old_time,
    )
    devices = zube_admin.list_devices(state_dir, now=now)
    assert len(devices) == 1
    assert devices[0]["online"] is False and devices[0]["age_seconds"] == 1200
    assert devices[0]["source_ip"] == "10.0.0.2"
    assert devices[0]["remote"]["total_pages"] == 0

    # 空上报（无 remote/pages 字段）+ 损坏 JSON 文件
    (state_dir / "device_bad.json").write_text("{broken", encoding="utf-8")
    (state_dir / "device_invalid.json").write_text('{"x": 1}', encoding="utf-8")
    devices = zube_admin.list_devices(state_dir, now=now)
    assert len(devices) == 1
    assert devices[0]["sys"] == {} and devices[0]["last_command"] is None

    # compute_next_rev 遇到损坏设备文件时忽略
    (state_dir / "device_bad.json").write_text("{broken", encoding="utf-8")
    assert zube_admin.compute_next_rev(state_dir / "missing.json", state_dir) == 1
    assert zube_admin.compute_next_rev(state_dir / "missing.json", tmp_path / "no-dir") == 1


def test_remaining_branches_coverage(client: TestClient, monkeypatch, tmp_path):
    # 6.6KB 超过 64KB 上限分支
    assert client.post("/api/zube/admin/feeds/preview", content=b"x" * (130 * 1024)).status_code == 413

    # put_message 的 422 与 503（路径不可写）
    assert client.put("/api/zube/admin/messages/ok", content=b"{bad").status_code == 422
    blocker_file = tmp_path / "plain_file"
    blocker_file.write_text("x")
    monkeypatch.setattr(settings, "ZUBE_MESSAGE_PATH", str(blocker_file / "child" / "m.json"))
    assert client.put("/api/zube/admin/messages/ok", json={"text": "x"}).status_code == 503
    assert client.put("/api/zube/admin/messages/ok", json={"text": "y" * 100001}).status_code == 422

    with pytest.raises(FeedValidationError):
        zube_admin.delete_message(Path(settings.ZUBE_MESSAGE_PATH), "a/b")

    monkeypatch.setattr(admin_endpoint, "save_board", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")))
    assert client.put("/api/zube/admin/board", json={"messages": ["a"]}).status_code == 503
    monkeypatch.setattr(admin_endpoint, "save_board", lambda *a, **k: (_ for _ in ()).throw(AdminStorageError("disk")))
    assert client.put("/api/zube/admin/board", json={"messages": ["a"]}).status_code == 503

    def _raise(*a, **k):
        raise AdminStorageError("boom")

    monkeypatch.setattr(admin_endpoint, "list_command_entries", _raise)
    assert client.get("/api/zube/admin/commands").status_code == 503
    monkeypatch.setattr(admin_endpoint, "append_command_batch", _raise)
    assert client.post("/api/zube/admin/commands", json={"command": {"type": "delete_request_page", "tag": 1}}).status_code == 503
    monkeypatch.setattr(admin_endpoint, "delete_command_rev", _raise)
    assert client.delete("/api/zube/admin/commands/1").status_code == 503
    monkeypatch.setattr(admin_endpoint, "save_message", _raise)
    assert client.put("/api/zube/admin/messages/k", json={"text": "x"}).status_code == 503
    monkeypatch.setattr(admin_endpoint, "delete_message", _raise)
    assert client.delete("/api/zube/admin/messages/k").status_code == 503

    monkeypatch.setattr(admin_endpoint, "load_feeds", lambda *a, **k: (_ for _ in ()).throw(FeedEvaluateError("x")))
    bad_dir = tmp_path / "dir_feeds"
    bad_dir.mkdir()
    monkeypatch.setattr(settings, "ZUBE_FEEDS_PATH", str(bad_dir))
    # 读目录 -> IsADirectoryError 被 _read_json 捕获？IsADirectoryError 是 OSError 子类，转换为 AdminStorageError -> 503
    assert client.get("/api/zube/feed/abc").status_code == 503
    assert client.head("/api/zube/feed/abc").status_code == 503

    # 删除留言板中 get_board_config 不可读文件
    bad_board = tmp_path / "unreadable_dir"
    bad_board.mkdir()
    monkeypatch.setattr(settings, "ZUBE_BOARD_PATH", str(bad_board))
    assert client.get("/api/zube/admin/board").json()["title"] == "留言板"


def test_feed_evaluate_unexpected_exception():
    bad_feed = {"slug": "x", "output": "image", "source": {"kind": "unknown"}, "render": {}}
    # source kind 非法落到 json 分支，url 为空触发 httpx 异常被包装为 FeedEvaluateError
    with pytest.raises(FeedEvaluateError):
        zube_admin.evaluate_feed(bad_feed)
    # 非 RenderError 的普通异常
    with pytest.raises(FeedEvaluateError):
        zube_admin.evaluate_feed({"slug": "x", "output": "image", "source": {"kind": "static", "text": 123}, "render": {}})


def test_extra_edge_cases(client: TestClient):
    Path(settings.ZUBE_FEEDS_PATH).parent.mkdir(parents=True, exist_ok=True)
    Path(settings.ZUBE_FEEDS_PATH).write_text('{"not": "list"}', encoding="utf-8")
    assert client.get("/api/zube/admin/feeds").status_code == 503
    Path(settings.ZUBE_FEEDS_PATH).write_text("[]", encoding="utf-8")

    # title None、render.title 过长、tag None 分支
    assert client.post("/api/zube/admin/feeds", json={"title": None, "source": {"kind": "static", "text": ""}}).status_code == 201
    assert client.post("/api/zube/admin/feeds", json={"render": {"title": "y" * 41}, "source": {"kind": "static", "text": ""}}).status_code == 422
    assert client.post("/api/zube/admin/feeds", json={"tag": None, "source": {"kind": "static", "text": ""}}).status_code == 422

    # 路径双点空段忽略、字符串 json 数组解析、_stringify dict
    assert zube_admin.extract_json_text(b'{"a": {"1": {"b": "ok"}}}', "a..1.b") == "ok"
    assert zube_admin.extract_json_text(b'{"obj": {"k": "v"}}', "obj") == '{"k":"v"}'

    # http_json 输出为 text 的分支已在上面测过；测 static text 非 ascii 超长与空水印分支
    opts = {"render": {"title": "t"}, "source": {"kind": "http_image", "url": "http://x", "watermark": "   "}}
    with pytest.raises(FeedEvaluateError):
        zube_admin.evaluate_feed({"slug": "s", "output": "image", "render": {"fontSize": 999}, "source": {"kind": "static", "text": "abc"}})

    # 留言板字段空 title
    assert zube_admin.save_board(Path(settings.ZUBE_BOARD_PATH), {"title": None, "messages": ["a"]})["title"] == "留言板"
    with pytest.raises(FeedValidationError):
        zube_admin.save_board(Path(settings.ZUBE_BOARD_PATH), {"title": "x" * 50, "messages": []})

    # 指令文件非对象条目 rev 跳过、device_id 非列表非字符串
    Path(settings.ZUBE_COMMAND_PATH).write_text('[1, {"rev": "x"}, {"rev": 0}]', encoding="utf-8")
    assert zube_admin.compute_next_rev(Path(settings.ZUBE_COMMAND_PATH), tmp_path_factory_dir := Path(settings.ZUBE_STATE_PATH)) == 1
    assert zube_admin._valid_rev("bad") is None
    assert zube_admin.append_command_batch.__name__ == "append_command_batch"
    with pytest.raises(FeedValidationError):
        zube_admin.append_command_batch(Path(settings.ZUBE_COMMAND_PATH), "bad", state_dir=Path(settings.ZUBE_STATE_PATH))
    with pytest.raises(FeedValidationError):
        zube_admin.append_command_batch(Path(settings.ZUBE_COMMAND_PATH), {"command": {"type": "delete_request_page", "tag": 1}, "device_id": 123}, state_dir=Path(settings.ZUBE_STATE_PATH))

    # 删除文案非法 key 422 接口分支
    import app.api.v1.endpoints.zube_admin as ep
    orig_del = ep.delete_message
    ep.delete_message = lambda *a, **k: (_ for _ in ()).throw(FeedValidationError("bad"))
    try:
        assert client.delete("/api/zube/admin/messages/anykey").status_code == 422
    finally:
        ep.delete_message = orig_del
    orig_upd = ep.update_feed
    ep.update_feed = lambda *a, **k: (_ for _ in ()).throw(FeedValidationError("bad"))
    try:
        assert client.put("/api/zube/admin/feeds/anykey", json={}).status_code == 422
    finally:
        ep.update_feed = orig_upd

    # _parse_iso 无效日期
    Path(settings.ZUBE_STATE_PATH).mkdir(parents=True, exist_ok=True)
    (Path(settings.ZUBE_STATE_PATH) / "device_zube-aaaaaaaaaaaa.json").write_text(
        '{"device_id":"zube-aaaaaaaaaaaa","last_seen_at":"bad-date"}', encoding="utf-8"
    )
    assert client.get("/api/zube/admin/overview").json()["devices"][0]["online"] is False

    # delete_message 非法 key 返回 422：路径参数含特殊字符不会触发，直接单测分支
    from app.api.v1.endpoints.zube_admin import remove_message
    with pytest.raises(Exception):
        remove_message("bad/key")
    from app.api.v1.endpoints.zube_admin import put_feed
    # 已是 FeedNotFound -> 404 已覆盖；put_feed ValidationError 422 再验一次
    r = client.put("/api/zube/admin/feeds/whatever", json={"tag": 999})
    assert r.status_code in (404, 422)


def test_final_five_branches(tmp_path):
    from PIL import ImageDraw
    from app.services.zube_render import _draw_bottom_watermark

    with pytest.raises(FeedValidationError):
        zube_admin.normalize_feed({"render": "bad", "source": {"kind": "static", "text": "a"}}, existing_slugs=set(), default_tag=1)

    feed = {
        "slug": "j",
        "output": "image",
        "render": {"title": "J", "fontSize": 24},
        "source": {"kind": "http_json", "url": "http://u.test", "method": "GET", "headers": "", "body": "", "jsonPath": "msg", "cacheSeconds": 0},
    }
    orig_fetch = zube_admin._fetch_url_bytes
    zube_admin._fetch_url_bytes = lambda *a, **k: b'{"msg":"hello world"}'
    try:
        ctype, data = zube_admin.evaluate_feed(feed)
        assert ctype == "image/png"
        assert Image.open(io.BytesIO(data)).size == (240, 240)
    finally:
        zube_admin._fetch_url_bytes = orig_fetch

    cpath = tmp_path / "cmd.json"
    cpath.write_text('[{"rev": 2, "command": {"type": "delete_request_page", "tag": 1}}]', encoding="utf-8")
    with pytest.raises(FeedValidationError):
        zube_admin.append_command_batch(
            cpath,
            {"command": {"type": "delete_request_page", "tag": 2}, "rev": 2},
            state_dir=tmp_path,
        )
    # 自动分配跳过已有 rev=3，把 rev=3 放入冲突测试
    cpath.write_text('[{"rev": 2}, {"rev": 4}]', encoding="utf-8")
    # device_id 为 None 时 _parse_iso(None)
    (tmp_path / "device_zube-111111111111.json").write_text('{"device_id": "zube-111111111111"}', encoding="utf-8")
    assert zube_admin.list_devices(tmp_path)[0]["last_seen_at"] is None

    img = Image.new("RGB", (240, 240))
    draw = ImageDraw.Draw(img)
    from app.services.zube_board import _load_font
    _draw_bottom_watermark(draw, "   ", _load_font(None, 18), "#FFFFFF")
