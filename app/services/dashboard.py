"""睡眠与运动看板共用的北京时间范围。"""
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import HTTPException

from app.services.rest_sessions import CN_TIMEZONE

HEATMAP_HISTORY_YEARS = 3


def date_range(
    scope: Literal["month", "year", "all"], period: str | None
) -> tuple[date | None, date | None, str | None]:
    today = datetime.now(tz=CN_TIMEZONE).date()
    try:
        if scope == "month":
            selected = datetime.strptime(period or today.strftime("%Y-%m"), "%Y-%m").date()
            start = selected.replace(day=1)
            next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            return start, next_month - timedelta(days=1), start.strftime("%Y-%m")
        if scope == "year":
            selected_year = int(period or today.year)
            if selected_year < 1970 or selected_year > 2100:
                raise ValueError
            return date(selected_year, 1, 1), date(selected_year, 12, 31), str(selected_year)
    except (TypeError, ValueError) as error:
        expected = "YYYY-MM" if scope == "month" else "YYYY"
        raise HTTPException(status_code=422, detail=f"period 必须使用 {expected} 格式") from error
    return None, None, None


def recent_history_start(today: date) -> date:
    """返回滚动“最近三年”热力图的起始日，兼容闰日。"""
    try:
        return today.replace(year=today.year - HEATMAP_HISTORY_YEARS)
    except ValueError:
        return today.replace(year=today.year - HEATMAP_HISTORY_YEARS, day=28)
