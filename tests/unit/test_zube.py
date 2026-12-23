import json
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints.zube import router as zube_router
from app.core.config import settings
from app.services import zube
from app.services.zube import (
    CommandValidationError,
    ImageNotFound,
    MAX_IMAGE_BYTES,
    MAX_MESSAGE_BYTES,
    MAX_REPORT_BODY_BYTES,
    detect_image_media_type,
    normalize_message,
    resolve_image_path,
    select_command,
    validate_command,
)

DEVICE_ID = "zube-1c29043a8c64"


def _full_report() -> dict:
    return {
        "device_id": DEVICE_ID,
        "name": "客厅小电视",
        "fw": "0.4.0",
        "fingerprint": "1a2b3c4d",
        "uptime": 12345,
        "wifi": {"ssid": "home-2.4g", "rssi": -58, "ip": "192.168.1.23"},
        "sys": {"heap": 123456, "psram": 6543210, "imu": True, "storage": True},
        "display": {"active": 0, "view": 1},
        "pages": [
            {"id": 0, "type": "status", "enabled": True, "name": "状态"},
            {
                "id": 1,
                "type": "request",
                "enabled": True,
                "name": "请求",
                "url": "https://example.com/api/message",
                "runtime": {"valid": True, "message": "示例消息"},
            },
        ],
        "remote": {
            "rev": 12,
            "last_command": {"rev": 12, "ok": True, "error": ""},
        },
    }


def _heartbeat() -> dict:
    return {
        "device_id": DEVICE_ID,
        "name": "客厅小电视",
        "fw": "0.4.0",
        "heartbeat": True,
        "fingerprint": "1a2b3c4d",
        "uptime": 23456,
        "wifi": {"ssid": "home-2.4g", "rssi": -60, "ip": "192.168.1.24"},
        "rev": 12,
        "last_command": {"rev": 12, "ok": True, "error": ""},
    }


def _valid_command() -> dict:
    return {
        "type": "add_request_page",
        "name": "新内容",
        "enabled": True,
        "request": {
            "kind": 0,
            "url": "https://example.com/api/message",
            "method": 0,
            "contentType": "",
            "headers": "",
            "body": "",
            "refreshMin": 5,
            "imageLimit": 10,
        },
    }


