"""集中注册当前业务模型，供启动检查和迁移比对共用。"""

from app.models.notion_ingest import (
    NotionDatabaseMapping,
    NotionDelivery,
    NotionIngestEvent,
    NotionSelectOptionMapping,
    SportRecord,
)
from app.models.rest_record import RestRecord
from app.models.user import User

__all__ = [
    "NotionDatabaseMapping",
    "NotionDelivery",
    "NotionIngestEvent",
    "NotionSelectOptionMapping",
    "RestRecord",
    "SportRecord",
    "User",
]
