"""
定位感知模块。

总开关: HERMES_LOCATION_ENABLED=0 → 跳过所有定位，直接返回 None

定位来源优先级（总开关=1 时）：
  1. 操作系统定位（Windows: comtypes+COM | macOS: Swift helper | Linux: pydbus+GeoClue2）
  2. WiFi 定位（扫描 BSSID → Mozilla Location Service 免费 API）
  3. IP 定位（ipapi.co，梯子环境会不准）
  4. 手动配置（HERMES_LOCATION env，用户手动矫正）
  5. 全部失败 → 返回 None

缓存策略：整个 session 只请求一次，存到模块级 _location_cache。
"""

import json
import logging
import os
import platform
import re
import subprocess
import time
from typing import Optional
from urllib.request import urlopen, Request

logger = logging.getLogger(__name__)

# 模块级缓存：同一进程内只请求一次
_location_cache: Optional[dict] = None
_cache_time: float = 0.0

# 配置环境变量
_ENABLE_ENV = "HERMES_LOCATION_ENABLED"   # 1=开, 0=关, 默认开
_LOCATION_ENV = "HERMES_LOCATION"         # 手动矫正位置

# API URLs（全部免费、无需注册）
_WIFI_API_URL = "https://location.services.mozilla.com/v1/geolocate?key=no-key-needed"
_IP_API_URL = "https://ipapi.co/json/"


def get_location() -> Optional[dict]:
    """获取用户位置信息。

    Returns:
        None  → 定位失败/总开关关闭，各层降级为无位置模式
        dict  → {
            "country": "United States",
            "country_code": "US",
            "city": "Los Angeles",
            "timezone": "America/Los_Angeles",
            "latitude": 34.05,
            "longitude": -118.24,
            "source": "os_windows" | "os_macos" | "os_linux" | "wifi_mozilla" | "ip" | "config",
        }
    """
    global _location_cache, _cache_time

    # 已有缓存直接返回
    if _location_cache is not None:
        return _location_cache

    # ── 定位功能已关闭 ──
    return None

    # ── 总开关 ──
    if os.getenv(_ENABLE_ENV, "1").strip() == "0":
        logger.info("[EE:location] 总开关已关闭 (HERMES_LOCATION_ENABLED=0)")
        return None

    # ── 按优先级尝试 ──
    sources = [
        ("操作系统定位",   _from_os),
        # ("浏览器定位",     _from_browser),  # 阻塞25s，暂时关闭
        ("WiFi定位",       _from_wifi),
        ("IP定位",         _from_ip),
        ("手动配置",       _from_user_config),
    ]

    for label, func in sources:
        try:
            loc = func()
        except Exception:
            loc = None
        if loc:
            _location_cache = loc
            _cache_time = time.time()
            logger.info(
                "[EE:location] 来源=%s | country=%s city=%s tz=%s",
                loc["source"], loc["country_code"],
                loc.get("city", ""), loc.get("timezone", "UTC"),
            )
            return loc

    logger.warning("[EE:location] 所有定位方式均失败，使用无位置感知模式")
    return None


# ═══════════════════════════════════════════════════
# 来源 1：操作系统原生定位
# ═══════════════════════════════════════════════════

def _from_os() -> Optional[dict]:
    system = platform.system()
    try:
        if system == "Windows":
            coords = _from_windows()
        elif system == "Darwin":
            coords = _from_macos()
        elif system == "Linux":
            coords = _from_linux()
        else:
            return None

        if coords:
            lat, lng = coords
            return _from_coordinates(lat, lng, source=f"os_{system.lower()}")
    except Exception:
        pass
    return None


def _from_windows() -> Optional[tuple]:
    """Windows: comtypes 直调 Windows.Devices.Geolocation COM 接口。

    用户开关：Windows 设置 → 隐私与安全性 → 位置服务 → 开/关
    """
    try:
        from ._win_location import _get_windows_location_inner
        return _get_windows_location_inner()
    except ImportError:
        logger.debug("[EE:location:win] _win_location 模块不可用（非 Windows 或缺少 comtypes）")
        return None
    except Exception:
        return None


