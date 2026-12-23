from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.v1.endpoints.rest_records import get_rest_records
from app.services import notion
from app.services.bark import BarkService
from app.services.notion import NotionService


@pytest.fixture(autouse=True)
def isolated_notion_client(monkeypatch):
    """每个用例独立使用本地客户端，避免连接缓存跨测试共享。"""
    notion._client.cache_clear()
    monkeypatch.setattr(notion, "Client", MagicMock())
    yield
    notion._client.cache_clear()


def test_rest_record_list_applies_pagination() -> None:
    records = [SimpleNamespace(id="record-1")]
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value.order_by.return_value.offset.return_value.limit.return_value.all.return_value = records

    result = get_rest_records(
        db=db,
        current_user=SimpleNamespace(id="user-1"),
        skip=5,
        limit=10,
    )

    assert result == records
    query.filter.return_value.order_by.return_value.offset.assert_called_once_with(5)
    query.filter.return_value.order_by.return_value.offset.return_value.limit.assert_called_once_with(10)


@pytest.mark.asyncio
async def test_notion_rest_title_uses_month() -> None:
    service = NotionService(token="test-token")
    service.create_page = AsyncMock(return_value="page-id")
    record = {
        "month_str": "07月",
        "rest_time": 1_700_000_000,
        "city": "上海",
    }

    result = await service.add_rest_record("database-id", record)

    assert result == "page-id"
    service.create_page.assert_awaited_once()
    assert service.create_page.await_args.kwargs["title_property"] == "月份"
    assert service.create_page.await_args.kwargs["title_content"] == "07月"


@pytest.mark.asyncio
async def test_bark_requires_device_key() -> None:
    service = BarkService(base_url="https://example.test")

    with pytest.raises(ValueError, match="device_key"):
        await service.send_notification("标题", "内容")


@pytest.mark.asyncio
async def test_notion_create_page_formats_active_properties() -> None:
    service = NotionService(token="test-token")
    service.client.pages.create = MagicMock(return_value={"id": "page-id"})

    result = await service.create_page(
        database_id="database-id",
        properties={
            "月份": {"type": "title", "value": "07月"},
            "城市": {"type": "text", "value": "上海"},
            "时长": {"type": "number", "value": 8},
        },
        title_property="月份",
        title_content="07月",
    )

    assert result == "page-id"
    properties = service.client.pages.create.call_args.kwargs["properties"]
    assert properties["月份"]["title"][0]["text"]["content"] == "07月"
    assert properties["城市"]["rich_text"][0]["text"]["content"] == "上海"
    assert properties["时长"]["number"] == 8.0


@pytest.mark.asyncio
async def test_notion_create_page_returns_none_on_client_error() -> None:
    service = NotionService(token="test-token")
    service.client.pages.create = MagicMock(side_effect=RuntimeError("offline"))

    result = await service.create_page(
        database_id="database-id",
        properties={"月份": {"type": "title", "value": "07月"}},
    )

    assert result is None


@pytest.mark.asyncio
async def test_notion_create_page_from_payload_forwards_standard_request() -> None:
    service = NotionService(token="test-token")
    service.client.pages.create = MagicMock(return_value={"id": "page-id"})
    payload = {
        "parent": {"type": "database_id", "database_id": "database-id"},
        "properties": {"名称": {"title": []}},
    }

    assert await service.create_page_from_payload(payload) == "page-id"
    service.client.pages.create.assert_called_once_with(**payload)


@pytest.mark.asyncio
async def test_bark_rest_notification_builds_expected_message() -> None:
    service = BarkService(base_url="https://example.test")
    service.send_notification = AsyncMock(return_value=True)

    result = await service.send_rest_notification(
        device_key="device",
        rest_type=0,
        location="上海",
    )

    assert result is True
    service.send_notification.assert_awaited_once_with(
        title="睡眠提醒",
        content="记录睡眠时间\n位置：上海",
        device_key="device",
        level="timeSensitive",
        sound="bell",
        group="rest_records",
    )


