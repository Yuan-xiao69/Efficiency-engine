"""工具同步引擎 — 启动全量同步 + 运行时增量同步 + 自动标签。

每次 pre_llm_call 检测 registry._generation 变化，触发增量 diff。
新增工具自动打标签（中英映射 + 分词），消失工具标记 removed。
manual_tags 永不覆盖。
"""

import json
import logging
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_CACHE_PATH = Path(__file__).resolve().parent / "tools_cache.json"
REMOVAL_GRACE_LOCAL = 3
REMOVAL_GRACE_MCP = 5

EN_CN_MAP = {
    "search": "搜索", "find": "查找", "read": "读取", "write": "写入",
    "file": "文件", "browser": "浏览器", "web": "网页", "page": "页面",
    "navigate": "导航", "click": "点击", "keyboard": "键盘", "mouse": "鼠标",
    "code": "代码", "execute": "执行", "memory": "记忆", "knowledge": "知识库",
    "expert": "专家", "expertise": "专长", "tag": "标签", "link": "链接",
    "graph": "图谱", "timeline": "时间线", "fact": "事实", "source": "来源",
    "sync": "同步", "migrate": "迁移", "anomaly": "异常",
    "contradiction": "矛盾", "doctor": "诊断", "health": "健康",
    "delete": "删除", "create": "创建", "update": "更新", "list": "列表",
    "config": "配置", "skill": "技能", "task": "任务", "job": "工作",
    "put": "写入", "get": "读取", "query": "查询", "transcript": "转录",
    "embed": "嵌入", "chunk": "分块", "crawl": "爬取", "score": "评分",
    "calibrat": "校准", "salience": "显著", "orphan": "孤立",
}


def _auto_tag(name: str, desc: str) -> list[str]:
    """从工具名和描述中自动提取标签。"""
    text = (name + " " + (desc or "")).lower()
    tags: set[str] = set()
    for en, cn in EN_CN_MAP.items():
        if en in text:
            tags.add(en)
            tags.add(cn)
    for m in re.findall(r'[一-鿿]{2,}', desc or ""):
        tags.add(m)
    if not tags:
        tags.add(name.rsplit("_", 1)[-1][:10])
    return list(tags)[:12]


class ToolSync:
    """工具同步引擎。每次 pre_llm_call 检查 registry._generation 变化。"""

    def __init__(self, cache_path: str | None = None):
        self._path = Path(cache_path) if cache_path else DEFAULT_CACHE_PATH
        self._last_generation: int = -1
        self._synced_at_least_once: bool = False
        self.cache: dict[str, Any] = self._load_cache()

    # ── 公共接口 ──
    def maybe_sync(self) -> bool:
        """检查 registry._generation，变了就增量同步。返回是否变化。"""
        try:
            from tools.registry import registry
            gen = registry._generation
        except Exception:
            return False
        if gen != self._last_generation:
            self._incremental_sync()
            self._last_generation = gen
            self._synced_at_least_once = True
            return True
        return False

    def full_sync(self) -> None:
        """全量同步。首次 pre_llm_call 或手动触发。"""
        self._incremental_sync()
        self._synced_at_least_once = True

    # ── 内部 ──
    def _incremental_sync(self):
        try:
            from tools.registry import registry
            current = {e.name: e for e in registry._snapshot_entries()}
        except Exception as exc:
            logger.warning("ToolSync: 无法访问工具注册表 (%s)", exc)
            return

        cached_tools: dict = self.cache.setdefault("tools", {})
        grace = {True: REMOVAL_GRACE_MCP, False: REMOVAL_GRACE_LOCAL}

        # 新增 / 更新
        for name, entry in current.items():
            if name not in cached_tools:
                tags = _auto_tag(entry.name, entry.description or "")
                cached_tools[name] = {
                    "toolset": entry.toolset or "other",
                    "description": entry.description or "",
                    "auto_tags": tags,
                    "manual_tags": [],
                    "effective_tags": list(tags),
                    "usage_count": 0,
                    "removed_count": 0,
                    "status": "active",
                }
            else:
                meta = cached_tools[name]
                if meta.get("status") == "removed":
                    reason = meta.get("removed_reason", "")
                    if reason.startswith("去重"):
                        # 原始保留的工具还在 → 不复活
                        kept_name = reason.split("与 ", 1)[1].split(" 功能", 1)[0]
                        if kept_name in current:
                            continue
                        # 原始工具没了 → 复活备胎
                        meta["status"] = "active"
                        meta.pop("removed_reason", None)
                        meta["removed_count"] = 0
                    else:
                        meta["status"] = "active"
                        meta["removed_count"] = 0
                meta["auto_tags"] = _auto_tag(entry.name, entry.description or "")
                meta["effective_tags"] = list(
                    set(meta.get("manual_tags", [])) | set(meta["auto_tags"]))

        # 消失检测
        for name, meta in list(cached_tools.items()):
            if name not in current and meta.get("status") == "active":
                meta["removed_count"] = meta.get("removed_count", 0) + 1
                is_mcp = (meta.get("toolset", "") == "gbrain")
                if meta["removed_count"] >= grace[is_mcp]:
                    meta["status"] = "removed"

        # 重建索引
        self._rebuild_indices(cached_tools)

        # V7: 去重 + 自动打标签
        _dedup_and_tag(cached_tools)

        self._save_cache()
        logger.info(
            "ToolSync: 同步完成, %d 工具活跃",
            sum(1 for m in cached_tools.values() if m.get("status") == "active"))

    def _rebuild_indices(self, tools: dict):
        """重建 toolset_index + tag_index。"""
        toolset_index: dict = defaultdict(list)
        tag_index: dict = defaultdict(list)
        for name, meta in tools.items():
            if meta.get("status") != "active":
                continue
            ts = meta.get("toolset", "other")
            toolset_index[ts].append(name)
            for tag in meta.get("effective_tags", []):
                tag_index[tag].append(name)
        for idx in (toolset_index, tag_index):
            for k in idx:
                idx[k] = sorted(set(idx[k]))
        self.cache["toolset_index"] = dict(toolset_index)
        self.cache["tag_index"] = dict(tag_index)

    def _load_cache(self) -> dict:
        if self._path.exists():
            try:
                return json.loads(self._path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"version": 1, "tools": {}, "toolset_index": {}, "tag_index": {}}

    def _save_cache(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self._path)
        except Exception as exc:
            logger.warning("ToolSync: 缓存写入失败 (%s)", exc)

    @property
    def is_ready(self) -> bool:
        return self._synced_at_least_once

    @property
    def total_tools(self) -> int:
        return sum(1 for m in self.cache.get("tools", {}).values()
                   if m.get("status") == "active")


