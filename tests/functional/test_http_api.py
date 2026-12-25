from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
import requests

pytestmark = pytest.mark.functional


def test_root_and_openapi_expose_only_active_http_features(
    base_url: str,
    prepared_backend: None,
) -> None:
    root = requests.get(f"{base_url}/", timeout=5)
    assert root.status_code == 200
    assert root.json()["message"] == "欢迎使用 Z 收集系统 API"

    schema = requests.get(f"{base_url}/api/v1/openapi.json", timeout=5).json()
    paths = set(schema["paths"])
    assert paths == {
        "/",
        "/api/v1/notion-ingest/",
        "/api/v1/notion-ingest/mappings",
        "/api/v1/notion-ingest/mappings/{database_id}",
        "/api/v1/rest-records/",
        "/api/v1/rest-records/annual-summary/{year}",
        "/api/v1/rest-records/annual-summary/{year}/table",
        "/api/v1/rest-records/sessions",
        "/api/v1/rest-records/sessions/{anchor_record_id}",
        "/api/v1/sport-records/",
        "/api/zube/board",
        "/api/zube/feed/{slug}",
        "/api/zube/admin/board",
        "/api/zube/admin/commands",
        "/api/zube/admin/commands/{rev}",
        "/api/zube/admin/feeds",
        "/api/zube/admin/feeds/{slug}",
        "/api/zube/admin/feeds/preview",
        "/api/zube/admin/messages",
        "/api/zube/admin/messages/{key}",
        "/api/zube/admin/overview",
        "/api/zube/commands",
        "/api/zube/image/{name}",
        "/api/zube/message/{key}",
        "/api/zube/report",
    }


def test_authentication_and_input_boundaries(
    base_url: str,
    auth_headers: dict[str, str],
    prepared_backend: None,
) -> None:
    assert requests.get(f"{base_url}/api/v1/rest-records/", timeout=5).status_code == 401
    assert requests.post(f"{base_url}/api/v1/notion-ingest/", timeout=5).status_code == 401
    assert requests.get(
        f"{base_url}/api/v1/rest-records/",
        headers={"Authorization": "Bearer invalid"},
        timeout=5,
    ).status_code == 401
    assert requests.post(
        f"{base_url}/api/v1/rest-records/",
        headers=auth_headers,
        json={"rest_type": 2},
        timeout=5,
    ).status_code == 422
    assert requests.get(
        f"{base_url}/api/v1/rest-records/?skip=-1",
        headers=auth_headers,
        timeout=5,
    ).status_code == 422
    assert requests.get(
        f"{base_url}/api/v1/rest-records/annual-summary/1900",
        headers=auth_headers,
        timeout=5,
    ).status_code == 422


def test_zube_public_endpoints_work_without_authentication(
    base_url: str,
    prepared_backend: None,
) -> None:
    device_id = "zube-1c29043a8c64"
    report = requests.post(
        f"{base_url}/api/zube/report",
        json={
            "device_id": device_id,
            "name": "功能测试设备",
            "fw": "0.4.0",
            "fingerprint": "1a2b3c4d",
            "uptime": 100,
            "wifi": {"ssid": "test", "rssi": -50, "ip": "192.168.1.23"},
            "remote": {"rev": 12, "last_command": {"rev": 12, "ok": True, "error": ""}},
        },
        timeout=5,
    )
    assert report.status_code == 200, report.text
    assert report.json() == {"ok": True}

    heartbeat = requests.post(
        f"{base_url}/api/zube/report",
        json={
            "device_id": device_id,
            "heartbeat": True,
            "fingerprint": "1a2b3c4d",
            "uptime": 200,
            "rev": 12,
            "last_command": {"rev": 12, "ok": True, "error": ""},
        },
        timeout=5,
    )
    assert heartbeat.status_code == 200, heartbeat.text
    assert heartbeat.json() == {"ok": True}

    commands = requests.post(
        f"{base_url}/api/zube/commands",
        json={"device_id": device_id, "fw": "0.4.0", "rev": 0},
        timeout=5,
    )
    assert commands.status_code == 200, commands.text
    payload = commands.json()
    assert payload["ok"] is True
    assert "command" in payload or "commands" in payload

    invalid = requests.post(
        f"{base_url}/api/zube/report",
        json={"device_id": "bad", "fingerprint": "1a2b3c4d"},
        timeout=5,
    )
    assert invalid.status_code == 422


