import asyncio
import runpy
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import notion_ingest
from app.models.notion_ingest import (
    NotionDelivery,
    NotionIngestEvent,
    NotionSelectOptionMapping,
)
from app.schemas.notion_ingest import NotionDatabaseMappingUpsert, NotionIngestRequest
from app.services.notion_ingest import MappingValidationError, mapper_for_business_type, parse_mapping
from app.workers import notion_delivery


def exercise_properties(**overrides):
    properties = {
        "运动类型": {
            "type": "select",
            "select": {
                "id": "notion-option-id",
                "name": "跑步",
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
    }
    properties.update(overrides)
    return properties


def notion_request(**overrides) -> NotionIngestRequest:
    body = {
        "parent": {"type": "database_id", "database_id": "exercise-db"},
        "properties": exercise_properties(),
    }
    body.update(overrides)
    return NotionIngestRequest(**body)


def test_exercise_mapper_parses_standard_notion_properties() -> None:
    parsed = parse_mapping("exercise_notion_v1", exercise_properties())

    assert parsed["sport_type_option_id"] == "notion-option-id"
    assert parsed["duration"] == 1.0
    assert parsed["occurred_at"].isoformat() == "2026-09-02T16:01:35+08:00"
    assert parsed["occurred_on"].isoformat() == "2026-09-02"
    assert parsed["city"] == "上海市"


def test_business_type_selects_the_current_mapper() -> None:
    assert mapper_for_business_type("exercise") == "exercise_notion_v1"


def test_exercise_mapper_rejects_invalid_mapped_input() -> None:
    with pytest.raises(MappingValidationError, match="时长"):
        parse_mapping(
            "exercise_notion_v1",
            exercise_properties(**{"时长": {"type": "number", "number": -1}}),
        )


def test_exercise_mapper_accepts_option_id_as_shortcut_name() -> None:
    parsed = parse_mapping(
        "exercise_notion_v1",
        exercise_properties(
            **{
                "运动类型": {
                    "type": "select",
                    "select": {
                        "id": "bb05a747-00a6-4c18-b7a2-32f834563dd6",
                        "name": "bb05a747-00a6-4c18-b7a2-32f834563dd6",
                        "color": "blue",
                    },
                }
            }
        ),
    )

    assert parsed["sport_type_option_id"] == "bb05a747-00a6-4c18-b7a2-32f834563dd6"


def test_exercise_mapper_rejects_missing_option_id() -> None:
    with pytest.raises(MappingValidationError, match="select.id"):
        parse_mapping(
            "exercise_notion_v1",
            exercise_properties(
                **{
                    "运动类型": {
                        "type": "select",
                        "select": {
                            "name": "跑步",
                            "color": "blue",
                        },
                    }
                }
            ),
        )


def test_notion_payload_preserves_extra_notion_page_fields() -> None:
    request = notion_request(children=[{"object": "block", "type": "paragraph"}])

    assert request.notion_payload() == {
        "parent": {"type": "database_id", "database_id": "exercise-db"},
        "properties": exercise_properties(),
        "children": [{"object": "block", "type": "paragraph"}],
    }


class FakeQuery:
    def __init__(self, result):
        self.result = result

    def filter(self, *args):
        return self

    def first(self):
        return self.result

    def one(self):
        return self.result

    def order_by(self, *args):
        return self

    def all(self):
        return self.result


class FakeDB:
    def __init__(self, mapping=None, sport_type_mapping=None):
        self.mapping = mapping
        self.sport_type_mapping = sport_type_mapping
        self.added = []
        self.committed = False

    def query(self, model):
        if model is NotionSelectOptionMapping:
            return FakeQuery(self.sport_type_mapping)
        return FakeQuery(self.mapping)

    def add(self, item):
        self.added.append(item)

    def flush(self):
        for item in self.added:
            if isinstance(item, NotionIngestEvent) and item.id is None:
                item.id = uuid4()

    def commit(self):
        self.committed = True

    def refresh(self, item):
        if item.id is None:
            item.id = uuid4()

    def rollback(self):
        raise AssertionError("不应回滚")


def test_unmapped_event_is_persisted_and_queued() -> None:
    db = FakeDB()

    result = notion_ingest.ingest_notion_page(
        request_in=notion_request(),
        db=db,
        current_user=SimpleNamespace(id="user-1"),
    )

    assert result.business_type is None
    assert result.mapping_name is None
    assert result.delivery_status == "pending"
    assert {type(item) for item in db.added} == {NotionIngestEvent, NotionDelivery}
    assert db.committed


def test_invalid_mapped_event_is_rejected_before_writes() -> None:
    db = FakeDB(
        mapping=SimpleNamespace(
            business_type="exercise",
            display_name="日常运动记录",
            mapper_key="exercise_notion_v1",
        ),
        sport_type_mapping=SimpleNamespace(name="跑步"),
    )

    with pytest.raises(HTTPException) as error:
        notion_ingest.ingest_notion_page(
            request_in=notion_request(
                properties=exercise_properties(**{"时长": {"type": "number", "number": -1}})
            ),
            db=db,
            current_user=SimpleNamespace(id="user-1"),
        )

    assert error.value.status_code == 422
    assert db.added == []


def test_mapped_exercise_event_writes_event_delivery_and_record() -> None:
    db = FakeDB(
        mapping=SimpleNamespace(
            business_type="exercise",
            display_name="日常运动记录",
            mapper_key="exercise_notion_v1",
        ),
        sport_type_mapping=SimpleNamespace(name="跑步"),
    )

    result = notion_ingest.ingest_notion_page(
        request_in=notion_request(),
        db=db,
        current_user=SimpleNamespace(id="user-1"),
    )

    assert result.business_type == "exercise"
    assert result.mapping_name == "日常运动记录"
    assert {type(item).__name__ for item in db.added} == {
        "NotionIngestEvent",
        "NotionDelivery",
        "SportRecord",
    }
    sport_record = next(item for item in db.added if type(item).__name__ == "SportRecord")
    assert sport_record.sport_type == "跑步"


def test_mapped_exercise_event_rejects_unknown_sport_type_option() -> None:
    db = FakeDB(
        mapping=SimpleNamespace(
            business_type="exercise",
            display_name="日常运动记录",
            mapper_key="exercise_notion_v1",
        )
    )

    with pytest.raises(HTTPException) as error:
        notion_ingest.ingest_notion_page(
            request_in=notion_request(),
            db=db,
            current_user=SimpleNamespace(id="user-1"),
        )

    assert error.value.status_code == 422
    assert "未配置运动类型" in error.value.detail
    assert db.added == []


def test_mapping_upsert_creates_and_updates_mapping() -> None:
    new_db = FakeDB()
    body = NotionDatabaseMappingUpsert(
        business_type="exercise",
        display_name="日常运动记录",
        description="iOS 快捷指令提交；时长单位为分钟。",
    )

    created = notion_ingest.upsert_mapping(
        mapping_in=body,
        database_id="exercise-db",
        db=new_db,
        current_user=SimpleNamespace(id="user-1"),
    )
    assert created.notion_database_id == "exercise-db"
    assert created.business_type == "exercise"
    assert created.display_name == "日常运动记录"
    assert created.description == "iOS 快捷指令提交；时长单位为分钟。"
    assert new_db.committed

    mapping = SimpleNamespace(
        business_type="other",
        display_name="旧名称",
        description=None,
        mapper_key="other",
    )
    existing_db = FakeDB(mapping=mapping)
    updated = notion_ingest.upsert_mapping(
        mapping_in=body,
        database_id="exercise-db",
        db=existing_db,
        current_user=SimpleNamespace(id="user-1"),
    )
    assert updated.business_type == "exercise"
    assert updated.display_name == "日常运动记录"
    assert updated.mapper_key == "exercise_notion_v1"
    assert existing_db.added == []


def test_list_mappings_returns_current_user_rows() -> None:
    mappings = [
        SimpleNamespace(
            notion_database_id="a",
            business_type="exercise",
            display_name="日常运动记录",
            description="说明",
            mapper_key="exercise_notion_v1",
        )
    ]
    db = FakeDB(mapping=mappings)

    assert notion_ingest.list_mappings(
        db=db,
        current_user=SimpleNamespace(id="user-1"),
    ) == mappings


@pytest.mark.asyncio
async def test_delivery_worker_marks_success(monkeypatch) -> None:
    delivery = SimpleNamespace(
        id=uuid4(),
        notion_payload={"parent": {}, "properties": {}},
        attempt_count=0,
        status=NotionDelivery.STATUS_PROCESSING,
        locked_until=1,
        notion_page_id=None,
        last_error=None,
    )
    db = MagicMock()
    db.get.return_value = delivery
    monkeypatch.setattr(notion_delivery, "SessionLocal", lambda: db)
    monkeypatch.setattr(notion_delivery, "_claim_delivery", lambda _: delivery)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "server-token")
    from app.services import notion

    monkeypatch.setattr(
        notion,
        "NotionService",
        lambda _: SimpleNamespace(create_page_from_payload=AsyncMock(return_value="page-id")),
    )

    assert await notion_delivery.deliver_one()
    assert delivery.status == NotionDelivery.STATUS_SUCCEEDED
    assert delivery.notion_page_id == "page-id"
    assert delivery.attempt_count == 1
    db.commit.assert_called_once()
    assert db.close.call_count == 2


def test_claim_delivery_locks_pending_record(monkeypatch) -> None:
    delivery = SimpleNamespace(status="pending", locked_until=None)
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value.order_by.return_value.with_for_update.return_value.first.return_value = delivery
    monkeypatch.setattr(notion_delivery, "_now", lambda: 100)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_DELIVERY_LEASE_SECONDS", 30)

    assert notion_delivery._claim_delivery(db) is delivery
    assert delivery.status == NotionDelivery.STATUS_PROCESSING
    assert delivery.locked_until == 130
    db.commit.assert_called_once()


@pytest.mark.asyncio
async def test_delivery_worker_requeues_retry(monkeypatch) -> None:
    delivery = SimpleNamespace(
        id=uuid4(),
        notion_payload={"parent": {}, "properties": {}},
        attempt_count=0,
        status=NotionDelivery.STATUS_PROCESSING,
        locked_until=1,
        notion_page_id=None,
        last_error=None,
        next_attempt_at=0,
    )
    db = MagicMock()
    db.get.return_value = delivery
    monkeypatch.setattr(notion_delivery, "SessionLocal", lambda: db)
    monkeypatch.setattr(notion_delivery, "_claim_delivery", lambda _: delivery)
    monkeypatch.setattr(notion_delivery, "_now", lambda: 100)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "server-token")
    monkeypatch.setattr(notion_delivery.settings, "NOTION_DELIVERY_RETRY_DELAY_SECONDS", 30)
    from app.services import notion

    monkeypatch.setattr(
        notion,
        "NotionService",
        lambda _: SimpleNamespace(create_page_from_payload=AsyncMock(return_value=None)),
    )

    assert await notion_delivery.deliver_one()
    assert delivery.status == NotionDelivery.STATUS_PENDING
    assert delivery.next_attempt_at == 130
    assert delivery.attempt_count == 1