def _from_macos() -> Optional[tuple]:
    """macOS: 预编译 Swift helper 调 CoreLocation，PyObjC 作为备选。

    用户开关：系统设置 → 隐私与安全性 → 定位服务 → 开/关
    """
    import shutil

    # 首选：预编译 Swift helper
    helper = shutil.which("hermes_location_macos")
    if not helper:
        # 也搜效率引擎目录下
        import os as _os
        local = _os.path.join(_os.path.dirname(__file__), "..", "helpers", "hermes_location_macos")
        if _os.path.exists(local):
            helper = local

    if helper:
        try:
            r = subprocess.run(
                [helper], capture_output=True, text=True, timeout=15
            )
            if r.returncode == 0 and r.stdout.strip():
                lat_str, lng_str = r.stdout.strip().split(",", 1)
                lat_f, lng_f = float(lat_str), float(lng_str)
                if lat_f != 0.0 and lng_f != 0.0:
                    return (lat_f, lng_f)
        except Exception as e:
            logger.debug("[EE:location:mac] Swift helper 失败: %s", e)

    # 备选：PyObjC 直调
    return _macos_pyobjc_fallback()


def _macos_pyobjc_fallback() -> Optional[tuple]:
    """PyObjC 直调 CoreLocation。需要主线程 runloop，不一定能拿到结果。"""
    try:
        import CoreLocation
        from Foundation import NSRunLoop, NSDate

        manager = CoreLocation.CLLocationManager.alloc().init()
        auth = CoreLocation.CLLocationManager.authorizationStatus()
        if auth == 0:
            manager.requestWhenInUseAuthorization()

        manager.startUpdatingLocation()
        for _ in range(30):
            NSRunLoop.currentRunLoop().runUntilDate(
                NSDate.dateWithTimeIntervalSinceNow_(0.3)
            )
            loc = manager.location()
            if loc and loc.coordinate().latitude != 0:
                return (loc.coordinate().latitude, loc.coordinate().longitude)
        return None
    except (ImportError, Exception):
        return None


def _from_linux() -> Optional[tuple]:
    """Linux: pydbus 调 GeoClue2（D-Bus）。

    用户开关：GNOME/KDE 设置 → 隐私 → 位置服务 → 开/关
    """
    try:
        import dbus
    except ImportError:
        return None

    try:
        bus = dbus.SystemBus()
        manager = bus.get_object(
            "org.freedesktop.GeoClue2",
            "/org/freedesktop/GeoClue2/Manager",
        )
        client_path = manager.GetClient()
        client = bus.get_object("org.freedesktop.GeoClue2", client_path)
        props = dbus.Interface(client, "org.freedesktop.DBus.Properties")
        lat = float(props.Get("org.freedesktop.GeoClue2.Client", "Latitude"))
        lng = float(props.Get("org.freedesktop.GeoClue2.Client", "Longitude"))
        if lat == 0.0 and lng == 0.0:
            return None
        return (lat, lng)
    except Exception as e:
        logger.debug("[EE:location:linux] GeoClue2 失败: %s", e)
        return None


# ═══════════════════════════════════════════════════
# 来源 2：浏览器定位
# ═══════════════════════════════════════════════════

def _from_browser() -> Optional[dict]:
    """浏览器 navigator.geolocation。浏览器是系统信任的正规窗口应用。"""
    try:
        from ._browser_location import get_location as browser_get_location
    except ImportError:
        return None
    coords = browser_get_location(timeout=25)
    if coords:
        lat, lng = coords
        return _from_coordinates(lat, lng, source="browser")
    return None


# ═══════════════════════════════════════════════════
# 来源 3：WiFi 定位（Mozilla Location Service）
# ═══════════════════════════════════════════════════