def _client(monkeypatch, tmp_path) -> TestClient:
    monkeypatch.setattr(settings, "ZUBE_STATE_PATH", str(tmp_path / "devices.json"))
    monkeypatch.setattr(settings, "ZUBE_COMMAND_PATH", str(tmp_path / "commands.json"))
    monkeypatch.setattr(settings, "ZUBE_MESSAGE_PATH", str(tmp_path / "messages.json"))
    monkeypatch.setattr(settings, "ZUBE_IMAGE_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_PATH", str(tmp_path / "board.json"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_REFRESH_SECONDS", 60)
    monkeypatch.setattr(settings, "ZUBE_BOARD_FONT_PATH", None)
    test_app = FastAPI()
    test_app.include_router(zube_router, prefix="/api/zube")
    return TestClient(test_app)


def _state(tmp_path) -> dict:
    return json.loads((tmp_path / "devices.json").read_text(encoding="utf-8"))


def _write_commands(tmp_path, payload) -> None:
    (tmp_path / "commands.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def test_report_saves_full_snapshot_without_authentication(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_full_report())

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    device = _state(tmp_path)["devices"][DEVICE_ID]
    assert device["device_id"] == DEVICE_ID
    assert device["name"] == "客厅小电视"
    assert device["rev"] == 12
    assert device["last_command"] == {"rev": 12, "ok": True, "error": ""}
    assert device["last_full_report"]["pages"] == _full_report()["pages"]
    assert device["last_report_at"] == device["last_seen_at"]
    assert device["source_ip"] == "testclient"


def test_full_report_does_not_require_pages(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    payload = _full_report()
    payload.pop("pages")

    response = client.post("/api/zube/report", json=payload)

    assert response.status_code == 200
    device = _state(tmp_path)["devices"][DEVICE_ID]
    assert "pages" not in device["last_full_report"]


def test_heartbeat_updates_online_fields_and_keeps_full_report(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    assert client.post("/api/zube/report", json=_full_report()).status_code == 200

    response = client.post("/api/zube/report", json=_heartbeat())

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    device = _state(tmp_path)["devices"][DEVICE_ID]
    assert device["last_full_report"]["pages"] == _full_report()["pages"]
    assert device["last_heartbeat"]["heartbeat"] is True
    assert device["last_heartbeat"]["rev"] == 12
    assert device["uptime"] == 23456
    assert device["wifi"]["rssi"] == -60
    assert device["last_command"] == {"rev": 12, "ok": True, "error": ""}


def test_heartbeat_for_unknown_device_creates_record(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_heartbeat())

    assert response.status_code == 200
    device = _state(tmp_path)["devices"][DEVICE_ID]
    assert "last_full_report" not in device
    assert device["last_heartbeat"]["heartbeat"] is True


@pytest.mark.parametrize(
    "override",
    [
        {"device_id": "zube-1C29043A8C64"},
        {"device_id": "1c29043a8c64"},
        {"fingerprint": "1a2b3c"},
        {"fingerprint": "zzzzzzzz"},
        {"pages": [{"id": 0, "type": "unknown", "enabled": True, "name": "x"}]},
        {"display": {"active": 0, "view": 9}},
    ],
)
def test_report_rejects_invalid_format(monkeypatch, tmp_path, override) -> None:
    client = _client(monkeypatch, tmp_path)
    payload = _full_report()
    payload.update(override)

    response = client.post("/api/zube/report", json=payload)

    assert response.status_code == 422
    assert not (tmp_path / "devices.json").exists()


def test_report_rejects_oversized_body(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post(
        "/api/zube/report",
        content=b" " * (MAX_REPORT_BODY_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_corrupt_state_file_is_backed_up_and_reset(monkeypatch, tmp_path) -> None:
    state_path = tmp_path / "devices.json"
    state_path.write_text("{not-json", encoding="utf-8")
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_full_report())

    assert response.status_code == 200
    backups = list(tmp_path.glob("devices.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not-json"
    assert DEVICE_ID in _state(tmp_path)["devices"]


def test_commands_returns_null_when_file_missing(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 0},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": None}


def test_commands_returns_single_command_newer_than_device_rev(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_commands(tmp_path, {"rev": 13, "command": _valid_command()})

    newer = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 12},
    )
    same = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 13},
    )

    assert newer.status_code == 200
    assert newer.json() == {"ok": True, "rev": 13, "command": _valid_command()}
    assert same.status_code == 200
    assert same.json() == {"ok": True, "command": None}


def test_commands_supports_queue_and_skips_invalid_entries(monkeypatch, tmp_path, caplog) -> None:
    client = _client(monkeypatch, tmp_path)
    invalid = _valid_command()
    invalid["request"]["refreshMin"] = 0
    _write_commands(
        tmp_path,
        {
            "commands": [
                {"rev": 15, "command": _valid_command()},
                {"rev": 14, "command": invalid},
                {"rev": 13, "command": _valid_command()},
                {"rev": 12, "command": _valid_command()},
                None,
                {"rev": -1, "command": _valid_command()},
            ]
        },
    )

    first = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 12},
    )
    second = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 13},
    )

    assert first.json()["rev"] == 13
    assert second.json()["rev"] == 15
    assert "第 2 条无效" in caplog.text


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "{}",
        "[]",
        json.dumps({"rev": 13}),
        json.dumps({"rev": 13, "command": _valid_command(), "commands": []}),
        json.dumps({"commands": "not-a-list"}),
    ],
)
def test_invalid_command_file_returns_empty_command(
    monkeypatch,
    tmp_path,
    content,
    caplog,
) -> None:
    client = _client(monkeypatch, tmp_path)
    (tmp_path / "commands.json").write_text(content, encoding="utf-8")

    response = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 0},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": None}
    assert caplog.text


@pytest.mark.parametrize(
    "payload",
    [
        {"device_id": "bad", "rev": 0},
        {"device_id": DEVICE_ID, "rev": -1},
        {"device_id": DEVICE_ID, "rev": "1"},
        {"device_id": DEVICE_ID},
    ],
)
def test_commands_rejects_invalid_request(monkeypatch, tmp_path, payload) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/commands", json=payload)

    assert response.status_code == 422


def test_validate_command_fills_defaults() -> None:
    command = {
        "type": "add_request_page",
        "request": {
            "kind": 0,
            "url": "https://example.com",
            "method": 0,
            "refreshMin": 5,
        },
    }

    normalized = validate_command(command)

    assert normalized == {
        "type": "add_request_page",
        "name": "请求",
        "enabled": True,
        "request": {
            "kind": 0,
            "url": "https://example.com",
            "method": 0,
            "contentType": "",
            "headers": "",
            "body": "",
            "refreshMin": 5,
            "imageLimit": 10,
        },
    }


