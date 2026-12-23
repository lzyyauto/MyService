"""年度指标仅依赖投影后的会话，不自行访问数据库。"""
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from app.services.rest_sessions import CN_TIMEZONE, SleepSession, local_datetime


def annual_summary(year: int, projected: list[SleepSession]) -> dict:
    import statistics
    from collections import Counter

    sessions = [
        {
            "sleep": item.sleep,
            "wake": item.wake,
            "dur": item.duration_hours,
            "sleep_date": item.sleep_date,
        }
        for item in projected
    ]
    if not sessions:
        raise HTTPException(status_code=404, detail=f"未找到 {year} 年的休息记录")

    # 缺少入睡或起床端点的事件只属于数据质量问题，不能进入年度指标、连续天数或位置统计。
    valid_sessions = [
        session for session in sessions
        if session["sleep"] is not None
        and session["wake"] is not None
        and session["dur"] is not None
    ]

    # 建立日期索引（以睡眠日，即起床当天为准）
    daily_sessions = {} # {date_str: session}
    for s in valid_sessions:
        d_str = s['sleep_date'].isoformat()
        daily_sessions[d_str] = s

    # --- 数据质量分析 ---
    start_date = date(int(year), 1, 1)
    end_date = min(date(int(year), 12, 31), datetime.now(CN_TIMEZONE).date())
    missing_sleep = []
    missing_wake = []

    curr = start_date
    while curr <= end_date:
        d_str = curr.strftime('%Y-%m-%d')
        s = daily_sessions.get(d_str)
        if not s or not s['sleep']: missing_sleep.append(d_str)
        if not s or not s['wake']: missing_wake.append(d_str)
        curr += timedelta(days=1)

    # --- 核心指标计算 ---
    sleep_times = [] # 秒
    wake_times = []  # 秒
    durations = []   # 小时
    monthly = {}     # {month_str: {"total_dur": 0, "dur_count": 0, "record_count": 0}}

    latest_sleep = {"time": 0, "date": "", "val": ""}
    earliest_wake = {"time": 86400, "date": "", "val": ""}
    longest_sleep = {"dur": 0, "date": "", "val": ""}
    shortest_sleep = {"dur": 100, "date": "", "val": ""}

    for s in valid_sessions:
        m_str = s['sleep_date'].strftime('%m月')
        if m_str not in monthly: monthly[m_str] = {"total_dur": 0, "dur_count": 0, "record_count": 0}

        dt_s = local_datetime(s['sleep'].rest_time)
        s_hour = dt_s.hour
        s_tod = s_hour * 3600 + dt_s.minute * 60 + dt_s.second
        if s_hour < 12: s_tod += 86400 # 跨天处理
        sleep_times.append(s_tod)
        if s_tod > latest_sleep["time"]:
            latest_sleep = {"time": s_tod, "date": dt_s.strftime('%m-%d'), "val": dt_s.strftime('%H:%M')}
        monthly[m_str]["record_count"] += 1

        dt_w = local_datetime(s['wake'].rest_time)
        w_tod = dt_w.hour * 3600 + dt_w.minute * 60 + dt_w.second
        wake_times.append(w_tod)
        if w_tod < earliest_wake["time"]:
            earliest_wake = {"time": w_tod, "date": dt_w.strftime('%m-%d'), "val": dt_w.strftime('%H:%M')}

        if s['dur'] and 1 < s['dur'] < 24:
            durations.append(s['dur'])
            monthly[m_str]["total_dur"] += s['dur']
            monthly[m_str]["dur_count"] += 1
            if s['dur'] > longest_sleep["dur"]:
                longest_sleep = {"dur": s['dur'], "date": s['sleep_date'].strftime('%m-%d'), "val": f"{s['dur']:.1f}h"}
            if s['dur'] < shortest_sleep["dur"]:
                shortest_sleep = {"dur": s['dur'], "date": s['sleep_date'].strftime('%m-%d'), "val": f"{s['dur']:.1f}h"}

    avg_s = sum(sleep_times)/len(sleep_times) if sleep_times else 0
    avg_w = sum(wake_times)/len(wake_times) if wake_times else 0
    avg_d = sum(durations)/len(durations) if durations else 0

    def format_tod(seconds):
        seconds = seconds % 86400
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        return f"{h:02d}:{m:02d}"

    # --- 连续天数 ---
    max_streak = 0
    current_streak = 0
    all_active_days = sorted(daily_sessions.keys())
    if all_active_days:
        prev_d = datetime.strptime(all_active_days[0], '%Y-%m-%d').date()
        current_streak = 1
        max_streak = 1
        for i in range(1, len(all_active_days)):
            curr_d = datetime.strptime(all_active_days[i], '%Y-%m-%d').date()
            if (curr_d - prev_d).days == 1:
                current_streak += 1
            else:
                current_streak = 1
            max_streak = max(max_streak, current_streak)
            prev_d = curr_d

    stdev_s = statistics.stdev(sleep_times) if len(sleep_times) > 1 else 3600
    consistency_score = max(0, min(100, int(100 - (stdev_s / 3600) * 10)))

    # --- 空间统计 ---
    relevant_records = [
        record
        for session in valid_sessions
        for record in (session["sleep"], session["wake"])
        if record is not None
    ]
    all_cities = [r.city for r in relevant_records if r.city]
    distinct_cities_count = len(set(all_cities))
    wake_cities = [r.city for r in relevant_records if r.city and r.rest_type == 1]
    distinct_wake_cities_count = len(set(wake_cities))

    return {
        "overview": {
            "year": str(year),
            "total_days_logged": len(daily_sessions),
            "distinct_cities_count": distinct_cities_count,
            "distinct_wake_cities_count": distinct_wake_cities_count,
            "avg_sleep_time": format_tod(avg_s),
            "avg_wake_time": format_tod(avg_w),
            "avg_duration_hrs": round(avg_d, 1)
        },
        "extremes": {
            "latest_sleep": {"date": latest_sleep["date"], "value": latest_sleep["val"], "description": "全年最晚入睡"},
            "earliest_wake": {"date": earliest_wake["date"], "value": earliest_wake["val"], "description": "全年最早起床"},
            "longest_sleep": {"date": longest_sleep["date"], "value": longest_sleep["val"], "description": "全年最长睡眠"},
            "shortest_sleep": {"date": shortest_sleep["date"], "value": shortest_sleep["val"], "description": "全年最短睡眠"}
        },
        "consistency": {
            "max_streak": max_streak,
            "consistency_score": consistency_score,
            "remark": "作息稳如泰山" if consistency_score > 85 else "作息略显随性"
        },
        "spatial": [{"name": n, "count": c, "type": "city"} for n, c in Counter(all_cities).most_common(2)],
        "monthly_trends": [
            {
                "month": m,
                "avg_duration": round(float(v["total_dur"] / v["dur_count"]), 1) if v["dur_count"] > 0 else 0.0,
                "record_count": v["record_count"]
            } for m, v in sorted(monthly.items())
        ],
        "data_integrity": {
            "missing_sleep_dates": missing_sleep,
            "missing_wake_dates": missing_wake,
            "total_missing_count": len(missing_sleep) + len(missing_wake)
        },
        "persona_tags": ["规律生活家" if consistency_score > 90 else "自由灵魂"],
        "summary_text": f"这一年，你像候鸟一样在 {distinct_cities_count} 个城市间穿梭。愿新的一年，无论身在何处，都能拥有高质量的软绵绵好梦。"
    }
