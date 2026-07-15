"""
天气信息模块。

数据来源：wttr.in（免费、无需注册、返回 JSON）
缓存 30 分钟，不每轮请求。
"""

import json
import logging
import time
from typing import Optional
from urllib.request import urlopen, Request

logger = logging.getLogger(__name__)

# 缓存：{cache_key: (timestamp, data)}
_weather_cache: dict = {}
_CACHE_TTL = 1800  # 30 分钟


def get_weather(latitude: float, longitude: float,
                city: str = "") -> Optional[dict]:
    """获取当前天气信息。

    Args:
        latitude, longitude: 坐标
        city: 城市名（可选，仅用于日志）

    Returns:
        None → 获取失败，不显示天气
        dict → {
            "condition": "Sunny",
            "temp_c": 28,
            "humidity": "55",
            "wind": "15 km/h",
            "source": "wttr.in",
        }
    """
    if latitude == 0.0 and longitude == 0.0:
        return None

    # 缓存检查
    cache_key = f"{latitude:.1f},{longitude:.1f}"
    if cache_key in _weather_cache:
        ts, data = _weather_cache[cache_key]
        if time.time() - ts < _CACHE_TTL:
            return data

    try:
        url = f"https://wttr.in/{latitude},{longitude}?format=j1"
        req = Request(url, headers={"User-Agent": "Hermes/1.0"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        logger.debug("[EE:weather] 获取失败: %s", e)
        return None

    try:
        current = data["current_condition"][0]
        result = {
            "condition": current["weatherDesc"][0]["value"],
            "temp_c": int(current["temp_C"]),
            "humidity": current["humidity"],
            "wind": current["windspeedKmph"] + " km/h",
            "source": "wttr.in",
        }
    except (KeyError, IndexError, ValueError) as e:
        logger.debug("[EE:weather] 解析失败: %s", e)
        return None

    _weather_cache[cache_key] = (time.time(), result)
    logger.debug(
        "[EE:weather] %s %s°C %s | %s",
        result["condition"], result["temp_c"],
        city or f"{latitude},{longitude}",
        result["wind"],
    )
    return result