@pytest.mark.asyncio
async def test_delivery_worker_skips_when_notion_not_configured(monkeypatch) -> None:
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", None)

    assert not await notion_delivery.deliver_one()


@pytest.mark.asyncio
async def test_delivery_worker_marks_final_failure(monkeypatch) -> None:
    delivery = SimpleNamespace(
        id=uuid4(),
        notion_payload={"parent": {}, "properties": {}},
        attempt_count=2,
        status=NotionDelivery.STATUS_PROCESSING,
        locked_until=1,
        notion_page_id=None,
        last_error=None,
    )
    db = MagicMock()
    db.get.return_value = delivery
    monkeypatch.setattr(notion_delivery, "SessionLocal", lambda: db)
    monkeypatch.setattr(notion_delivery, "_claim_delivery", lambda _: delivery)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "server-token")
    monkeypatch.setattr(notion_delivery.settings, "BARK_DEFAULT_DEVICE_KEY", None)
    from app.services import notion

    monkeypatch.setattr(
        notion,
        "NotionService",
        lambda _: SimpleNamespace(create_page_from_payload=AsyncMock(return_value=None)),
    )

    assert await notion_delivery.deliver_one()
    assert delivery.status == NotionDelivery.STATUS_FAILED
    assert delivery.attempt_count == 3