def _command_with_request(**overrides) -> dict:
    command = _valid_command()
    command["request"].update(overrides)
    return command


@pytest.mark.parametrize(
    "command",
    [
        {**_valid_command(), "type": "update_request_page"},
        {**_valid_command(), "name": ""},
        {**_valid_command(), "name": 7},
        _command_with_request(kind=True),
        _command_with_request(headers=[]),
        _command_with_request(imageLimit=False),
        {**_valid_command(), "name": "汉" * 8},
        {**_valid_command(), "enabled": "true"},
        {**_valid_command(), "request": []},
        _command_with_request(kind=2),
        _command_with_request(method=2),
        _command_with_request(url="ftp://example.com"),
        _command_with_request(url="https://"),
        _command_with_request(url="https://" + "a" * 313),
        _command_with_request(contentType="a" * 48),
        _command_with_request(headers="BadLine"),
        _command_with_request(headers="Name:\n"),
        _command_with_request(headers="Bad Name: value"),
        _command_with_request(headers="\n".join(f"H{i}: v" for i in range(17))),
        _command_with_request(headers="H: " + "v" * 512),
        _command_with_request(body="a" * 512),
        _command_with_request(refreshMin=0),
        _command_with_request(refreshMin=1441),
        _command_with_request(imageLimit=0),
        _command_with_request(imageLimit=11),
    ],
)
def test_validate_command_rejects_out_of_range_fields(command) -> None:
    with pytest.raises(CommandValidationError):
        validate_command(command)


def test_validate_command_accepts_boundary_values() -> None:
    command = _valid_command()
    command["name"] = "汉" * 7
    command["request"].update(
        {
            "kind": 1,
            "method": 1,
            "url": "https://" + "a" * 311,
            "contentType": "a" * 47,
            "headers": "\n".join(f"H{i}: v" for i in range(16)),
            "body": "a" * 511,
            "refreshMin": 1440,
            "imageLimit": 10,
        }
    )

    normalized = validate_command(command)

    assert normalized["request"]["refreshMin"] == 1440


def test_select_command_ignores_revs_not_newer(tmp_path) -> None:
    path = tmp_path / "commands.json"
    _write_commands(tmp_path, {"rev": 5, "command": _valid_command()})

    assert select_command(path, 5) is None
    assert select_command(path, 6) is None
    assert select_command(path, 4) == (5, validate_command(_valid_command()))


GIF_BYTES = b"GIF89a" + b"\x00" * 16


def _write_messages(tmp_path, payload) -> None:
    path = tmp_path / "messages.json"
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )


def _write_image(
    tmp_path,
    data: bytes = GIF_BYTES,
    name: str = "rem-preview.gif",
) -> None:
    directory = tmp_path / "images"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)


def test_message_returns_text_by_key(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(
        tmp_path,
        {
            "0001": "Hello World",
            "0002": "你好，这里是 Z 收集系统",
            "1": "One",
        },
    )

    get_response = client.get("/api/zube/message/0001")
    post_response = client.post("/api/zube/message/0002")
    one_response = client.get("/api/zube/message/1")

    assert get_response.status_code == 200
    assert get_response.headers["content-type"] == "application/json; charset=utf-8"
    assert get_response.headers["cache-control"] == "no-store"
    assert get_response.headers["content-length"] == str(len(get_response.content))
    assert get_response.json() == {"message": "Hello World"}
    assert b"Hello World" in get_response.content

    assert post_response.status_code == 200
    assert post_response.json() == {"message": "你好，这里是 Z 收集系统"}
    assert "你好".encode("utf-8") in post_response.content

    assert one_response.json() == {"message": "One"}


def test_message_head_matches_get_headers_without_body(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, {"0001": "Hello World"})

    get_response = client.get("/api/zube/message/0001")
    head_response = client.head("/api/zube/message/0001")

    assert head_response.status_code == 200
    assert head_response.content == b""
    assert head_response.headers["content-type"] == get_response.headers["content-type"]
    assert head_response.headers["content-length"] == get_response.headers["content-length"]
    assert head_response.headers["cache-control"] == "no-store"


def test_message_table_changes_take_effect_without_restart(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, {"0001": "第一版"})
    assert client.get("/api/zube/message/0001").json() == {"message": "第一版"}

    _write_messages(tmp_path, {"0001": "第二版"})

    assert client.get("/api/zube/message/0001").json() == {"message": "第二版"}


def test_message_allows_empty_string_and_normalizes_newlines(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, {"0001": "", "0002": "a\r\nb\rc"})

    assert client.get("/api/zube/message/0001").json() == {"message": ""}
    assert client.get("/api/zube/message/0002").json() == {"message": "a\nb\nc"}


def test_message_truncates_on_utf8_boundary(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, {"0001": "汉" * 300})

    response = client.get("/api/zube/message/0001")

    message = response.json()["message"]
    assert len(message.encode("utf-8")) <= MAX_MESSAGE_BYTES
    assert message == "汉" * (MAX_MESSAGE_BYTES // 3)
    assert normalize_message("a\r\nb\rc") == "a\nb\nc"
    assert normalize_message("") == ""


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "[]",
        json.dumps({"0001": 123}),
        json.dumps({"0001": None}),
    ],
)
def test_message_invalid_table_returns_503_without_path(
    monkeypatch,
    tmp_path,
    content,
) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, content)

    response = client.get("/api/zube/message/0001")

    assert response.status_code == 503
    assert response.json() == {"detail": "文案暂不可用"}
    assert str(tmp_path) not in response.text