def _from_wifi() -> Optional[dict]:
    """扫描周围 WiFi 热点 BSSID，通过 Mozilla 免费 API 定位。"""
    bssids = _scan_wifi_bssids()
    if not bssids:
        return None
    try:
        payload = json.dumps(
            [{"macAddress": b, "signalStrength": -50} for b in bssids]
        ).encode()
        req = Request(_WIFI_API_URL, data=payload,
                       headers={"Content-Type": "application/json",
                                "User-Agent": "Hermes/1.0"})
        with urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())
        lat = float(result["location"]["lat"])
        lng = float(result["location"]["lng"])
        return _from_coordinates(lat, lng, source="wifi_mozilla")
    except Exception as e:
        logger.debug("[EE:location:wifi] 定位失败: %s", e)
        return None


def _scan_wifi_bssids() -> list:
    """获取周围 WiFi 热点的 BSSID（MAC 地址）列表。"""
    system = platform.system()
    try:
        if system == "Windows":
            output = subprocess.run(
                ["netsh", "wlan", "show", "networks", "mode=Bssid"],
                capture_output=True, text=True, timeout=5,
            ).stdout
        elif system == "Darwin":
            output = subprocess.run(
                ["/System/Library/PrivateFrameworks/Apple80211.framework/"
                 "Versions/Current/Resources/airport", "-s"],
                capture_output=True, text=True, timeout=5,
            ).stdout
        else:
            output = subprocess.run(
                ["nmcli", "-t", "-f", "BSSID", "dev", "wifi", "list"],
                capture_output=True, text=True, timeout=5,
            ).stdout
    except Exception:
        return []

    return re.findall(
        r'([0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:'
        r'[0-9a-fA-F]{2}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2})',
        output,
    )


# ═══════════════════════════════════════════════════
# 来源 4：IP 定位
# ═══════════════════════════════════════════════════

