"""
Windows 定位子模块。

调用编译好的 hermes_location.exe（C# WinForms + WinRT Geolocator）。
首次运行 Windows 弹系统授权框，用户点"允许"后永久记住。
之后运行直接返回坐标，全程静默。
"""

import logging
import os
import subprocess

logger = logging.getLogger(__name__)

_HELPER = os.path.join(
    os.path.dirname(__file__), "..", "helpers", "hermes_location.exe"
)


def _get_windows_location_inner():
    """调 hermes_location.exe 获取位置。

    返回 (latitude, longitude) 或 None。
    None → 上层自动降级到 WiFi → IP → 手动配置。
    """
    if not os.path.exists(_HELPER):
        logger.debug("[EE:location:win] helper 不存在: %s", _HELPER)
        return None

    try:
        r = subprocess.run(
            [_HELPER],
            capture_output=True, text=True, timeout=20,
            encoding="gbk", errors="replace",
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        logger.debug("[EE:location:win] 超时")
        return None
    except Exception as e:
        logger.debug("[EE:location:win] 调用失败: %s", e)
        return None

    stdout = r.stdout.strip()
    stderr = r.stderr.strip() if r.stderr else ""

    if stderr == "DENIED":
        logger.info("[EE:location:win] 用户拒绝了位置授权")
        return None
    if stderr.startswith("ERROR:") or stderr == "TIMEOUT":
        logger.debug("[EE:location:win] %s", stderr)
        return None

    try:
        lat_str, lng_str = stdout.split(",", 1)
        lat, lng = float(lat_str), float(lng_str)
        if lat == 0.0 and lng == 0.0:
            return None
        logger.debug("[EE:location:win] lat=%.4f lng=%.4f", lat, lng)
        return (lat, lng)
    except (ValueError, IndexError):
        logger.debug("[EE:location:win] 解析失败: %s", stdout)
        return None