@pytest.mark.asyncio
async def test_delivery_does_not_overwrite_new_lease(monkeypatch):
    claimed = SimpleNamespace(id=uuid4(), notion_payload={}, locked_until=100)
    current = SimpleNamespace(status=NotionDelivery.STATUS_PROCESSING, locked_until=500)
    first, second = MagicMock(), MagicMock()
    second.get.return_value = current
    monkeypatch.setattr(notion_delivery, "SessionLocal", MagicMock(side_effect=[first, second]))
    monkeypatch.setattr(notion_delivery, "_claim_delivery", lambda _: claimed)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "unit")

    async def send(payload):
        first.close.assert_called_once()
        return "old-page"

    monkeypatch.setattr("app.services.notion.NotionService",
                        lambda _: SimpleNamespace(create_page_from_payload=send))
    assert await notion_delivery.deliver_one()
    second.get.assert_called_once_with(NotionDelivery, claimed.id, with_for_update=True)
    second.commit.assert_not_called()
    assert current.locked_until == 500


@pytest.mark.parametrize("field, value, detail", [
    ("时长", {"type": "text"}, "number"),
    ("记录时间", {"type": "date", "date": {}}, "date.start"),
    ("记录时间", {"type": "date", "date": {"start": "invalid"}}, "ISO 8601"),
    ("记录时间", {"type": "date", "date": {"start": "2024-01-01T12:00"}}, "带时区"),
    ("日期", {"type": "date"}, "date.start"),
    ("日期", {"type": "date", "date": {"start": "2023-02-29"}}, "YYYY-MM-DD"),
    ("月份", {"type": "title", "title": []}, "title 文本"),
    ("月份", {"type": "title", "title": [{"text": {"content": " "}}]}, "非空文本"),
    ("城市", {"type": "number"}, "rich_text 类型"),
    ("城市", {"type": "rich_text", "rich_text": {}}, "数组"),
    ("城市", {"type": "rich_text", "rich_text": [None]}, "无效文本"),
])
def test_exercise_rejects_malformed_properties(field, value, detail):
    with pytest.raises(MappingValidationError) as exc:
        parse_mapping("exercise_notion_v1", exercise_properties(**{field: value}))
    assert field in str(exc.value) and detail in str(exc.value)


