import asyncio
import logging
from datetime import date, datetime
from typing import List, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.rest_record import RestRecord as RestRecordModel
from app.models.user import User
from app.schemas.dashboard import (
    DeleteSleepSessionResponse,
    SleepDashboardResponse,
)
from app.schemas.rest_record import (AnnualSummaryResponse,
                                     AnnualSummaryTableResponse, RestRecord,
                                     RestRecordCreate)
from app.services.annual_summary import annual_summary
from app.services.dashboard import date_range
from app.services.sleep_dashboard import sleep_dashboard
from app.services.rest_sessions import (
    CN_TIMEZONE,
    MAX_SESSION_SECONDS,
    local_datetime,
    pair_ordered_events,
    query_sessions,
)

router = APIRouter()
logger = logging.getLogger(__name__)


AUTO_REANCHOR_SECONDS = 12 * 60 * 60
AUTO_DUPLICATE_GUARD_SECONDS = 2 * 60
SLEEP_WINDOW_START_HOUR = 21
SLEEP_WINDOW_END_HOUR = 5


def _current_cn_time() -> datetime:
    """返回用于休息事件判定和落库的当前北京时间。"""
    return datetime.now(tz=CN_TIMEZONE)


def _is_sleep_window(current_time: datetime) -> bool:
    """21:00（含）至次日 05:00（不含）属于用户确认的入睡窗口。"""
    return (
        current_time.hour >= SLEEP_WINDOW_START_HOUR
        or current_time.hour < SLEEP_WINDOW_END_HOUR
    )


def _infer_rest_type(
    requested_type: int | None,
    last_record: RestRecordModel | None,
    current_time: datetime,
    current_timestamp: int,
) -> int:
    """在快捷指令未提交类型时，按短间隔切换和长间隔作息窗口判定类型。"""
    if requested_type is not None:
        return requested_type

    if last_record is None:
        return (
            RestRecordModel.REST_TYPE_SLEEP
            if _is_sleep_window(current_time)
            else RestRecordModel.REST_TYPE_WAKE_UP
        )

    elapsed_seconds = current_timestamp - last_record.rest_time
    if elapsed_seconds < AUTO_DUPLICATE_GUARD_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="疑似重复打卡：未指定类型的提交距上一条记录不足 2 分钟",
        )

    if elapsed_seconds > AUTO_REANCHOR_SECONDS:
        return (
            RestRecordModel.REST_TYPE_SLEEP
            if _is_sleep_window(current_time)
            else RestRecordModel.REST_TYPE_WAKE_UP
        )

    return 1 - last_record.rest_type


async def sync_rest_record_to_notion(
    rest_record: RestRecordModel,
    rest_type: int,
) -> None:
    """同步已落库记录；外部服务失败不得影响主事务。"""
    from app.core.config import settings
    from app.services.bark import BarkService
    from app.services.notion import NotionService

    database_id = (
        settings.NOTION_WAKE_DATABASE_ID
        if rest_type == RestRecordModel.REST_TYPE_WAKE_UP
        else settings.NOTION_SLEEP_DATABASE_ID
    )
    if not settings.NOTION_TOKEN or not database_id:
        logger.debug("未配置完整 Notion 凭证，跳过休息记录同步")
        return

    notion_service = NotionService(token=settings.NOTION_TOKEN)
    for retry_count in range(1, 4):
        try:
            page_id = await notion_service.add_rest_record(
                database_id=database_id,
                record=rest_record,
            )
            if not page_id:
                raise RuntimeError("Notion 提交失败")
            return
        except Exception as error:
            if retry_count < 3:
                await asyncio.sleep(1)
                continue

            logger.error("休息记录同步 Notion 失败：%s", type(error).__name__)
            if settings.BARK_DEFAULT_DEVICE_KEY:
                bark_service = BarkService(
                    base_url=settings.BARK_BASE_URL,
                    default_device_key=settings.BARK_DEFAULT_DEVICE_KEY,
                )
                await bark_service.send_notification(
                    title="Notion同步失败",
                    content="休息记录同步失败（已尝试 3 次）",
                )