def test_zube_content_endpoints_work_without_authentication(
    base_url: str,
    prepared_backend: None,
) -> None:
    message = requests.get(f"{base_url}/api/zube/message/0001", timeout=5)
    assert message.status_code == 200, message.text
    assert message.headers["Content-Type"] == "application/json; charset=utf-8"
    assert message.headers["Cache-Control"] == "no-store"
    assert int(message.headers["Content-Length"]) == len(message.content)
    assert message.json() == {"message": "Hello World"}

    post_message = requests.post(f"{base_url}/api/zube/message/0002", timeout=5)
    assert post_message.status_code == 200, post_message.text
    assert post_message.json() == {"message": "你好，这里是 Z 收集系统"}

    missing_key = requests.get(f"{base_url}/api/zube/message/9999", timeout=5)
    assert missing_key.status_code == 404

    image = requests.get(f"{base_url}/api/zube/image/rem-preview.gif", timeout=5)
    assert image.status_code == 200
    assert image.headers["Content-Type"] == "image/gif"
    assert image.headers["Cache-Control"] == "no-store"
    assert int(image.headers["Content-Length"]) == len(image.content)
    assert image.content.startswith(b"GIF89a")

    head_image = requests.head(f"{base_url}/api/zube/image/rem-preview.gif", timeout=5)
    assert head_image.status_code == 200
    assert head_image.headers["Content-Type"] == "image/gif"
    assert int(head_image.headers["Content-Length"]) == len(image.content)
    assert head_image.content == b""

    missing_image = requests.get(f"{base_url}/api/zube/image/missing.gif", timeout=5)
    assert missing_image.status_code == 404

    board = requests.get(f"{base_url}/api/zube/board", timeout=5)
    assert board.status_code == 200
    assert board.headers["Content-Type"] == "image/png"
    assert board.headers["Cache-Control"] == "no-store"
    assert int(board.headers["Content-Length"]) == len(board.content)
    assert board.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert int.from_bytes(board.content[16:20], "big") == 240
    assert int.from_bytes(board.content[20:24], "big") == 240