@pytest.mark.parametrize("empty", [None, {"type": "rich_text", "rich_text": []}])
def test_optional_city_can_be_missing_or_empty(empty):
    properties = exercise_properties()
    if empty is None:
        del properties["城市"]
    else:
        properties["城市"] = empty
    assert parse_mapping("exercise_notion_v1", properties)["city"] is None


def test_unknown_mapping_configuration_is_rejected():
    with pytest.raises(ValueError, match="不支持的业务类型"):
        mapper_for_business_type("unknown")
    with pytest.raises(RuntimeError, match="不支持的 Notion 映射器"):
        parse_mapping("unknown", {})


def test_duplicate_event_returns_original_delivery_without_writes():
    event = NotionIngestEvent(id=uuid4(), business_type="exercise", mapping_display_name="运动")
    delivery = NotionDelivery(id=uuid4(), status=NotionDelivery.STATUS_SUCCEEDED)
    db = MagicMock()
    db.query.side_effect = [FakeQuery(event), FakeQuery(delivery)]
    result = notion_ingest.ingest_notion_page(
        notion_request(idempotency_key="repeat"), db=db, current_user=SimpleNamespace(id="user")
    )
    assert result.duplicate and result.event_id == event.id
    assert result.delivery_id == delivery.id and result.delivery_status == "succeeded"
    db.add.assert_not_called()
    db.commit.assert_not_called()


def test_first_request_with_idempotency_key_queues_only_once():
    db = FakeDB()
    result = notion_ingest.ingest_notion_page(
        notion_request(idempotency_key="first"), db=db, current_user=SimpleNamespace(id="user")
    )
    event, delivery = db.added
    assert db.committed and not result.duplicate
    assert event.idempotency_key == "first" and delivery.event_id == event.id
    assert "idempotency_key" not in delivery.notion_payload