def schedule_rest_record_sync(
    rest_record: RestRecordModel,
    rest_type: int,
) -> None:
    """仅在配置完整时创建后台同步任务。"""
    from app.core.config import settings

    database_id = (
        settings.NOTION_WAKE_DATABASE_ID
        if rest_type == RestRecordModel.REST_TYPE_WAKE_UP
        else settings.NOTION_SLEEP_DATABASE_ID
    )
    if settings.NOTION_TOKEN and database_id:
        asyncio.create_task(sync_rest_record_to_notion(rest_record, rest_type))


@router.post("/",
             response_model=RestRecord,
             status_code=status.HTTP_201_CREATED,
             summary="创建休息记录",
             description="""
    创建一条新的休息记录，记录用户的睡眠或起床时间。
    
    - **休息类型**:
        - 0: 睡眠
        - 1: 起床
        - 未提交时：距上一条记录超过 12 小时则按北京时间 21:00–05:00 重新判定，
          其余情况按上一条类型切换
    - **位置信息**:
        - 可选填写 WiFi 名称、经纬度和城市信息
    """,
             responses={
                 201: {
                     "description": "创建成功"
                 },
                 401: {
                     "description": "未授权"
                 },
                 409: {
                     "description": "疑似重复的自动打卡"
                 },
                 422: {
                     "description": "请求参数验证失败"
                 },
             })
async def create_rest_record(
    *,
    db: Session = Depends(get_db),
    rest_record_in: RestRecordCreate,
    current_user: User = Depends(get_current_user)
) -> RestRecord:
    """
    创建新的休息记录
    
    休息类型说明：
    - 0: 睡眠
    - 1: 起床
    """
    # 1. 生成本次业务时间；自动判定必须使用 rest_time 而非数据库写入时间。
    cn_now = _current_cn_time()
    rest_time_ts = int(cn_now.timestamp())

    # 2. 确定休息类型。显式类型优先；快捷指令省略类型时按个人作息自动纠偏。
    last_record = None
    if rest_record_in.rest_type is None:
        last_record = db.query(RestRecordModel).filter(
            RestRecordModel.user_id == current_user.id
        ).order_by(RestRecordModel.rest_time.desc()).first()
    rest_type = _infer_rest_type(
        rest_record_in.rest_type,
        last_record,
        cn_now,
        rest_time_ts,
    )

    # 3. month_str 与 rest_time 统一基于北京时间。
    month_str = cn_now.strftime('%m月')

    rest_record = RestRecordModel(user_id=current_user.id,
                                  rest_type=rest_type,
                                  wifi_name=rest_record_in.wifi_name,
                                  latitude=rest_record_in.latitude,
                                  longitude=rest_record_in.longitude,
                                  city=rest_record_in.city,
                                  rest_time=rest_time_ts,
                                  month_str=month_str)
    db.add(rest_record)
    db.commit()
    db.refresh(rest_record)

    schedule_rest_record_sync(rest_record, rest_type)

    return rest_record


@router.get("/",
            response_model=List[RestRecord],
            summary="获取休息记录列表",
            description="""
    获取当前用户的休息记录列表。
    
    - **分页参数**:
        - skip: 跳过记录数
        - limit: 返回记录数限制
    """,
            responses={
                200: {
                    "description": "获取成功"
                },
                401: {
                    "description": "未授权"
                },
            })
