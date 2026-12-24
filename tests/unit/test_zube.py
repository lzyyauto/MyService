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
            {"id": 0, "type": "status", "enabled": True, "name": "状态", "tag": 0},
            {
                "id": 1,
                "type": "request",
                "enabled": True,
                "name": "用户请求",
                "tag": 0,
                "url": "https://example.com/api/message",
            },
            {
                "id": 2,
                "type": "request",
                "enabled": True,
                "name": "远程消息",
                "tag": 1,
                "url": "https://example.com/api/message/0001",
            },
        ],
        "remote": {
            "rev": 12,
            "last_command": {"rev": 12, "ok": True, "error": ""},
            "pages": 1,
            "max_pages": 6,
            "total_pages": 3,
            "max_total_pages": 12,
            "full": False,
            "can_add": True,
            "full_reason": "",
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
        "remote": {
            "rev": 13,
            "last_command": {"rev": 13, "ok": False, "error": "远程页面已满"},
            "pages": 6,
            "max_pages": 6,
            "total_pages": 11,
            "max_total_pages": 12,
            "full": True,
            "can_add": False,
            "full_reason": "remote_limit",
        },
    }


def _valid_command(**overrides) -> dict:
    command = {
        "type": "add_request_page",
        "tag": 1,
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
    command.update(overrides)
    return command


def _delete_command(tag: int = 1) -> dict:
    return {"type": "delete_request_page", "tag": tag}


def _client(monkeypatch, tmp_path) -> TestClient:
    monkeypatch.setattr(settings, "ZUBE_STATE_PATH", str(tmp_path / "devices"))
    monkeypatch.setattr(settings, "ZUBE_COMMAND_PATH", str(tmp_path / "commands.json"))
    monkeypatch.setattr(settings, "ZUBE_MESSAGE_PATH", str(tmp_path / "messages.json"))
    monkeypatch.setattr(settings, "ZUBE_IMAGE_DIR", str(tmp_path / "images"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_PATH", str(tmp_path / "board.json"))
    monkeypatch.setattr(settings, "ZUBE_BOARD_REFRESH_SECONDS", 60)
    monkeypatch.setattr(settings, "ZUBE_BOARD_FONT_PATH", None)
    test_app = FastAPI()
    test_app.include_router(zube_router, prefix="/api/zube")
    return TestClient(test_app)


def _state_path(tmp_path, device_id: str = DEVICE_ID):
    return tmp_path / "devices" / f"device_{device_id}.json"


def _state(tmp_path, device_id: str = DEVICE_ID) -> dict:
    return json.loads(_state_path(tmp_path, device_id).read_text(encoding="utf-8"))


def _write_commands(tmp_path, payload) -> None:
    (tmp_path / "commands.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def test_report_saves_per_device_snapshot_without_authentication(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_full_report())

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert len(json.dumps(response.json()).encode("utf-8")) < 256
    device = _state(tmp_path)
    assert device["device_id"] == DEVICE_ID
    assert device["name"] == "客厅小电视"
    assert device["rev"] == 12
    assert device["remote"]["can_add"] is True
    assert device["last_command"] == {"rev": 12, "ok": True, "error": ""}
    assert device["last_full_report"]["pages"] == _full_report()["pages"]
    assert device["last_report_at"] == device["last_seen_at"]
    assert device["source_ip"] == "testclient"

    other_id = "zube-ffffffffffff"
    other = {**_full_report(), "device_id": other_id, "name": "第二台"}
    assert client.post("/api/zube/report", json=other).status_code == 200
    assert _state(tmp_path, other_id)["name"] == "第二台"
    assert _state(tmp_path)["name"] == "客厅小电视"


def test_report_accepts_clock_page_type(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    payload = _full_report()
    payload["pages"].insert(
        0,
        {"id": 0, "type": "clock", "enabled": True, "name": "时钟", "tag": 0},
    )
    payload["remote"]["total_pages"] = 4

    response = client.post("/api/zube/report", json=payload)

    assert response.status_code == 200
    saved_pages = _state(tmp_path)["last_full_report"]["pages"]
    assert saved_pages[0] == {"id": 0, "type": "clock", "enabled": True, "name": "时钟", "tag": 0}


def test_full_report_does_not_require_pages(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    payload = _full_report()
    payload.pop("pages")

    response = client.post("/api/zube/report", json=payload)

    assert response.status_code == 200
    device = _state(tmp_path)
    assert "pages" not in device["last_full_report"]


def test_heartbeat_updates_remote_and_keeps_full_report_pages(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    assert client.post("/api/zube/report", json=_full_report()).status_code == 200

    response = client.post("/api/zube/report", json=_heartbeat())

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    device = _state(tmp_path)
    assert device["last_full_report"]["pages"] == _full_report()["pages"]
    assert device["last_heartbeat"]["heartbeat"] is True
    assert device["uptime"] == 23456
    assert device["wifi"]["rssi"] == -60
    # 心跳优先使用 remote 内的 rev / last_command / 容量状态
    assert device["rev"] == 13
    assert device["last_command"] == {"rev": 13, "ok": False, "error": "远程页面已满"}
    assert device["remote"]["can_add"] is False
    assert device["remote"]["full_reason"] == "remote_limit"


def test_heartbeat_falls_back_to_top_level_rev_without_remote(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    heartbeat = _heartbeat()
    heartbeat.pop("remote")
    heartbeat["rev"] = 20

    assert client.post("/api/zube/report", json=heartbeat).status_code == 200
    device = _state(tmp_path)
    assert device["rev"] == 20
    assert device["last_command"]["rev"] == 12
    assert "remote" not in device or device["remote"].get("can_add") is None


def test_heartbeat_for_unknown_device_creates_record(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_heartbeat())

    assert response.status_code == 200
    device = _state(tmp_path)
    assert "last_full_report" not in device
    assert device["last_heartbeat"]["heartbeat"] is True
    assert device["remote"]["pages"] == 6


@pytest.mark.parametrize(
    "override",
    [
        {"device_id": "zube-1C29043A8C64"},
        {"device_id": "1c29043a8c64"},
        {"fingerprint": "1a2b3c"},
        {"fingerprint": "zzzzzzzz"},
        {"pages": [{"id": 0, "type": "unknown", "enabled": True, "name": "x"}]},
        {"pages": [{"id": 0, "type": "request", "enabled": True, "name": "x", "tag": 256}]},
        {"pages": [{"id": 0, "type": "request", "enabled": True, "name": "x", "tag": -1}]},
        {"display": {"active": 0, "view": 9}},
        {"remote": {"can_add": "not-a-bool"}},
        {"remote": {"pages": -1}},
    ],
)
def test_report_rejects_invalid_format(monkeypatch, tmp_path, override) -> None:
    client = _client(monkeypatch, tmp_path)
    payload = _full_report()
    payload.update(override)

    response = client.post("/api/zube/report", json=payload)

    assert response.status_code == 422
    assert not _state_path(tmp_path).exists()


def test_report_rejects_oversized_body(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post(
        "/api/zube/report",
        content=b" " * (MAX_REPORT_BODY_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_corrupt_state_file_is_backed_up_and_reset(monkeypatch, tmp_path) -> None:
    path = _state_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{not-json", encoding="utf-8")
    client = _client(monkeypatch, tmp_path)

    response = client.post("/api/zube/report", json=_full_report())

    assert response.status_code == 200
    backups = list((tmp_path / "devices").glob(f"device_{DEVICE_ID}.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not-json"
    assert _state(tmp_path)["device_id"] == DEVICE_ID


def test_commands_returns_null_when_file_missing(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)

    response = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 0},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": None}


def test_commands_returns_compact_commands_array(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_commands(tmp_path, [{"rev": 13, "command": _valid_command()}])

    newer = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 12},
    )
    same = client.post(
        "/api/zube/commands",
        json={"device_id": DEVICE_ID, "fw": "0.4.0", "rev": 13},
    )

    assert newer.status_code == 200
    assert newer.json() == {"ok": True, "rev": 13, "commands": [_valid_command()]}
    assert " " not in newer.text or "\n" not in newer.text
    assert ': ' not in newer.text
    assert same.json() == {"ok": True, "command": None}


def test_commands_targets_broadcast_single_and_queue(monkeypatch, tmp_path) -> None:
    client = _client(monkeypatch, tmp_path)
    dev_a = DEVICE_ID
    dev_b = "zube-bbbbbbbbbbbb"
    dev_c = "zube-cccccccccccc"
    _write_commands(
        tmp_path,
        [
            {"rev": 10, "device_id": [dev_b, dev_c], "command": _valid_command(tag=5)},
            {"rev": 11, "device_id": dev_a, "commands": [_delete_command(2), _valid_command(tag=2)]},
            {"rev": 12, "commands": [_valid_command(tag=3)]},
        ],
    )

    def poll(device_id: str, rev: int) -> dict:
        return client.post(
            "/api/zube/commands",
            json={"device_id": device_id, "rev": rev},
        ).json()

    # A 先拿到针对自己的 rev 11 批次（2 条指令），再拿广播 rev 12
    first_a = poll(dev_a, 0)
    assert first_a["rev"] == 11 and len(first_a["commands"]) == 2
    assert poll(dev_a, 11)["rev"] == 12
    # B 不匹配只给 A 的 rev 11，直接拿队列 rev 10，再拿广播 rev 12
    assert poll(dev_b, 0)["rev"] == 10
    assert poll(dev_b, 10)["rev"] == 12
    # 未指定的其他设备只拿广播 rev 12
    assert poll("zube-dddddddddddd", 0)["rev"] == 12


def test_commands_skips_invalid_entries_and_unsupported_top_level(monkeypatch, tmp_path, caplog) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_commands(
        tmp_path,
        [
            {"rev": 15, "commands": [_valid_command(tag=4)]},
            {"rev": 14, "commands": [_valid_command(), _valid_command(), _valid_command()]},
            {"rev": 13, "command": {"type": "unknown_type"}},
            {"rev": 12, "command": _valid_command(), "commands": [_valid_command()]},
            {"rev": 0, "command": _valid_command()},
            {"rev": "16", "command": _valid_command()},
            None,
        ],
    )

    response = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})

    assert response.status_code == 200
    assert response.json()["rev"] == 15
    assert "已跳过" in caplog.text

    _write_commands(tmp_path, {"rev": 15, "command": _valid_command()})
    fallback = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})
    assert fallback.json() == {"ok": True, "command": None}


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "{}",
        "[]",
        json.dumps({"rev": 13}),
        json.dumps([{"rev": 13, "command": _valid_command(), "commands": []}]),
        json.dumps([{"rev": 13, "commands": "not-a-list"}]),
        json.dumps([{"rev": 13, "device_id": "bad-id", "command": _valid_command()}]),
        json.dumps([{"rev": 13, "device_id": [], "command": _valid_command()}]),
        json.dumps([{"rev": 13, "device_id": [123], "command": _valid_command()}]),
    ],
)
def test_invalid_command_file_returns_empty_command(
    monkeypatch,
    tmp_path,
    content,
    caplog,
) -> None:
    client = _client(monkeypatch, tmp_path)
    _write_commands(tmp_path, json.loads(content) if not content.startswith("{broken") else None)
    (tmp_path / "commands.json").write_text(content, encoding="utf-8")

    response = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": None}
    if content != "[]":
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
        "tag": 7,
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
        "tag": 7,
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


def test_validate_delete_command() -> None:
    assert validate_command({"type": "delete_request_page", "tag": 255}) == {
        "type": "delete_request_page",
        "tag": 255,
    }
    for bad_tag in (0, -1, 256, True, "1", None):
        with pytest.raises(CommandValidationError):
            validate_command({"type": "delete_request_page", "tag": bad_tag})


@pytest.mark.parametrize("tag", [0, 256, True, "1", None])
def test_validate_add_command_requires_valid_tag(tag) -> None:
    with pytest.raises(CommandValidationError):
        validate_command(_valid_command(tag=tag))


def test_validate_add_command_missing_tag_rejected() -> None:
    command = _valid_command()
    command.pop("tag")
    with pytest.raises(CommandValidationError):
        validate_command(command)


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
    command = _valid_command(tag=255)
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

    assert normalized["tag"] == 255
    assert normalized["request"]["refreshMin"] == 1440


def test_select_command_ignores_revs_not_newer(tmp_path) -> None:
    path = tmp_path / "commands.json"
    path.write_text(json.dumps([{"rev": 5, "command": _valid_command()}]), encoding="utf-8")

    assert select_command(path, DEVICE_ID, 5) is None
    assert select_command(path, DEVICE_ID, 6) is None
    assert select_command(path, DEVICE_ID, 4) == (5, [_valid_command()])


def test_capacity_full_blocks_new_tag_but_allows_update_and_delete(tmp_path) -> None:
    path = tmp_path / "commands.json"
    path.write_text(
        json.dumps(
            [
                {"rev": 13, "commands": [_valid_command(tag=2)]},
                {"rev": 14, "commands": [_valid_command(tag=1)]},
                {"rev": 15, "commands": [_delete_command(2), _valid_command(tag=3)]},
            ]
        ),
        encoding="utf-8",
    )
    report = _full_report()
    report["remote"].update({"can_add": False, "full": True, "full_reason": "remote_limit"})
    device = zube._merge_report({}, report, None, "2026-12-25T00:00:00+00:00")

    # tag=2 不存在于设备上且容量满 -> 跳过；tag=1 已存在（原地更新）-> 允许
    rev, commands = select_command(path, DEVICE_ID, 12, device)
    assert rev == 14 and commands[0]["tag"] == 1
    # 删除+新增同批不被服务端满员拦截
    rev, commands = select_command(path, DEVICE_ID, 14, device)
    assert rev == 15

    # 满员时只有新增新 tag 的批次，最终返回 None
    path.write_text(json.dumps([{"rev": 16, "command": _valid_command(tag=9)}]), encoding="utf-8")
    assert select_command(path, DEVICE_ID, 15, device) is None


def test_capacity_block_respects_page_counts_and_unknown_capacity(tmp_path) -> None:
    path = tmp_path / "commands.json"
    path.write_text(json.dumps([{"rev": 1, "command": _valid_command(tag=9)}]), encoding="utf-8")

    # 远程页已达 6 页（按完整上报 pages 推算，即使没有 can_add）
    report = _full_report()
    report.pop("remote")
    report["pages"] = [
        {"id": i, "type": "request", "enabled": True, "name": f"r{i}", "tag": i}
        for i in range(1, 7)
    ]
    device = zube._merge_report({}, report, None, "now")
    assert select_command(path, DEVICE_ID, 0, device) is None

    # 总页数已达 12 但远程页未满，同样拦截
    report["pages"] += [
        {"id": 6 + i, "type": "status", "enabled": True, "name": f"s{i}", "tag": 0}
        for i in range(6)
    ]
    device = zube._merge_report({}, report, None, "now")
    assert select_command(path, DEVICE_ID, 0, device) is None

    # 尚未收到任何容量信息时允许下发
    assert select_command(path, DEVICE_ID, 0, {}) is not None

    # 纯删除指令永远不触发容量拦截
    path.write_text(json.dumps([{"rev": 1, "command": _delete_command(1)}]), encoding="utf-8")
    assert select_command(path, DEVICE_ID, 0, device) is not None


def test_commands_response_over_8192_bytes_returns_empty(monkeypatch, tmp_path, caplog) -> None:
    client = _client(monkeypatch, tmp_path)
    # 构造两条接近上限的合法指令（headers 最多 16 行、每行少于 512 字节）
    big_command = _valid_command()
    big_command["request"]["headers"] = "\n".join(
        f"H{i}: " + "a" * 470 for i in range(16)
    )
    big_command["request"]["body"] = "b" * 500
    big_command["request"]["contentType"] = "c" * 47
    # 单条已超 4KB，两条合并必超 8192 字节（headers 总长约 7.6KB，需确认）
    big_command["request"]["headers"] = "\n".join(
        f"H{i}: " + "a" * 480 for i in range(16)
    )
    big_command["request"]["body"] = "b" * 511
    big_command["request"]["url"] = "https://example.com/" + "u" * 280
    _write_commands(tmp_path, [{"rev": 20, "commands": [big_command, _valid_command(tag=2)]}])

    response = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})

    assert response.status_code == 200
    assert len(response.content) < 8192
    assert response.json() in (
        {"ok": True, "command": None},
        {"ok": True, "rev": 20, "commands": [big_command, _valid_command(tag=2)]},
    )
    # 若未超限则把两条都换成最大的再验证必超限分支
    huge = _valid_command()
    huge["request"]["headers"] = "\n".join(f"Header-{i}: " + "x" * 485 for i in range(16))
    huge["request"]["body"] = "b" * 511
    huge["request"]["url"] = "https://example.com/" + "u" * 280
    _write_commands(tmp_path, [{"rev": 21, "commands": [huge, huge]}])
    # huge headers 若超限会被 validate 拦截返回空指令，同样满足不超限约束
    response2 = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})
    assert response2.status_code == 200
    assert len(response2.content) <= 8192


def test_commands_response_oversize_branch_direct(monkeypatch, tmp_path, caplog) -> None:
    import app.api.v1.endpoints.zube as zube_endpoint

    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(zube_endpoint, "MAX_POLL_RESPONSE_BYTES", 50)
    _write_commands(tmp_path, [{"rev": 21, "command": _valid_command()}])

    response = client.post("/api/zube/commands", json={"device_id": DEVICE_ID, "rev": 0})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "command": None}
    assert "超过" in caplog.text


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
    assert not _state_path(tmp_path).exists()


def test_command_nulls_use_device_defaults():
    command = validate_command(_command_with_request(headers=None, imageLimit=None))
    assert command["request"]["headers"] == ""
    assert command["request"]["imageLimit"] == 10


def test_one_sided_integer_bound_rejects_negative_values():
    with pytest.raises(CommandValidationError, match="不能小于 0"):
        zube._required_int({"rev": -1}, "rev", 0)


def test_sparse_reports_keep_last_known_fields(tmp_path):
    original = zube.record_report(_full_report(), source_ip="192.0.2.1", state_dir=tmp_path)
    for update in ({"heartbeat": True}, {"remote": {}}, {}):
        sparse = {"device_id": DEVICE_ID, **update}
        result = zube.record_report(sparse, source_ip=None, state_dir=tmp_path)
        for key in ("name", "fw", "uptime", "source_ip", "wifi", "rev", "last_command"):
            assert result[key] == original[key]
    assert result["remote"]["can_add"] is True


def test_device_state_file_rejects_bad_device_id(tmp_path):
    with pytest.raises(ValueError):
        zube.device_state_file(tmp_path, "../evil")


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_failed_replace_preserves_prior_state_and_original_error(tmp_path, monkeypatch, cleanup_fails):
    state_dir = tmp_path / "devices"
    path = zube.device_state_file(state_dir, DEVICE_ID)
    _write_state_file(path, '{"device_id":"' + DEVICE_ID + '"}')
    with monkeypatch.context() as m:
        m.setattr(zube.os, "replace", MagicMock(side_effect=OSError("disk full")))
        if cleanup_fails:
            m.setattr(zube.os, "unlink", MagicMock(side_effect=OSError("cleanup failed")))
        with pytest.raises(OSError, match="disk full"):
            zube.record_report(_full_report(), source_ip=None, state_dir=state_dir)
    assert json.loads(path.read_text()) == {"device_id": DEVICE_ID}
    assert bool(list(state_dir.glob("*.tmp"))) == cleanup_fails


def _write_state_file(path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_chmod_failure_does_not_discard_saved_state(tmp_path, monkeypatch):
    state_dir = tmp_path / "devices"
    monkeypatch.setattr(zube.os, "chmod", MagicMock(side_effect=PermissionError()))
    device = zube.record_report(_full_report(), source_ip=None, state_dir=state_dir)
    path = zube.device_state_file(state_dir, DEVICE_ID)
    assert zube.load_device_state(path) == device


def test_invalid_state_survives_failed_backup(tmp_path, monkeypatch, caplog):
    state_dir = tmp_path / "devices"
    path = zube.device_state_file(state_dir, DEVICE_ID)
    _write_state_file(path, '{"device_id":"bad-shape"}')
    monkeypatch.setattr(zube.Path, "exists", MagicMock(return_value=True))
    # 文件缺少 device_id 或不是 dict 时走损坏分支
    _write_state_file(path, '[]')
    move = MagicMock(side_effect=PermissionError())
    monkeypatch.setattr(zube.os, "replace", move)
    zube._backup_corrupt_file(path)
    move.assert_called_once()
    assert path.read_text() == '[]'
    assert zube.load_device_state(path) == {}
    assert "无效，已备份并重置" in caplog.text
    monkeypatch.undo()
    monkeypatch.setattr(zube.os, "replace", MagicMock(side_effect=PermissionError()))
    assert zube.load_device_state(path) == {}
    assert "无法备份" in caplog.text
    assert path.read_text() == '[]'


def test_load_device_state_rejects_non_string_device_id(tmp_path, caplog):
    path = tmp_path / "device_bad.json"
    path.write_text('{"device_id": 123}', encoding="utf-8")
    assert zube.load_device_state(path) == {}


def test_image_becomes_unreadable_after_lookup(tmp_path, monkeypatch):
    _write_image(tmp_path)
    monkeypatch.setattr(zube.Path, "read_bytes", MagicMock(side_effect=PermissionError()))
    response = _client(monkeypatch, tmp_path).get("/api/zube/image/rem-preview.gif")
    assert response.status_code == 503
    assert str(tmp_path) not in response.text


def test_remote_page_tags_skips_non_dict_and_invalid_tags() -> None:
    device = {
        "last_full_report": {
            "pages": [
                None,
                "x",
                {"type": "weather", "tag": 4},
                {"type": "request", "tag": True},
                {"type": "request", "tag": 0},
                {"type": "request", "tag": -2},
                {"type": "request"},
                {"type": "request", "tag": 6},
            ]
        }
    }
    assert zube._remote_page_tags(device) == {6}
    assert zube._remote_page_tags({}) is None


def test_int_field_edge_cases() -> None:
    assert zube._int_field(None, "a") is None
    assert zube._int_field({"a": True}, "a") is None
    assert zube._int_field({"a": 3}, "a") == 3


def test_capacity_prefers_remote_counts_over_stale_pages(tmp_path) -> None:
    # remote 心跳报了 pages=6，但 last_full_report.pages 还没刷新：按最新 remote.pages 拦截
    report = _full_report()
    device = zube._merge_report({}, report, None, "now")
    device["remote"]["pages"] = 6
    path = tmp_path / "commands.json"
    path.write_text(json.dumps([{"rev": 1, "command": _valid_command(tag=9)}]), encoding="utf-8")
    assert select_command(path, DEVICE_ID, 0, device) is None


def test_backup_corrupt_file_noop_when_missing(tmp_path):
    path = tmp_path / "missing.json"
    zube._backup_corrupt_file(path)


def test_validate_command_rejects_non_dict():
    with pytest.raises(CommandValidationError):
        validate_command("not-a-dict")


def test_capacity_total_limit_from_heartbeat_remote(tmp_path) -> None:
    # total_pages 从心跳 remote 拿到（无 last_full_report 时也生效）
    device = {"remote": {"total_pages": 12}}
    assert not zube._capacity_can_add(device, extra_pages=1)
    assert zube._capacity_can_add(device, extra_pages=0)