@pytest.mark.asyncio
async def test_bark_does_not_copy_device_key_into_query(monkeypatch):
    client = AsyncMock()
    client.get.return_value = SimpleNamespace(status_code=200)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=client)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("app.services.bark.httpx.AsyncClient", factory)
    assert await BarkService("https://example.test", "device").send_notification("test", "a/b")
    assert client.get.call_args.args[0] == "https://example.test/device/test/a%2Fb"
    assert "url" not in client.get.call_args.kwargs["params"]


@pytest.mark.parametrize("source", ["orm", "schema", "missing_time"])
async def test_notion_sleep_inputs_use_beijing_day(monkeypatch, source):
    from uuid import uuid4

    from app.models.rest_record import RestRecord as Row
    from app.schemas.rest_record import RestRecord as Response

    instant = datetime(2024, 2, 29, 16, tzinfo=timezone.utc)
    values = dict(id=uuid4(), user_id="user", rest_time=int(instant.timestamp()), month_str="03月",
                  created_at=0, updated_at=0, city="上海")
    if source == "schema":
        record = Response(**values)
    elif source == "orm":
        record = Row(**values)
    else:
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz)

        monkeypatch.setattr(notion, "datetime", Clock)
        record = {"city": "上海"}

    service = NotionService("test-token")
    service.create_page = AsyncMock(return_value="page")
    assert await service.add_rest_record("db", record) == "page"
    properties = service.create_page.await_args.kwargs["properties"]
    assert properties["记录时间"]["value"] == "2024-03-01T00:00:00+08:00"
    assert properties["日期"]["value"] == "2024-03-01"
    assert properties["月份"]["value"] == "03月"
    assert service.create_page.await_args.kwargs["title_content"] == "03月"
    assert properties["城市"]["value"] == "上海"


async def test_notion_formats_dates_and_select_without_network():
    service = NotionService("test-token")
    service.create_page_from_payload = AsyncMock(return_value="page")
    properties = {
        "标题": {"type": "title", "value": "标题"},
        "日期": {"type": "date", "value": "2024-02-29"},
        "时间": {"type": "date", "value": 0},
        "类型": {"type": "select", "value": "跑步"},
    }
    assert await service.create_page("db", properties) == "page"
    sent = service.create_page_from_payload.await_args.args[0]["properties"]
    assert sent["日期"] == {"date": {"start": "2024-02-29"}}
    assert sent["时间"]["date"]["start"] == datetime.fromtimestamp(0).isoformat()
    assert sent["类型"] == {"select": {"name": "跑步"}}


async def test_notion_unknown_property_is_not_transmitted(caplog):
    service = NotionService("test-token")
    service.create_page_from_payload = AsyncMock()
    assert await service.create_page("db", {"test": {"type": "sensitive-input"}}) is None
    service.create_page_from_payload.assert_not_awaited()
    assert "ValueError" in caplog.text and "sensitive-input" not in caplog.text


async def test_bark_optional_parameters_and_error_redaction(monkeypatch, caplog):
    client = AsyncMock()
    client.get.side_effect = [SimpleNamespace(status_code=503), TimeoutError("private-token")]
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = client
    monkeypatch.setattr("app.services.bark.httpx.AsyncClient", factory)
    service = BarkService("https://unit.invalid", "private-token")
    assert not await service.send_notification(
        "标题", "内容", sound="bell", icon="icon", group="unit", url="link",
        copy="text", badge=0, is_archive=False,
    )
    assert client.get.await_args.kwargs["params"] == {
        "level": "timeSensitive", "isArchive": "0", "sound": "bell", "icon": "icon",
        "group": "unit", "url": "link", "copy": "text", "badge": "0",
    }
    assert not await service.send_rest_notification("private-token", 1)
    assert "TimeoutError" in caplog.text and "private-token" not in caplog.text
