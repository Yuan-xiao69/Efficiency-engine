"""
时间上下文数据模块。

定位感知驱动的五层数据，由 prompt_builder 格式化。
"""

import time as _time_module
from datetime import date, datetime
from typing import Optional

from .location import get_location
from .holidays import get_country_holidays, show_solar_terms
from .weather import get_weather


# ═══════════════════════════════════════════════════
# 第一层：时间日期（基于定位时区）
# ═══════════════════════════════════════════════════

_WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_WEEKDAY_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WEEKDAY_JP = ["月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜"]

_DATE_CN_STYLE = {"CN", "TW", "HK", "MO", "JP", "KR", "SG", "VN"}


def get_base_time(now_dt: datetime, country_code: str = "") -> dict:
    """基础时间信息。日期格式按国家习惯。"""
    wd = now_dt.weekday()
    if country_code == "JP":
        date_str = now_dt.strftime("%Y年%m月%d日")
        weekday_str = _WEEKDAY_JP[wd]
    elif country_code in _DATE_CN_STYLE:
        date_str = now_dt.strftime("%Y年%m月%d日")
        weekday_str = _WEEKDAY_CN[wd]
    else:
        date_str = now_dt.strftime("%B %d, %Y")
        weekday_str = _WEEKDAY_EN[wd]

    return {
        "utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "local": now_dt.isoformat(),
        "date_str": date_str,
        "time_str": now_dt.strftime("%H:%M"),
        "weekday": weekday_str,
        "unix_seconds": int(now_dt.timestamp()),
    }


# ═══════════════════════════════════════════════════
# 第二层：节气（仅东亚文化圈）
# ═══════════════════════════════════════════════════

_SOLAR_TERMS = [
    (1,  6, "小寒"), (1, 20, "大寒"),
    (2,  4, "立春"), (2, 19, "雨水"),
    (3,  6, "惊蛰"), (3, 21, "春分"),
    (4,  5, "清明"), (4, 20, "谷雨"),
    (5,  6, "立夏"), (5, 21, "小满"),
    (6,  6, "芒种"), (6, 21, "夏至"),
    (7,  7, "小暑"), (7, 23, "大暑"),
    (8,  8, "立秋"), (8, 23, "处暑"),
    (9,  8, "白露"), (9, 23, "秋分"),
    (10, 8, "寒露"), (10, 24, "霜降"),
    (11, 8, "立冬"), (11, 22, "小雪"),
    (12, 7, "大雪"), (12, 22, "冬至"),
]


def get_solar_terms(today: date) -> dict:
    """当前所处节气 + 下一个节气。"""
    current, upcoming = None, None

    for m, d, name in _SOLAR_TERMS:
        term_date = date(today.year, m, d)
        if term_date <= today:
            current = {"name": name, "date": term_date.strftime("%m月%d日")}
        else:
            upcoming = {
                "name": name,
                "date": term_date.strftime("%m月%d日"),
                "days": (term_date - today).days,
            }
            break

    if upcoming is None:
        m, d, name = _SOLAR_TERMS[0]
        next_date = date(today.year + 1, m, d)
        upcoming = {
            "name": name,
            "date": next_date.strftime("%m月%d日"),
            "days": (next_date - today).days,
        }

    return {"current_term": current, "next_term": upcoming}


# ═══════════════════════════════════════════════════
# 第三层：节日
# ═══════════════════════════════════════════════════

def get_upcoming_holidays(today: date, country_code: str,
                          within_days: int = 60) -> list:
    """返回未来 N 天内的本国节日（最多 3 个）。"""
    if not country_code:
        return []

    year = today.year
    holidays = get_country_holidays(country_code, year)
    if today.month >= 11:
        holidays += get_country_holidays(country_code, year + 1)

    result = []
    for m, d, name in holidays:
        for y in (year, year + 1):
            try:
                h_date = date(y, m, d)
            except ValueError:
                continue
            if h_date < today:
                continue
            delta = (h_date - today).days
            if delta <= within_days:
                result.append({
                    "name": name,
                    "date": h_date.strftime("%m月%d日"),
                    "days": delta,
                })
            break

    result.sort(key=lambda x: x["days"])
    return result[:3]


# ═══════════════════════════════════════════════════
# 第四层：工作时长
# ═══════════════════════════════════════════════════

def get_work_duration(session_started_at: Optional[float]) -> dict:
    """计算从 session 开始到现在的工作时长。"""
    if session_started_at is None or session_started_at == 0.0:
        return {"elapsed_minutes": 0, "elapsed_text": "", "should_remind": False}

    elapsed = _time_module.time() - session_started_at
    minutes = int(elapsed / 60)

    if minutes < 1:
        text = ""
    elif minutes < 60:
        text = f"{minutes}分钟"
    else:
        h, m = divmod(minutes, 60)
        text = f"{h}小时{m}分钟" if m > 0 else f"{h}小时"

    return {
        "elapsed_minutes": minutes,
        "elapsed_text": text,
        "should_remind": minutes >= 90,
    }


# ═══════════════════════════════════════════════════
# 组装入口
# ═══════════════════════════════════════════════════

def get_time_context(session_started_at: Optional[float] = None) -> dict:
    """获取完整时间上下文。

    Returns:
        {
            "location": {...} | None,    # 第〇层：定位信息
            "base": {...} | None,        # 第一层：时间日期
            "solar": {...} | None,       # 第二层：节气（非东亚国家为 None）
            "holidays": [...],           # 第三层：本地节日
            "weather": {...} | None,     # 第四层：天气
            "work": {...},               # 第五层：工作时长
        }
    """
    try:
        from hermes_time import now as hermes_now
        now_dt = hermes_now()
    except Exception:
        return {
            "location": None, "base": None, "solar": None,
            "holidays": [], "weather": None, "work": None,
        }

    # 第〇层：定位
    location = get_location()
    country_code = location["country_code"] if location else ""

    today = now_dt.date()

    # 天气
    weather = None
    if location and location.get("latitude", 0.0) != 0.0:
        weather = get_weather(
            location["latitude"], location["longitude"],
            location.get("city", ""),
        )

    return {
        "location": location,
        "base": get_base_time(now_dt, country_code),
        "solar": get_solar_terms(today) if show_solar_terms(country_code) else None,
        "holidays": get_upcoming_holidays(today, country_code),
        "weather": weather,
        "work": get_work_duration(session_started_at),
    }