# ── V7 新增：去重 + 自动打标签 ──

# toolset → (权限规则, 任务标签元组, 功能标签)
# 权限规则: "read" | "write" | "name"（从工具名推断）
# 未列出的 toolset 默认: ("read", (), "keyword")
TOOLSET_RULES = {
    # ── 核心：始终暴露 ──
    "file":            ("name",  ("code", "file"),    "always"),
    "web":             ("read",  ("web",),            "always"),
    "browser":         ("read",  ("web",),            "always"),
    "browser-cdp":     ("write", ("web",),            "always"),
    "memory":          ("read",  ("kb",),             "always"),
    "mempalace":       ("name",  ("kb",),             "always"),
    "mcp-gbrain":      ("name",  ("kb", "file"),      "always"),
    "skills":          ("read",  ("kb",),             "always"),
    "session_search":  ("read",  ("kb",),             "always"),
    "vision":          ("read",  (),                  "always"),
    "video":           ("read",  (),                  "always"),
    "clarify":         ("read",  (),                  "always"),
    "kanban":          ("read",  (),                  "always"),
    "todo":            ("write", (),                  "always"),
    "caveman":         ("write", (),                  "always"),
    "moa":             ("read",  (),                  "keyword"),
    "x_search":        ("read",  (),                  "keyword"),
    # ── 通用工具：有专用时不暴露 ──
    "terminal":        ("write", ("code", "execute"), "universal"),
    "code_execution":  ("write", ("code", "execute"), "universal"),
    # ── 领域专用：用户提及时暴露 ──
    "ga":              ("name",  ("code", "file"),    "keyword"),
    "spotify":         ("read",  (),                  "keyword"),
    "homeassistant":   ("read",  (),                  "keyword"),
    "feishu_drive":    ("read",  ("msg",),            "keyword"),
    "feishu_doc":      ("read",  ("msg",),            "keyword"),
    "hermes-yuanbao":  ("read",  ("msg",),            "keyword"),
    "discord":         ("write", ("msg",),            "keyword"),
    "discord_admin":   ("write", ("msg",),            "keyword"),
    "messaging":       ("write", ("msg",),            "keyword"),
    "image_gen":       ("write", (),                  "keyword"),
    "video_gen":       ("write", (),                  "keyword"),
    "tts":             ("write", (),                  "keyword"),
    "cronjob":         ("write", (),                  "keyword"),
    "delegation":      ("write", (),                  "keyword"),
    "computer_use":    ("write", (),                  "keyword"),
}

# 写类工具名关键词（权限=name 时用）
_NAME_WRITE_KW = (
    "write", "edit", "create", "patch", "delete", "remove", "purge",
    "put", "add", "commit", "restore", "send", "run", "execute",
    "build", "install", "deploy", "notify", "sync",
    "compress", "block", "unblock", "complete",
)


