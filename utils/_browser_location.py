"""
浏览器定位模块。

开本地 HTTP 服务 → 浏览器 navigator.geolocation → 坐标回传。
浏览器是正规窗口应用，Windows 信任它。首次弹授权框，之后静默。

端口 19876 固定，浏览器按 origin 记住授权。
"""

import http.server
import json
import logging
import socket
import threading
import time
import webbrowser
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

_PORT = 19876

# HTML 页面：获取位置 → 回传 → 自动关闭
_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Hermes Location</title>
<style>body{{font-family:sans-serif;text-align:center;padding-top:50px}}
button{{font-size:18px;padding:10px 40px;cursor:pointer}}</style></head>
<body>
<p>Hermes 需要获取你的位置信息</p>
<button id="btn" onclick="getLoc()">获取位置</button>
<p id="msg"></p>
<script>
function send(lat, lng){{
    var x=new XMLHttpRequest();
    x.open("POST","/result",false);
    x.setRequestHeader("Content-Type","application/json");
    x.send(JSON.stringify({{lat:lat,lng:lng}}));
    if(x.status==200){{document.getElementById("msg").innerText="OK";setTimeout(function(){{window.close()}},500);}}
}}
function fail(err){{
    var x=new XMLHttpRequest();
    x.open("POST","/result",false);
    x.setRequestHeader("Content-Type","application/json");
    x.send(JSON.stringify({{error:err.message||"DENIED"}}));
    document.getElementById("msg").innerText="失败: "+(err.message||"DENIED");
}}
function getLoc(){{
    document.getElementById("btn").disabled=true;
    document.getElementById("msg").innerText="等待授权...";
    navigator.geolocation.getCurrentPosition(
        function(p){{send(p.coords.latitude,p.coords.longitude);}},
        function(e){{fail(e);}},
        {{timeout:15000,enableHighAccuracy:false}}
    );
}}
// 自动触发（已授权过的情况直接拿）
setTimeout(function(){{
    document.getElementById("msg").innerText="自动获取中...";
    getLoc();
}}, 500);
</script></body></html>"""


def get_location(timeout: float = 20.0) -> tuple | None:
    """浏览器定位。返回 (lat, lng) 或 None。"""
    result_holder = {"coords": None, "done": threading.Event()}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/" or path == "/index.html":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_PAGE.encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length))
            if "error" in data:
                logger.debug("[EE:loc:browser] 浏览器返回错误: %s", data["error"])
            else:
                lat = float(data.get("lat", 0))
                lng = float(data.get("lng", 0))
                if lat != 0 or lng != 0:
                    result_holder["coords"] = (lat, lng)
                    logger.debug("[EE:loc:browser] lat=%.4f lng=%.4f", lat, lng)
            self.send_response(200)
            self.end_headers()
            result_holder["done"].set()

        def log_message(self, *args):
            pass  # 静默

    server = http.server.HTTPServer(("127.0.0.1", _PORT), Handler)
    server.timeout = 1

    thread = threading.Thread(target=_run_server, args=(server,), daemon=True)
    thread.start()

    # 打开浏览器
    time.sleep(0.1)  # 等服务启动
    webbrowser.open(f"http://127.0.0.1:{_PORT}")

    # 等待结果
    if not result_holder["done"].wait(timeout):
        logger.debug("[EE:loc:browser] 超时")
        result_holder["coords"] = None

    server.shutdown()
    thread.join(timeout=2)
    return result_holder["coords"]


def _run_server(server):
    try:
        server.serve_forever()
    except Exception:
        pass