def get_rest_records(*,
                           db: Session = Depends(get_db),
                           current_user: User = Depends(get_current_user),
                           skip: int = Query(0, ge=0),
                           limit: int = Query(100, ge=1, le=500)) -> List[RestRecord]:
    """
    获取当前用户的休息记录列表
    """
    return (
        db.query(RestRecordModel)
        .filter(RestRecordModel.user_id == current_user.id)
        .order_by(RestRecordModel.rest_time.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


@router.get(
    "/sessions",
    response_model=SleepDashboardResponse,
    summary="查询睡眠会话看板",
)
def get_sleep_sessions(
    scope: Literal["month", "year", "all"] = Query("month"),
    period: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepDashboardResponse:
    start, end, normalized_period = date_range(scope, period)
    sessions = query_sessions(db, current_user.id, start, end)
    return sleep_dashboard(sessions, scope, normalized_period, page, page_size)


@router.delete(
    "/sessions/{anchor_record_id}",
    response_model=DeleteSleepSessionResponse,
    summary="删除本地睡眠会话",
)
def delete_sleep_session(
    anchor_record_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DeleteSleepSessionResponse:
    # 锁定同一用户锚点周围的候选行，按与看板一致的顺序重建配对。
    anchor_time = db.query(RestRecordModel.rest_time).filter(
        RestRecordModel.user_id == current_user.id, RestRecordModel.id == anchor_record_id
    ).scalar()
    if anchor_time is None:
        raise HTTPException(status_code=404, detail="未找到该睡眠会话")
    records = (
        db.query(RestRecordModel)
        .filter(RestRecordModel.user_id == current_user.id,
                RestRecordModel.rest_time.between(anchor_time - MAX_SESSION_SECONDS,
                                                   anchor_time + MAX_SESSION_SECONDS))
        .order_by(RestRecordModel.rest_time, RestRecordModel.id)
        .with_for_update().all()
    )
    target = next(
        (
            item
            for item in pair_ordered_events(records)
            if anchor_record_id in {
                getattr(item.sleep, "id", None),
                getattr(item.wake, "id", None),
            }
        ),
        None,
    )
    if target is None:
        raise HTTPException(status_code=404, detail="未找到该睡眠会话")

    deleted = [record for record in (target.sleep, target.wake) if record is not None]
    for record in deleted:
        db.delete(record)
    db.commit()
    return DeleteSleepSessionResponse(
        deleted_record_ids=[record.id for record in deleted],
        deleted_count=len(deleted),
    )


@router.get("/annual-summary/{year}/table",
            response_model=AnnualSummaryTableResponse,
            summary="获取年度睡眠总结明细表",
            description="返回一整年每一天的睡眠会话明细，包括入睡/起床时间、时长及位置，用于查漏补缺。")
def get_annual_summary_table(
    year: int = Path(..., ge=1970, le=2100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
) -> AnnualSummaryTableResponse:
    sessions = []
    for item in query_sessions(db, current_user.id, date(year, 1, 1), date(year, 12, 31)):
        sleep_at = local_datetime(item.sleep.rest_time) if item.sleep else None
        wake_at = local_datetime(item.wake.rest_time) if item.wake else None
        sessions.append({
            "date": item.sleep_date.isoformat(),
            "sleep_time": sleep_at.strftime("%H:%M") if sleep_at else None,
            "wake_time": wake_at.strftime("%H:%M") if wake_at else None,
            "duration": round(item.duration_hours, 2) if item.duration_hours is not None else None,
            "city": getattr(item.wake, "city", None) or getattr(item.sleep, "city", None),
            "wifi": getattr(item.wake, "wifi_name", None) or getattr(item.sleep, "wifi_name", None),
            "error_code": item.error_code,
        })

    return {
        "year": str(year),
        "count": len(sessions),
        "records": sorted(sessions, key=lambda x: x['date'], reverse=True)
    }


@router.get("/annual-summary/{year}",
            response_model=AnnualSummaryResponse,
            summary="获取年度睡眠总结",
            description="从多个维度统计用户一整年的入睡和起床数据，生成年度报告。")
def get_annual_summary(
    year: int = Path(..., ge=1970, le=2100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
) -> AnnualSummaryResponse:
    return annual_summary(year, query_sessions(db, current_user.id, date(year, 1, 1), date(year, 12, 31)))
