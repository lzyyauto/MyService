"""睡眠看板统计、并列亮点与分页。"""
import math
from collections import Counter, defaultdict
from datetime import datetime

from app.schemas.dashboard import SleepDashboardResponse
from app.services.dashboard import recent_history_start
from app.services.rest_sessions import CN_TIMEZONE, SleepSession, local_datetime, session_payload


def _clock_seconds(timestamp: int, *, sleep_time: bool = False) -> int:
    """将睡前凌晨时刻置于当晚 24:00 之后，便于比较作息时间。"""
    local = local_datetime(timestamp)
    value = local.hour * 3600 + local.minute * 60 + local.second
    return value + 24 * 3600 if sleep_time and local.hour < 12 else value


def _format_clock_time(seconds: int) -> str:
    seconds %= 24 * 3600
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}"


def _average_clock_time(timestamps: list[int], *, sleep_time: bool = False) -> str | None:
    if not timestamps:
        return None
    average = int(sum(_clock_seconds(timestamp, sleep_time=sleep_time) for timestamp in timestamps) / len(timestamps))
    return _format_clock_time(average)


def sleep_dashboard(sessions: list[SleepSession], scope: str, normalized_period: str | None,
                    page: int, page_size: int) -> SleepDashboardResponse:
    sessions.sort(
        key=lambda item: (item.sleep_date, (item.sleep or item.wake).rest_time),
        reverse=True,
    )

    # 原始缺端事件会保留在 records 中供用户修正或删除，但不能污染任何时长、
    # 作息时间和热力统计。pagination 仍按全部会话计算，以便错误记录可被找到。
    complete = [item for item in sessions if item.is_complete]
    incomplete = [item for item in sessions if not item.is_complete]
    durations = [item.duration_hours for item in complete if item.duration_hours is not None]
    # “近三年”入口的统计和分页仍覆盖全部历史；只对热力图裁剪日期，
    # 防止一次响应和浏览器 DOM 随多年数据无限增长。
    heatmap_sessions = sessions
    if scope == "all":
        heatmap_start = recent_history_start(datetime.now(tz=CN_TIMEZONE).date())
        heatmap_sessions = [
            item for item in sessions if item.sleep_date >= heatmap_start
        ]

    daily = defaultdict(
        lambda: {"duration": 0.0, "sessions": 0, "complete": 0, "errors": 0}
    )
    for item in heatmap_sessions:
        bucket = daily[item.sleep_date]
        if item.is_complete and item.duration_hours is not None:
            bucket["sessions"] += 1
            bucket["duration"] += item.duration_hours
            bucket["complete"] += 1
        else:
            bucket["errors"] += 1

    total = len(complete)
    longest_duration = max(durations) if durations else None
    earliest_sleep_value = min(
        (_clock_seconds(item.sleep.rest_time, sleep_time=True) for item in complete if item.sleep),
        default=None,
    )
    earliest_wake_value = min(
        (_clock_seconds(item.wake.rest_time) for item in complete if item.wake),
        default=None,
    )
    # 只构建一次并列亮点日，避免每一个日历格重新遍历全部历史。
    longest = [s for s in complete if s.duration_hours == longest_duration]
    early_sleep = [s for s in complete
                   if _clock_seconds(s.sleep.rest_time, sleep_time=True) == earliest_sleep_value]
    early_wake = [s for s in complete if _clock_seconds(s.wake.rest_time) == earliest_wake_value]
    longest_session = longest[0] if longest else None
    earliest_sleep = early_sleep[0] if early_sleep else None
    earliest_wake = early_wake[0] if early_wake else None
    longest_days = {s.sleep_date for s in longest}
    early_sleep_days = {s.sleep_date for s in early_sleep}
    early_wake_days = {s.sleep_date for s in early_wake}
    wake_city_ranking = Counter(
        item.wake.city for item in complete if item.wake and item.wake.city
    ).most_common(3)
    offset = (page - 1) * page_size
    page_sessions = sessions[offset:offset + page_size]
    response = {
        "scope": scope,
        "period": normalized_period,
        "summary": {
            "total_sessions": total,
            "complete_sessions": len(complete),
            "incomplete_sessions": len(incomplete),
            "average_duration_hours": round(sum(durations) / len(durations), 2) if durations else None,
            "longest_duration_hours": round(longest_duration, 2) if longest_duration is not None else None,
            "shortest_duration_hours": round(min(durations), 2) if durations else None,
            "average_sleep_time": _average_clock_time(
                [item.sleep.rest_time for item in complete if item.sleep], sleep_time=True
            ),
            "average_wake_time": _average_clock_time(
                [item.wake.rest_time for item in complete if item.wake]
            ),
            "longest_session": (
                {
                    "date": longest_session.sleep_date,
                    "duration_hours": round(longest_session.duration_hours, 2),
                }
                if longest_session and longest_session.duration_hours is not None
                else None
            ),
            "earliest_sleep": (
                {
                    "date": earliest_sleep.sleep_date,
                    "time": _format_clock_time(_clock_seconds(earliest_sleep.sleep.rest_time, sleep_time=True)),
                }
                if earliest_sleep and earliest_sleep.sleep is not None
                else None
            ),
            "earliest_wake": (
                {
                    "date": earliest_wake.sleep_date,
                    "time": _format_clock_time(_clock_seconds(earliest_wake.wake.rest_time)),
                }
                if earliest_wake and earliest_wake.wake is not None
                else None
            ),
            "wake_city_ranking": [
                {"city": city, "count": count} for city, count in wake_city_ranking
            ],
        },
        "heatmap": [
            {
                "date": day,
                "duration_hours": round(values["duration"], 2) if values["complete"] else None,
                "session_count": values["sessions"],
                "complete_count": values["complete"],
                "error_count": values["errors"],
                "is_longest_session": day in longest_days,
                "is_earliest_sleep": day in early_sleep_days,
                "is_earliest_wake": day in early_wake_days,
            }
            for day, values in sorted(daily.items())
        ],
        "records": [session_payload(item) for item in page_sessions],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": len(sessions),
            "total_pages": math.ceil(len(sessions) / page_size) if sessions else 0,
        },
    }
    return SleepDashboardResponse.model_validate(response)