def _dedup_and_tag(cached_tools: dict) -> None:
    """去重 + 自动打标签。修改 cached_tools 原地生效。"""
    _dedup_tools(cached_tools)
    for name, info in cached_tools.items():
        if info.get("status") != "removed":
            ts = info.get("toolset", "")
            info["tags"] = generate_tags(name, ts)
            for old_key in ("auto_tags", "manual_tags", "effective_tags"):
                info.pop(old_key, None)


def _dedup_tools(cached_tools: dict) -> None:
    """同类工具按功能签名去重。"""
    seen = {}
    for name, info in list(cached_tools.items()):
        if info.get("status") != "active":
            continue
        sig = _func_signature(name, info)
        if sig in seen:
            cached_tools[name]["status"] = "removed"
            cached_tools[name]["removed_reason"] = f"去重: 与 {seen[sig]} 功能重复"
        else:
            seen[sig] = name


def _func_signature(name: str, info: dict) -> str:
    """提取功能签名：去掉通用前缀后的工具名。

    同名（去前缀后）=同功能 → 去重。
    例: mcp_web_search → web_search，与内置 web_search 重复 → 去重。
         search_files 和 web_search → 不同名 → 保留。
    """
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) >= 3:
            return parts[-1]

    PREFIXES = (
        "homeassistant_", "hermes_yuanbao_", "feishu_drive_", "feishu_doc_",
        "firecrawl_", "mempalace_", "dingtalk_", "discord_",
        "caveman_", "spotify_", "kanban_", "gbrain_",
        "mcp_", "ga_", "plugin_", "yb_", "ha_",
    )
    for prefix in PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix):]

    return name


# 工具名关键词 → 功能标签覆盖（同 toolset 内按名细分）
_NAME_FUNC_OVERRIDE = {
    # browser: 查看保留 always，操作/高级改为 keyword
    "click": "keyword", "type": "keyword", "scroll": "keyword",
    "press": "keyword", "back": "keyword", "console": "keyword",
    "get_images": "keyword", "browser_vision": "keyword",
    # kanban: 查看保留 always，写操作改为 keyword
    "create": "keyword", "complete": "keyword", "block": "keyword",
    "unblock": "keyword", "comment": "keyword", "link": "keyword",
    "heartbeat": "keyword",
    # disc ord: discord_admin 不单独暴露
    "admin": "keyword",
    # gbrain 后台/admin：不污染日常工具列表，用户提了才给
    "_job": "keyword", "run_doctor": "keyword", "sync_brain": "keyword",
    "purge_deleted": "keyword", "log_ingest": "keyword",
    "sources_add": "keyword", "sources_remove": "keyword",
    "put_raw": "keyword", "revert_version": "keyword",
    "forget_fact": "keyword", "code_traversal_cache": "keyword",
    "find_anomalies": "keyword", "find_contradictions": "keyword",
    "find_orphans": "keyword", "find_trajectory": "keyword",
    "get_calibration_profile": "keyword", "takes_calibration": "keyword",
    "takes_scorecard": "keyword", "get_ingest_log": "keyword",
    "get_health": "keyword", "get_brain_identity": "keyword",
    "search_by_image": "keyword",
    "file_upload": "keyword", "file_url": "keyword",
    "send_job_message": "keyword", "whoami": "keyword",
    # gbrain 知识库：非核心查询 → keyword
    "sources_list": "keyword", "sources_status": "keyword",
    "get_recent_salience": "keyword", "get_recent_transcripts": "keyword",
    "get_raw_data": "keyword", "find_experts": "keyword",
    "takes_list": "keyword", "takes_search": "keyword",
    "get_stats": "keyword", "get_versions": "keyword",
    "get_timeline": "keyword", "get_chunks": "keyword", "get_tags": "keyword",
    "get_backlinks": "keyword", "traverse_graph": "keyword",
    "file_list": "keyword",
    "add_timeline_entry": "keyword",
}


def generate_tags(name: str, toolset: str) -> list[str]:
    """根据 toolset + 工具名生成标签。toolset 硬映射为主。"""
    perm_rule, task_tags, func_tag = TOOLSET_RULES.get(
        toolset, ("read", (), "keyword"))

    # 工具名级覆盖
    n = name.lower()
    for kw, override in _NAME_FUNC_OVERRIDE.items():
        if kw in n:
            func_tag = override
            break

    if perm_rule == "read":
        perm = "read"
    elif perm_rule == "write":
        perm = "write"
    else:  # "name" — 从工具名推断
        n = name.lower()
        if any(kw in n for kw in ("delete", "remove", "purge", "forget")):
            perm = "delete"
        elif any(kw in n for kw in _NAME_WRITE_KW):
            perm = "write"
        else:
            perm = "read"

    tags = [perm, func_tag]
    tags.extend(task_tags)
    return tags
