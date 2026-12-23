"""持久化 Notion 投递队列的独立 worker。"""

import asyncio
import logging
import time

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.notion_ingest import NotionDelivery

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def _now() -> int:
    return int(time.time())


def _claim_delivery(db: Session) -> NotionDelivery | None:
    now = _now()
    delivery = (
        db.query(NotionDelivery)
        .filter(
            or_(
                and_(
                    NotionDelivery.status == NotionDelivery.STATUS_PENDING,
                    NotionDelivery.next_attempt_at <= now,
                ),
                and_(
                    NotionDelivery.status == NotionDelivery.STATUS_PROCESSING,
                    NotionDelivery.locked_until < now,
                ),
            )
        )
        .order_by(NotionDelivery.next_attempt_at.asc())
        .with_for_update(skip_locked=True)
        .first()
    )
    if delivery is None:
        return None
    delivery.status = NotionDelivery.STATUS_PROCESSING
    delivery.locked_until = now + settings.NOTION_DELIVERY_LEASE_SECONDS
    # 在提交前固定租约和载荷，避免 ORM 过期后重新读取其他消费者的租约。
    db.flush()
    db.expunge(delivery)
    db.commit()
    return delivery


async def deliver_one() -> bool:
    """投递一项任务；返回是否实际领取了任务。"""
    if not settings.NOTION_TOKEN:
        return False

    db = SessionLocal()
    try:
        delivery = _claim_delivery(db)
        if delivery is None:
            return False
    finally:
        db.close()

    from app.services.bark import BarkService
    from app.services.notion import NotionService

    error_text = "Notion 未返回页面 ID"
    try:
        page_id = await NotionService(settings.NOTION_TOKEN).create_page_from_payload(
            delivery.notion_payload
        )
    except Exception as error:
        page_id = None
        error_text = type(error).__name__

    # 外部请求期间不占用数据库连接。重获行锁后只回写仍属于本次领取的任务。
    db = SessionLocal()
    try:
        current = db.get(NotionDelivery, delivery.id, with_for_update=True)
        if (current is None or current.status != NotionDelivery.STATUS_PROCESSING
                or current.locked_until != delivery.locked_until):
            logger.warning("租约已变更，请核对外部投递：delivery_id=%s", delivery.id)
            return True
        current.attempt_count += 1
        current.locked_until = None
        current.last_error = None if page_id else error_text
        failed = not page_id and current.attempt_count >= MAX_ATTEMPTS
        if page_id:
            current.status = NotionDelivery.STATUS_SUCCEEDED
            current.notion_page_id = page_id
        elif failed:
            current.status = NotionDelivery.STATUS_FAILED
        else:
            current.status = NotionDelivery.STATUS_PENDING
            current.next_attempt_at = _now() + settings.NOTION_DELIVERY_RETRY_DELAY_SECONDS
        db.commit()
    finally:
        db.close()

    if failed:
        logger.error("Notion 投递最终失败：delivery_id=%s", delivery.id)
        if settings.BARK_DEFAULT_DEVICE_KEY:
            await BarkService(
                base_url=settings.BARK_BASE_URL,
                default_device_key=settings.BARK_DEFAULT_DEVICE_KEY,
            ).send_notification(
                title="Notion 同步失败",
                content=f"投递任务 {delivery.id} 尝试 {MAX_ATTEMPTS} 次后失败",
                group="notion_deliveries",
            )
    return True


async def run_worker() -> None:
    """持续消费队列；没有任务时按配置间隔轮询。"""
    while True:
        claimed = await deliver_one()
        if not claimed:
            await asyncio.sleep(settings.NOTION_DELIVERY_POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    asyncio.run(run_worker())