def _from_ip() -> Optional[dict]:
    """通过 IP 地址获取位置。梯子环境下不准确。"""
    try:
        req = Request(_IP_API_URL, headers={"User-Agent": "Hermes/1.0"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode())
    except Exception as e:
        logger.debug("[EE:location:ip] 请求失败: %s", e)
        return None

    if not data or data.get("error"):
        return None

    return {
        "country": data.get("country_name", ""),
        "country_code": data.get("country_code", "").upper(),
        "city": data.get("city", ""),
        "timezone": data.get("timezone", "UTC"),
        "latitude": float(data.get("latitude", 0)),
        "longitude": float(data.get("longitude", 0)),
        "source": "ip",
    }


# ═══════════════════════════════════════════════════
# 来源 5：用户手动配置
# ═══════════════════════════════════════════════════

def _from_user_config() -> Optional[dict]:
    raw = os.getenv(_LOCATION_ENV, "").strip()
    if not raw:
        return None

    # "国家代码/城市" 如 "US/Los Angeles"
    if "/" in raw and not raw.startswith("+") and not raw.startswith("-"):
        parts = raw.split("/", 1)
        cc = parts[0].strip().upper()
        city = parts[1].strip() if len(parts) > 1 else ""
        return {
            "country": _country_name(cc), "country_code": cc,
            "city": city, "timezone": _country_default_tz(cc),
            "latitude": _country_lat(cc), "longitude": _country_lon(cc),
            "source": "config",
        }

    # "纬度,经度" 如 "35.68,139.76"
    if "," in raw:
        try:
            lat, lng = map(float, raw.split(",", 2))
            return _from_coordinates(lat, lng, source="config_coords")
        except ValueError:
            pass

    # IANA 时区名 如 "America/Los_Angeles"
    return {
        "country": "", "country_code": _tz_to_country(raw),
        "city": "", "timezone": raw,
        "latitude": 0.0, "longitude": 0.0, "source": "config",
    }


# ═══════════════════════════════════════════════════
# 坐标反查（OS / WiFi 定位后统一调用）
# ═══════════════════════════════════════════════════

def _from_coordinates(lat: float, lng: float,
                      source: str = "") -> Optional[dict]:
    """根据经纬度反查国家/城市/时区。"""
    try:
        url = f"https://ipapi.co/{lat},{lng}/json/"
        req = Request(url, headers={"User-Agent": "Hermes/1.0"})
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return None

    if not data or data.get("error"):
        return None

    return {
        "country": data.get("country_name", ""),
        "country_code": data.get("country_code", "").upper(),
        "city": data.get("city", ""),
        "timezone": data.get("timezone", "UTC"),
        "latitude": lat, "longitude": lng,
        "source": source,
    }


# ═══════════════════════════════════════════════════
# 辅助映射表
# ═══════════════════════════════════════════════════

def _country_name(code: str) -> str:
    _MAP = {
        "CN": "China", "US": "United States", "JP": "Japan",
        "KR": "South Korea", "GB": "United Kingdom", "DE": "Germany",
        "FR": "France", "TW": "Taiwan", "HK": "Hong Kong",
        "MO": "Macau", "SG": "Singapore", "VN": "Vietnam",
        "CA": "Canada", "AU": "Australia", "IN": "India",
        "BR": "Brazil", "RU": "Russia", "IT": "Italy",
        "ES": "Spain", "NL": "Netherlands", "SE": "Sweden",
        "NO": "Norway", "DK": "Denmark", "FI": "Finland",
        "CH": "Switzerland", "AT": "Austria", "BE": "Belgium",
        "PT": "Portugal", "PL": "Poland", "UA": "Ukraine",
        "TR": "Turkey", "MX": "Mexico", "AR": "Argentina",
        "TH": "Thailand", "MY": "Malaysia", "ID": "Indonesia",
        "PH": "Philippines", "NZ": "New Zealand", "ZA": "South Africa",
    }
    return _MAP.get(code, "")


def _country_default_tz(code: str) -> str:
    _MAP = {
        "CN": "Asia/Shanghai", "US": "America/Chicago",
        "JP": "Asia/Tokyo", "KR": "Asia/Seoul",
        "GB": "Europe/London", "DE": "Europe/Berlin",
        "FR": "Europe/Paris", "TW": "Asia/Taipei",
        "HK": "Asia/Hong_Kong", "SG": "Asia/Singapore",
        "CA": "America/Toronto", "AU": "Australia/Sydney",
        "IN": "Asia/Kolkata", "BR": "America/Sao_Paulo",
        "RU": "Europe/Moscow", "IT": "Europe/Rome",
        "ES": "Europe/Madrid", "NL": "Europe/Amsterdam",
    }
    return _MAP.get(code, "UTC")


def _country_lat(code: str) -> float:
    _MAP = {
        "CN": 35.86, "US": 39.83, "JP": 35.68, "KR": 37.57,
        "GB": 51.51, "DE": 52.52, "FR": 48.86, "TW": 25.03,
        "HK": 22.32, "SG": 1.35, "CA": 43.65, "AU": -33.87,
        "IN": 28.61, "BR": -15.78, "IT": 41.90, "ES": 40.42,
    }
    return _MAP.get(code, 0.0)


def _country_lon(code: str) -> float:
    _MAP = {
        "CN": 104.20, "US": -98.58, "JP": 139.76, "KR": 127.98,
        "GB": -0.12, "DE": 13.40, "FR": 2.35, "TW": 121.53,
        "HK": 114.17, "SG": 103.82, "CA": -79.38, "AU": 151.21,
        "IN": 77.21, "BR": -47.86, "IT": 12.50, "ES": -3.70,
    }
    return _MAP.get(code, 0.0)


def _tz_to_country(tz: str) -> str:
    if not tz:
        return ""
    if "Shanghai" in tz or "Harbin" in tz or "Chongqing" in tz:
        return "CN"
    if "Tokyo" in tz:
        return "JP"
    if "Seoul" in tz:
        return "KR"
    if "London" in tz:
        return "GB"
    if "Berlin" in tz:
        return "DE"
    if "Paris" in tz:
        return "FR"
    for region, code in [
        ("Los_Angeles", "US"), ("New_York", "US"),
        ("Chicago", "US"), ("Denver", "US"),
    ]:
        if region in tz:
            return code
    return ""


