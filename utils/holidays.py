"""
多国家节日数据模块。

已内置数据的国家：CN/US/JP/KR/GB/DE/FR（直接查表，无需网络）
其他国家：通过 Nager.Date API 在线查询（免费、无需注册）
"""

import json
import logging
from datetime import date
from typing import Optional
from urllib.request import urlopen, Request

logger = logging.getLogger(__name__)

# Nager.Date 公共 API（免费、无需认证）
_NAGER_API = "https://date.nager.at/api/v3/NextPublicHolidays"

# 东亚文化圈国家代码（显示二十四节气）
_EAST_ASIAN_COUNTRIES = {"CN", "TW", "HK", "MO", "JP", "KR", "SG", "VN"}


def show_solar_terms(country_code: str) -> bool:
    """该国家是否需要显示二十四节气。"""
    return country_code in _EAST_ASIAN_COUNTRIES


# ═══════════════════════════════════════════════════
# 内置国家节日表（公历日期）
# ═══════════════════════════════════════════════════

_HOLIDAYS_CN_FIXED = [
    (1, 1, "元旦"),
    (5, 1, "劳动节"),
    (10, 1, "国庆节"),
]

_HOLIDAYS_CN_LUNAR_FALLBACK = [
    (1, 29, "春节"), (1, 15, "元宵节"),
    (5, 31, "端午节"), (8, 19, "七夕"),
    (9, 25, "中秋节"), (10, 30, "重阳节"),
]

_HOLIDAYS_US = [
    (1, 1, "New Year's Day"),
    (1, 20, "Martin Luther King Jr. Day"),
    (2, 17, "Presidents' Day"),
    (5, 26, "Memorial Day"),
    (7, 4, "Independence Day"),
    (9, 1, "Labor Day"),
    (10, 13, "Columbus Day"),
    (11, 11, "Veterans Day"),
    (11, 27, "Thanksgiving"),
    (12, 25, "Christmas"),
]

_HOLIDAYS_JP = [
    (1, 1, "元日"),
    (2, 11, "建国記念の日"),
    (2, 23, "天皇誕生日"),
    (4, 29, "昭和の日"),
    (5, 3, "憲法記念日"),
    (5, 4, "みどりの日"),
    (5, 5, "こどもの日"),
    (7, 21, "海の日"),
    (8, 11, "山の日"),
    (9, 15, "敬老の日"),
    (11, 3, "文化の日"),
    (11, 23, "勤労感謝の日"),
]

_HOLIDAYS_KR = [
    (1, 1, "신정"),
    (3, 1, "삼일절"),
    (5, 5, "어린이날"),
    (6, 6, "현충일"),
    (8, 15, "광복절"),
    (10, 3, "개천절"),
    (10, 9, "한글날"),
    (12, 25, "크리스마스"),
]

_HOLIDAYS_GB = [
    (1, 1, "New Year's Day"),
    (5, 5, "Early May Bank Holiday"),
    (5, 26, "Spring Bank Holiday"),
    (8, 25, "Summer Bank Holiday"),
    (12, 25, "Christmas Day"),
    (12, 26, "Boxing Day"),
]

_HOLIDAYS_DE = [
    (1, 1, "Neujahr"),
    (5, 1, "Tag der Arbeit"),
    (10, 3, "Tag der Deutschen Einheit"),
    (12, 25, "1. Weihnachtstag"),
    (12, 26, "2. Weihnachtstag"),
]

_HOLIDAYS_FR = [
    (1, 1, "Jour de l'an"),
    (5, 1, "Fête du Travail"),
    (5, 8, "Victoire 1945"),
    (7, 14, "Fête Nationale"),
    (8, 15, "Assomption"),
    (11, 1, "Toussaint"),
    (11, 11, "Armistice 1918"),
    (12, 25, "Noël"),
]


_COUNTRY_HOLIDAYS = {
    "CN": _HOLIDAYS_CN_FIXED,
    "US": _HOLIDAYS_US,
    "JP": _HOLIDAYS_JP,
    "KR": _HOLIDAYS_KR,
    "GB": _HOLIDAYS_GB,
    "DE": _HOLIDAYS_DE,
    "FR": _HOLIDAYS_FR,
}


def get_country_holidays(country_code: str, year: int) -> list:
    """获取指定国家指定年份的节日列表。

    返回: [(month, day, name), ...]

    优先级：
      1. 中国 → 固定节日 + 农历节日（zhdate 或 fallback）
      2. 内置表 → US/JP/KR/GB/DE/FR
      3. Nager.Date API → 在线查询
      4. 完全失败 → 空列表
    """
    if country_code == "CN":
        return _get_cn_holidays(year)

    if country_code in _COUNTRY_HOLIDAYS:
        return list(_COUNTRY_HOLIDAYS[country_code])

    return _from_nager_api(country_code, year)


def _get_cn_holidays(year: int) -> list:
    """中国节日 = 公历固定 + 农历。"""
    result = list(_HOLIDAYS_CN_FIXED)
    try:
        from zhdate import ZhDate
        lunar_map = [
            (1, 1, "春节"), (1, 15, "元宵节"),
            (5, 5, "端午节"), (7, 7, "七夕"),
            (8, 15, "中秋节"), (9, 9, "重阳节"),
        ]
        for l_month, l_day, name in lunar_map:
            g_date = ZhDate(year, l_month, l_day).to_datetime().date()
            result.append((g_date.month, g_date.day, name))
    except ImportError:
        result.extend(_HOLIDAYS_CN_LUNAR_FALLBACK)
    return result


def _from_nager_api(country_code: str, year: int) -> list:
    """通过 Nager.Date 公共 API 获取节日。"""
    try:
        url = f"{_NAGER_API}/{country_code}"
        req = Request(url, headers={"User-Agent": "Hermes/1.0"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        logger.debug("[EE:holidays] Nager API 失败: %s", e)
        return []

    result = []
    for entry in (data or []):
        try:
            d = date.fromisoformat(entry["date"])
            if d.year == year:
                result.append((d.month, d.day,
                               entry.get("localName", entry["name"])))
        except (ValueError, KeyError):
            continue
    return result