def test_message_missing_table_returns_503(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.get("/api/zube/message/0001")

    assert response.status_code == 503
    assert response.json() == {"detail": "文案暂不可用"}


def test_message_missing_key_returns_404(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_messages(tmp_path, {"0001": "Hello World"})

    response = client.get("/api/zube/message/0002")

    assert response.status_code == 404
    assert response.json() == {"detail": "文案编号不存在"}
    assert response.headers["cache-control"] == "no-store"


def test_image_returns_file_bytes(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_image(tmp_path)

    get_response = client.get("/api/zube/image/rem-preview.gif")
    post_response = client.post("/api/zube/image/rem-preview.gif")
    head_response = client.head("/api/zube/image/rem-preview.gif")

    assert get_response.status_code == 200
    assert get_response.content == GIF_BYTES
    assert get_response.headers["content-type"] == "image/gif"
    assert get_response.headers["content-length"] == str(len(GIF_BYTES))
    assert get_response.headers["cache-control"] == "no-store"

    assert post_response.status_code == 200
    assert post_response.content == GIF_BYTES

    assert head_response.status_code == 200
    assert head_response.content == b""
    assert head_response.headers["content-type"] == "image/gif"
    assert head_response.headers["content-length"] == str(len(GIF_BYTES))
    assert head_response.headers["cache-control"] == "no-store"


def test_image_by_different_names(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_image(tmp_path, GIF_BYTES, "a.gif")
    png = b"\x89PNG\r\n\x1a\n" + b"\x01" * 10
    _write_image(tmp_path, png, "b.png")

    first = client.get("/api/zube/image/a.gif")
    second = client.get("/api/zube/image/b.png")

    assert first.status_code == 200
    assert first.content == GIF_BYTES
    assert first.headers["content-type"] == "image/gif"
    assert second.status_code == 200
    assert second.content == png
    assert second.headers["content-type"] == "image/png"


def test_image_replacement_takes_effect_without_restart(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_image(tmp_path, GIF_BYTES)
    assert client.get("/api/zube/image/rem-preview.gif").content == GIF_BYTES

    replacement = b"\x89PNG\r\n\x1a\n" + b"\x01" * 10
    _write_image(tmp_path, replacement)

    response = client.get("/api/zube/image/rem-preview.gif")
    assert response.content == replacement
    assert response.headers["content-type"] == "image/png"


def test_old_image_path_is_removed(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_image(tmp_path)

    assert client.get("/api/zube/image").status_code == 404
    assert client.get("/api/zube/image/").status_code == 404


@pytest.mark.parametrize(
    ("data", "media_type"),
    [
        (b"GIF87a....", "image/gif"),
        (b"GIF89a....", "image/gif"),
        (b"\x89PNG\r\n\x1a\n....", "image/png"),
        (b"\xff\xd8\xff\xe0....", "image/jpeg"),
        (b"BM....", "image/bmp"),
        (b"RIFF....WEBP", None),
        (b"", None),
    ],
)
def test_detect_image_media_type(data, media_type) -> None:
    assert detect_image_media_type(data) == media_type


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not-an-image",
        b"GIF89a" + b"0" * MAX_IMAGE_BYTES,
    ],
)
def test_image_invalid_asset_returns_503_without_path(
    monkeypatch,
    tmp_path,
    content,
) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_image(tmp_path, content)

    response = client.get("/api/zube/image/rem-preview.gif")

    assert response.status_code == 503
    assert response.json() == {"detail": "图片暂不可用"}
    assert str(tmp_path) not in response.text


def test_image_missing_file_returns_404(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.get("/api/zube/image/missing.gif")

    assert response.status_code == 404
    assert response.json() == {"detail": "图片不存在"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "../secret.gif",
        "sub/a.gif",
        "sub\\a.gif",
        ".hidden.gif",
        "a\x00.gif",
    ],
)
def test_resolve_image_path_rejects_unsafe_names(tmp_path, name) -> None:
    directory = tmp_path / "images"
    directory.mkdir()
    (tmp_path / "secret.gif").write_bytes(GIF_BYTES)
    (directory / "a.gif").write_bytes(GIF_BYTES)

    with pytest.raises(ImageNotFound):
        resolve_image_path(directory, name)


def test_resolve_image_path_rejects_symlink_escape(tmp_path) -> None:
    directory = tmp_path / "images"
    directory.mkdir()
    outside = tmp_path / "secret.gif"
    outside.write_bytes(GIF_BYTES)
    (directory / "link.gif").symlink_to(outside)

    with pytest.raises(ImageNotFound):
        resolve_image_path(directory, "link.gif")


@pytest.mark.parametrize("body", [b'{"password":"do-not-log"', b'["do-not-log"]', b'\xff'])
def test_report_rejects_malformed_body_without_echoing(monkeypatch, tmp_path, body):
    response = _client(monkeypatch, tmp_path).post("/api/zube/report", content=body)
    assert response.status_code == 422
    assert "do-not-log" not in response.text
    assert not (tmp_path / "devices.json").exists()


def test_command_nulls_use_device_defaults():
    command = validate_command(_command_with_request(headers=None, imageLimit=None))
    assert command["request"]["headers"] == ""
    assert command["request"]["imageLimit"] == 10


def test_one_sided_integer_bound_rejects_negative_values():
    with pytest.raises(CommandValidationError, match="不能小于 0"):
        zube._required_int({"rev": -1}, "rev", 0)


def test_sparse_reports_keep_last_known_fields(tmp_path):
    path = tmp_path / "devices.json"
    original = zube.record_report(_full_report(), source_ip="192.0.2.1", state_path=path)
    for update in ({"heartbeat": True}, {"remote": {}}, {}):
        sparse = {"device_id": DEVICE_ID, **update}
        result = zube.record_report(sparse, source_ip=None, state_path=path)
        for key in ("name", "fw", "uptime", "source_ip", "wifi", "rev", "last_command"):
            assert result[key] == original[key]


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_failed_replace_preserves_prior_state_and_original_error(tmp_path, monkeypatch, cleanup_fails):
    path = tmp_path / "state.json"
    path.write_text('{"devices":{}}')
    with monkeypatch.context() as m:
        m.setattr(zube.os, "replace", MagicMock(side_effect=OSError("disk full")))
        if cleanup_fails:
            m.setattr(zube.os, "unlink", MagicMock(side_effect=OSError("cleanup failed")))
        with pytest.raises(OSError, match="disk full"):
            zube.record_report(_full_report(), source_ip=None, state_path=path)
    assert path.read_text() == '{"devices":{}}'
    assert bool(list(tmp_path.glob("*.tmp"))) == cleanup_fails


def test_chmod_failure_does_not_discard_saved_state(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(zube.os, "chmod", MagicMock(side_effect=PermissionError()))
    device = zube.record_report(_full_report(), source_ip=None, state_path=path)
    assert zube.load_state(path)["devices"][DEVICE_ID] == device


def test_invalid_state_survives_failed_backup(tmp_path, monkeypatch, caplog):
    path = tmp_path / "state.json"
    move = MagicMock(side_effect=PermissionError())
    monkeypatch.setattr(zube.os, "replace", move)
    zube._backup_corrupt_file(path)
    move.assert_not_called()
    path.write_text('{"devices":[]}')
    assert zube.load_state(path) == {"devices": {}}
    assert "无法备份" in caplog.text
    assert path.read_text() == '{"devices":[]}'


def test_image_becomes_unreadable_after_lookup(tmp_path, monkeypatch):
    _write_image(tmp_path)
    monkeypatch.setattr(zube.Path, "read_bytes", MagicMock(side_effect=PermissionError()))
    response = _client(monkeypatch, tmp_path).get("/api/zube/image/rem-preview.gif")
    assert response.status_code == 503
    assert str(tmp_path) not in response.text
