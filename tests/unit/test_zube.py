import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints.zube import router as zube_router
from app.core.config import settings
from app.services.zube import (
    CommandValidationError,
    MAX_REPORT_BODY_BYTES,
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
