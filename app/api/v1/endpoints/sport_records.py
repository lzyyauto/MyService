"""运动看板查询接口。"""

import math
from collections import defaultdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.session import get_db
from app.models.notion_ingest import SportRecord
from app.models.user import User
from app.schemas.dashboard import SportDashboardResponse
from app.services.dashboard import CN_TIMEZONE, date_range, recent_history_start


router = APIRouter()

TWO_MINUTE_MARKER_DURATION = 2.0
THIRTY_MINUTE_MARKER_DURATION = 30.0


def is_sport_marker(record: SportRecord) -> bool:
    """判断“其他 2 分钟”的红色个人标记，保留既有接口字段语义。"""
    return record.sport_type == "其他" and math.isclose(
        float(record.duration), TWO_MINUTE_MARKER_DURATION, rel_tol=0, abs_tol=0.001
    )


def is_thirty_minute_marker(record: SportRecord) -> bool:
    """判断“其他 30 分钟”的独立特殊标记。"""
    return record.sport_type == "其他" and math.isclose(
        float(record.duration), THIRTY_MINUTE_MARKER_DURATION, rel_tol=0, abs_tol=0.001
    )


@router.get(
    "/",
    response_model=SportDashboardResponse,
    summary="查询运动记录看板",
)
def get_sport_dashboard(
    scope: Literal["month", "year", "all"] = Query("month"),
    period: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SportDashboardResponse:
    start, end, normalized_period = date_range(scope, period)
    filters = [SportRecord.user_id == current_user.id]
    if start and end:
        filters.append(SportRecord.occurred_on.between(start, end))
    # 统计和分页在同一查询快照中完成，逐批读取，不加载历史附加文本。
    records = (
        db.query(SportRecord.id, SportRecord.sport_type, SportRecord.duration,
                 SportRecord.occurred_on, SportRecord.occurred_at, SportRecord.city)
        .filter(*filters)
        .order_by(SportRecord.occurred_on.desc(), SportRecord.occurred_at.desc(), SportRecord.id.desc())
        .yield_per(512)
    )
    heatmap_start = recent_history_start(datetime.now(tz=CN_TIMEZONE).date()) if scope == "all" else None
    offset = (page - 1) * page_size
    page_records = []
    total = 0
    total_duration = 0.0
    daily = defaultdict(
        lambda: {"duration": 0.0, "count": 0, "markers": 0, "thirty_minute_markers": 0}
    )
    types = defaultdict(lambda: {"duration": 0.0, "count": 0})
    marker_count = 0
    thirty_minute_marker_count = 0
    for record in records:
        if offset <= total < offset + page_size:
            page_records.append(record)
        total += 1
        total_duration += float(record.duration)
        marker = is_sport_marker(record)
        thirty_minute_marker = is_thirty_minute_marker(record)
        marker_count += int(marker)
        thirty_minute_marker_count += int(thirty_minute_marker)
        daily[record.occurred_on]["duration"] += float(record.duration)
        daily[record.occurred_on]["count"] += 1
        daily[record.occurred_on]["markers"] += int(marker)
        daily[record.occurred_on]["thirty_minute_markers"] += int(thirty_minute_marker)
        types[record.sport_type]["duration"] += float(record.duration)
        types[record.sport_type]["count"] += 1

    response = {
        "scope": scope,
        "period": normalized_period,
        "summary": {
            "total_records": total,
            "total_duration_minutes": round(total_duration, 2),
            "average_duration_minutes": round(total_duration / total, 2) if total else None,
            "active_days": len(daily),
            "marker_count": marker_count,
            "thirty_minute_marker_count": thirty_minute_marker_count,
            "by_type": [
                {
                    "sport_type": sport_type,
                    "count": values["count"],
                    "total_duration_minutes": round(values["duration"], 2),
                }
                for sport_type, values in sorted(
                    types.items(), key=lambda item: item[1]["duration"], reverse=True
                )
            ],
        },
        "heatmap": [
            {
                "date": day,
                "total_duration_minutes": round(values["duration"], 2),
                "record_count": values["count"],
                "marker_count": values["markers"],
                "thirty_minute_marker_count": values["thirty_minute_markers"],
            }
            for day, values in sorted(daily.items())
            if heatmap_start is None or day >= heatmap_start
        ],
        "records": [
            {
                "id": record.id,
                "sport_type": record.sport_type,
                "duration_minutes": round(float(record.duration), 2),
                "occurred_at": record.occurred_at,
                "occurred_on": record.occurred_on,
                "city": record.city,
                "is_marker": is_sport_marker(record),
                "is_thirty_minute_marker": is_thirty_minute_marker(record),
            }
            for record in page_records
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": math.ceil(total / page_size) if total else 0,
        },
    }
    return SportDashboardResponse.model_validate(response)