def test_projection_commit_failure_rolls_back_whole_transaction():
    mapping = SimpleNamespace(mapper_key="exercise_notion_v1", business_type="exercise", display_name="运动")
    db = FakeDB(mapping=mapping, sport_type_mapping=SimpleNamespace(name="跑步"))
    db.commit = MagicMock(side_effect=RuntimeError("commit failed"))
    db.rollback = MagicMock()
    with pytest.raises(RuntimeError, match="commit failed"):
        notion_ingest.ingest_notion_page(notion_request(), db=db, current_user=SimpleNamespace(id="user"))
    assert len(db.added) == 3
    db.rollback.assert_called_once_with()
    assert not db.committed


async def test_empty_queue_releases_session_without_writes(monkeypatch):
    db = MagicMock()
    query = db.query.return_value.filter.return_value.order_by.return_value
    query.with_for_update.return_value.first.return_value = None
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "unit")
    monkeypatch.setattr(notion_delivery, "SessionLocal", lambda: db)
    assert not await notion_delivery.deliver_one()
    query.with_for_update.assert_called_once_with(skip_locked=True)
    db.commit.assert_not_called()
    db.close.assert_called_once_with()


async def test_worker_exception_records_type_and_alerts_after_commit(monkeypatch):
    job = NotionDelivery(id=uuid4(), notion_payload={}, attempt_count=2,
                         status=NotionDelivery.STATUS_PROCESSING, locked_until=20)
    first, second = MagicMock(), MagicMock()
    second.get.return_value = job
    monkeypatch.setattr(notion_delivery, "SessionLocal", MagicMock(side_effect=[first, second]))
    monkeypatch.setattr(notion_delivery, "_claim_delivery", lambda _: job)
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", "unit")
    monkeypatch.setattr(notion_delivery.settings, "BARK_DEFAULT_DEVICE_KEY", "test")
    send = AsyncMock(side_effect=TimeoutError("private-payload"))
    monkeypatch.setattr("app.services.notion.NotionService",
                        lambda _: SimpleNamespace(create_page_from_payload=send))

    async def notify(**kwargs):
        second.commit.assert_called_once_with()
        second.close.assert_called_once_with()
        assert str(job.id) in kwargs["content"] and "private-payload" not in str(kwargs)

    alert = AsyncMock(side_effect=notify)
    monkeypatch.setattr("app.services.bark.BarkService.send_notification", alert)
    assert await notion_delivery.deliver_one()
    assert (job.status, job.last_error, job.attempt_count) == ("failed", "TimeoutError", 3)
    assert job.locked_until is None
    alert.assert_awaited_once()


async def test_worker_drains_queue_before_sleeping(monkeypatch):
    deliver = AsyncMock(side_effect=[True, False])
    sleep = AsyncMock(side_effect=asyncio.CancelledError())
    monkeypatch.setattr(notion_delivery, "deliver_one", deliver)
    monkeypatch.setattr(notion_delivery.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await notion_delivery.run_worker()
    assert deliver.await_count == 2
    sleep.assert_awaited_once_with(notion_delivery.settings.NOTION_DELIVERY_POLL_INTERVAL_SECONDS)


def test_worker_entrypoint_polls_without_credentials(monkeypatch):
    monkeypatch.setattr(notion_delivery.settings, "NOTION_TOKEN", None)
    sleep = AsyncMock(side_effect=asyncio.CancelledError())
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        runpy.run_path("app/workers/notion_delivery.py", run_name="__main__")
    sleep.assert_awaited_once_with(notion_delivery.settings.NOTION_DELIVERY_POLL_INTERVAL_SECONDS)


def test_delivery_due_time_matches_worker_clock(monkeypatch):
    from app.models import notion_ingest as models

    # 固定时钟，验证新任务与 worker 使用相同的 Unix 秒数。
    monkeypatch.setattr(time, "time", lambda: 1_700_000_000.99)
    assert models._now_timestamp() == notion_delivery._now() == 1_700_000_000