def test_sleep_record_full_http_flow(
    base_url: str,
    auth_headers: dict[str, str],
    prepared_backend: None,
) -> None:
    sleep = requests.post(
        f"{base_url}/api/v1/rest-records/",
        headers=auth_headers,
        json={
            "rest_type": 0,
            "city": "上海",
            "wifi_name": "Functional-WiFi",
            "latitude": 31.2304,
            "longitude": 121.4737,
        },
        timeout=5,
    )
    assert sleep.status_code == 201, sleep.text

    year = datetime.now().year
    china_tz = timezone(timedelta(hours=8))
    connection = psycopg2.connect(
        host="127.0.0.1",
        port=int(__import__("os").environ.get("FUNCTIONAL_TEST_DB_PORT", "15432")),
        user="functional",
        password="functional",
        dbname="functional",
    )
    with connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE rest_records SET rest_time = %s WHERE id = %s",
                (
                    int((datetime.now(tz=china_tz) - timedelta(hours=8)).timestamp()),
                    sleep.json()["id"],
                ),
            )
    connection.close()

    wake = requests.post(
        f"{base_url}/api/v1/rest-records/",
        headers=auth_headers,
        json={"city": "上海"},
        timeout=5,
    )
    assert wake.status_code == 201, wake.text
    assert wake.json()["rest_type"] == 1

    sleep_at = int(datetime(year, 1, 2, 23, 0, tzinfo=china_tz).timestamp())
    wake_at = int(datetime(year, 1, 3, 7, 0, tzinfo=china_tz).timestamp())
    connection = psycopg2.connect(
        host="127.0.0.1",
        port=int(__import__("os").environ.get("FUNCTIONAL_TEST_DB_PORT", "15432")),
        user="functional",
        password="functional",
        dbname="functional",
    )
    with connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE rest_records SET rest_time = %s, month_str = '01月' WHERE id = %s",
                (sleep_at, sleep.json()["id"]),
            )
            cursor.execute(
                "UPDATE rest_records SET rest_time = %s, month_str = '01月' WHERE id = %s",
                (wake_at, wake.json()["id"]),
            )
    connection.close()

    records = requests.get(
        f"{base_url}/api/v1/rest-records/?limit=1",
        headers=auth_headers,
        timeout=5,
    )
    assert records.status_code == 200
    assert len(records.json()) == 1
    assert records.json()[0]["rest_type"] == 1

    table = requests.get(
        f"{base_url}/api/v1/rest-records/annual-summary/{year}/table",
        headers=auth_headers,
        timeout=5,
    )
    assert table.status_code == 200, table.text
    assert table.json()["count"] == 1
    assert table.json()["records"][0]["duration"] == 8.0

    summary = requests.get(
        f"{base_url}/api/v1/rest-records/annual-summary/{year}",
        headers=auth_headers,
        timeout=5,
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["overview"]["avg_duration_hrs"] == 8.0

    dashboard = requests.get(
        f"{base_url}/api/v1/rest-records/sessions?scope=year&period={year}",
        headers=auth_headers,
        timeout=5,
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["summary"]["average_duration_hours"] == 8.0
    assert dashboard.json()["records"][0]["sleep_date"] == f"{year}-01-03"


def test_notion_ingest_maps_exercise_and_keeps_unmapped_events(
    base_url: str,
    auth_headers: dict[str, str],
    prepared_backend: None,
) -> None:
    database_id = "exercise-database-id"
    mapping = requests.put(
        f"{base_url}/api/v1/notion-ingest/mappings/{database_id}",
        headers=auth_headers,
        json={
            "business_type": "exercise",
            "display_name": "日常运动记录",
            "description": "来自 iOS 快捷指令；时长单位为分钟。",
        },
        timeout=5,
    )
    assert mapping.status_code == 200, mapping.text

    connection = psycopg2.connect(
        host="127.0.0.1",
        port=int(__import__("os").environ.get("FUNCTIONAL_TEST_DB_PORT", "15432")),
        user="functional",
        password="functional",
        dbname="functional",
    )
    with connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO notion_select_option_mappings (option_id, name) VALUES (%s, %s)",
                ("exercise-option-running", "跑步"),
            )
    connection.close()

    payload = {
        "parent": {"type": "database_id", "database_id": database_id},
        "properties": {
            "运动类型": {
                "type": "select",
                "select": {
                    "id": "exercise-option-running",
                    "name": "exercise-option-running",
                    "color": "blue",
                },
            },
            "月份": {
                "type": "title",
                "title": [{"type": "text", "text": {"content": "09月"}}],
            },
            "城市": {
                "type": "rich_text",
                "rich_text": [{"type": "text", "text": {"content": "上海市"}}],
            },
            "时长": {"type": "number", "number": 1},
            "记录时间": {
                "type": "date",
                "date": {"start": "2026-09-02T16:01:35+08:00"},
            },
            "日期": {"type": "date", "date": {"start": "2026-09-02"}},
        },
        "idempotency_key": "exercise-event-1",
    }
    accepted = requests.post(
        f"{base_url}/api/v1/notion-ingest/",
        headers=auth_headers,
        json=payload,
        timeout=5,
    )
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["business_type"] == "exercise"
    assert accepted.json()["mapping_name"] == "日常运动记录"
    assert accepted.json()["delivery_status"] == "pending"

    duplicate = requests.post(
        f"{base_url}/api/v1/notion-ingest/",
        headers=auth_headers,
        json=payload,
        timeout=5,
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["event_id"] == accepted.json()["event_id"]

    invalid = {**payload, "idempotency_key": "exercise-event-invalid"}
    invalid["properties"] = {**payload["properties"], "时长": {"type": "number", "number": -1}}
    rejected = requests.post(
        f"{base_url}/api/v1/notion-ingest/",
        headers=auth_headers,
        json=invalid,
        timeout=5,
    )
    assert rejected.status_code == 422

    unmapped = requests.post(
        f"{base_url}/api/v1/notion-ingest/",
        headers=auth_headers,
        json={
            "parent": {"type": "database_id", "database_id": "unmapped-database-id"},
            "properties": {"名称": {"type": "title", "title": []}},
            "idempotency_key": "unmapped-event-1",
        },
        timeout=5,
    )
    assert unmapped.status_code == 202, unmapped.text
    assert unmapped.json()["business_type"] is None

    sport_dashboard = requests.get(
        f"{base_url}/api/v1/sport-records/?scope=year&period=2026",
        headers=auth_headers,
        timeout=5,
    )
    assert sport_dashboard.status_code == 200, sport_dashboard.text
    assert sport_dashboard.json()["summary"]["total_duration_minutes"] == 1
    assert sport_dashboard.json()["records"][0]["duration_minutes"] == 1
    assert sport_dashboard.json()["records"][0]["is_marker"] is False

    connection = psycopg2.connect(
        host="127.0.0.1",
        port=int(__import__("os").environ.get("FUNCTIONAL_TEST_DB_PORT", "15432")),
        user="functional",
        password="functional",
        dbname="functional",
    )
    with connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT sport_type FROM sport_record")
            assert cursor.fetchone()[0] == "跑步"
            cursor.execute("SELECT count(*) FROM notion_ingest_events")
            assert cursor.fetchone()[0] == 2
            cursor.execute("SELECT count(*) FROM notion_deliveries WHERE status = 'pending'")
            assert cursor.fetchone()[0] == 2
    connection.close()


def test_deprecated_routes_are_unreachable(
    base_url: str,
    prepared_backend: None,
) -> None:
    for method, path in (
        ("GET", "/api/v1/gtd-tasks/"),
        ("POST", "/api/v1/gtd-tasks/"),
        ("GET", "/api/v1/telegram/"),
        ("POST", "/api/v1/telegram/download"),
        ("GET", "/api/v1/video-process/"),
        ("POST", "/api/v1/video-process/"),
        ("POST", "/api/v1/video-process/parse-url"),
        ("GET", "/api/v1/video-process/example"),
        ("GET", "/downloads/example"),
    ):
        response = requests.request(method, f"{base_url}{path}", timeout=5, allow_redirects=False)
        assert response.status_code == 404, (method, path)


def test_cross_year_session_bounds_and_scoped_delete(base_url, prepared_backend, auth_headers):
    """日期窗口两侧都必须参与配对，删除不能越过当前用户边界。"""
    from os import environ
    from uuid import uuid4

    ids = [str(uuid4()) for _ in range(5)]
    with psycopg2.connect(host="127.0.0.1", port=int(environ.get("FUNCTIONAL_TEST_DB_PORT", "15432")),
                          user="functional", password="functional", dbname="functional") as db:
        with db.cursor() as cursor:
            cursor.execute("INSERT INTO users VALUES ('boundary', 'boundary-key', NOW(), NOW())")
            for i, value in enumerate(("2024-12-31T23:10", "2025-01-01T07:10", "2025-01-31T23:00",
                                       "2025-02-01T06:00", "2025-02-01T07:00")):
                ts = int(datetime.fromisoformat(value + "+08:00").timestamp())
                cursor.execute("""INSERT INTO rest_records
                    (id,user_id,rest_time,rest_type,month_str,created_at,updated_at)
                    VALUES (%s,'boundary',%s,%s,'test',0,0)""", (ids[i], ts, (0, 1, 0, 1, 1)[i]))
    db.close()
    url = base_url + "/api/v1/rest-records/sessions"
    headers = {"Authorization": "Bearer boundary-key"}
    january = requests.get(url, params={"period": "2025-01"}, headers=headers, timeout=5).json()
    assert january["pagination"]["total_items"] == 1
    assert january["records"][0]["duration_hours"] == 8
    assert requests.delete(f"{url}/{ids[0]}", headers=auth_headers, timeout=5).status_code == 404
    deleted = requests.delete(f"{url}/{ids[0]}", headers=headers, timeout=5).json()
    assert set(deleted["deleted_record_ids"]) == set(ids[:2])
    february = requests.get(url, params={"period": "2025-02"}, headers=headers, timeout=5).json()
    assert february["summary"]["complete_sessions"] == february["summary"]["incomplete_sessions"] == 1


def test_zube_admin_and_feed_endpoints_work_without_authentication(
    base_url: str,
    prepared_backend: None,
) -> None:
    from io import BytesIO
    from PIL import Image

    overview = requests.get(f"{base_url}/api/zube/admin/overview", timeout=5)
    assert overview.status_code == 200
    assert "devices" in overview.json()

    created = requests.post(
        f"{base_url}/api/zube/admin/feeds",
        json={"title": "功能测试文字", "source": {"kind": "static", "text": "功能测试 240 图"}},
        timeout=5,
    )
    assert created.status_code == 201, created.text
    slug = created.json()["feed"]["slug"]

    feed = requests.get(f"{base_url}/api/zube/feed/{slug}", timeout=5)
    assert feed.status_code == 200
    assert feed.headers["Content-Type"] == "image/png"
    assert feed.headers["Cache-Control"] == "no-store"
    img = Image.open(BytesIO(feed.content))
    assert img.size == (240, 240)

    queued = requests.post(
        f"{base_url}/api/zube/admin/commands",
        json={
            "device_id": "zube-1c29043a8c64",
            "command": {
                "type": "add_request_page",
                "tag": 21,
                "name": "功能测试",
                "request": {"kind": 1, "url": f"{base_url}/api/zube/feed/{slug}", "method": 0, "refreshMin": 5, "imageLimit": 1},
            },
        },
        timeout=5,
    )
    assert queued.status_code == 201, queued.text
    assert queued.json()["created"][0]["command"]["request"]["url"] == f"{base_url}/api/zube/feed/{slug}"

    assert requests.delete(f"{base_url}/api/zube/admin/feeds/{slug}", timeout=5).status_code == 200
    assert requests.get(f"{base_url}/api/zube/feed/{slug}", timeout=5).status_code == 404
