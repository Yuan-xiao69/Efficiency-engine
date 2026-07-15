"""V7 Recall Layer — 标签匹配过滤。

四层过滤: 权限 → 任务匹配 → 专用优先 → 关键词触发
不评分，不排序，不猜 LLM 要什么。
"""

import logging

logger = logging.getLogger(__name__)

# 任务 → 匹配标签（工具标签与任务标签有交集 → 保留）
TASK_MATCH = {
    "code":    {"code", "file", "execute"},
    "kb":      {"kb", "file"},
    "web":     {"web"},
    "msg":     {"msg"},
    "general": set(),  # 空集合 = 匹配所有工具
}


def filter_tools(tools: dict, permission: str, task: str,
                 state: str, msg: str) -> list[str]:
    """工具过滤：权限 → 任务匹配 → 专用优先 → 关键词触发。

    Args:
        tools: {name: {"tags": set, "description": str, ...}, ...}
        permission: "read" / "write" / "delete"
        task: "code" / "kb" / "web" / "msg" / "general"
        state: "chat" / "explore" / "execute"
        msg: 用户当前消息

    Returns:
        过滤后的工具名列表
    """
    exposed = {}

    # 1. 权限过滤：去掉不合权限的工具
    for name, info in tools.items():
        tags = info.get("tags", [])
        status = info.get("status", "active")
        if status != "active":
            continue

        from .permission_engine import check_tool_permission
        if check_tool_permission(tags, permission):
            exposed[name] = tags

    # 2. 任务匹配：工具标签 ∩ 任务标签（general 任务空集合自然跳过）
    match_tags = TASK_MATCH.get(task, set())
    if match_tags:
        exposed = {
            name: tags for name, tags in exposed.items()
            if any(t in match_tags for t in tags)
        }

    # 3. 专用优先：有专用工具时不给 universal
    has_specialized = any(
        "universal" not in tags and "always" in tags
        for tags in exposed.values()
    )
    if has_specialized and state != "execute":
        exposed = {
            name: tags for name, tags in exposed.items()
            if "universal" not in tags
        }

    # 4. 关键词触发：keyword 标签工具仅用户提及时暴露
    for name, tags in list(exposed.items()):
        if "keyword" in tags:
            if not _msg_mentions_tool(msg, name, tools):
                del exposed[name]

    # 5. 闲聊态裁剪：仅保留知识/网页/记忆/技能，不暴露文件读写和浏览器
    if state == "chat":
        CHAT_TOOLSETS = {
            "memory", "mcp-gbrain", "skills", "session_search",
            "web", "clarify", "kanban",
        }
        exposed = {
            name: tags for name, tags in exposed.items()
            if tools.get(name, {}).get("toolset") in CHAT_TOOLSETS
        }

    return sorted(exposed.keys())


# 中文关键词 → 工具名列表（keyword 工具的中文触发词）
CN_KEYWORD_MAP = {
    # 图片/图像
    "图片":  ["image_generate", "video_generate"],
    "画":    ["image_generate"],
    "图":    ["image_generate"],
    "生成":  ["image_generate", "video_generate"],
    "图像":  ["image_generate", "vision_analyze"],
    # 语音
    "语音":  ["text_to_speech"],
    "说话":  ["text_to_speech"],
    "朗读":  ["text_to_speech"],
    "念":    ["text_to_speech"],
    # 消息/通知
    "通知":  ["send_message", "discord"],
    "发送":  ["send_message", "discord"],
    "消息":  ["send_message", "discord"],
    "discord": ["discord", "discord_admin"],
    # 定时/计划
    "定时":  ["cronjob"],
    "计划":  ["cronjob"],
    "每天":  ["cronjob"],
    "定期":  ["cronjob"],
    # 委托/代理
    "委托":  ["delegate_task"],
    "代理":  ["delegate_task"],
    "派":    ["delegate_task"],
    # 音乐
    "音乐":  ["spotify_search", "spotify_playback"],
    "听歌":  ["spotify_search", "spotify_playback"],
    "播放":  ["spotify_playback"],
    # 智能家居
    "家居":  ["ha_get_state", "ha_list_entities", "ha_call_service"],
    "开关":  ["ha_call_service"],
    # 元宝/飞书
    "元宝":  ["yb_query_group_info", "yb_send_dm"],
    "飞书":  ["feishu_doc_read", "feishu_drive_list_comments"],
    # 电脑操作
    "桌面":  ["computer_use"],
    "鼠标":  ["computer_use"],
}


def _msg_mentions_tool(msg: str, tool_name: str, tools: dict) -> bool:
    """检查用户消息是否提到该工具的相关词。

    双向匹配：
    1. 从工具名/描述提取特征词 → 匹配用户消息（英文场景）
    2. 从用户消息提取特征词 → 匹配工具名/描述（中文场景）
    3. 工具名片段直接匹配用户消息（兜底）
    """
    info = tools.get(tool_name, {})
    desc = info.get("description", "")
    text = f"{tool_name} {desc}".lower()
    msg_lower = (msg or "").lower()

    if not msg_lower:
        return False

    # ── 方向0：中文关键词硬映射（优先，解决中英跨语言匹配）──
    for cn_kw, target_tools in CN_KEYWORD_MAP.items():
        if cn_kw in msg_lower and tool_name in target_tools:
            return True

    import re

    # ── 方向1：工具关键词 → 用户消息 ──
    tool_kw = set(
        w for w in re.findall(r'[a-z_]{3,}', text)
        if w not in ("the", "and", "for", "with", "from", "that", "this", "file",
                     "path", "name", "data", "text", "code", "list", "type",
                     "using", "will", "your", "into")
    )
    tool_kw.update(re.findall(r'[一-鿿]{1,4}', text))
    if any(kw in msg_lower for kw in tool_kw):
        return True

    # ── 方向2：用户消息关键词 → 工具名/描述 ──
    user_kw = set(re.findall(r'[一-鿿]{1,4}', msg_lower))
    user_kw.update(
        w for w in re.findall(r'[a-z_]{3,}', msg_lower)
        if w not in ("the", "and", "for", "with", "from", "that", "this",
                     "your", "are", "not", "can", "you", "what", "how")
    )
    if any(kw in text for kw in user_kw):
        return True

    # ── 方向3：工具名去前缀后匹配 ──
    clean_name = tool_name.lower()
    for prefix in ("mcp__", "mcp_", "gbrain_", "yb_", "ha_",
                   "homeassistant_", "feishu_drive_", "feishu_doc_",
                   "firecrawl_", "caveman_", "spotify_", "discord_",
                   "kanban_", "plugin_"):
        if clean_name.startswith(prefix):
            clean_name = clean_name[len(prefix):]
            break
    name_parts = set(re.split(r'[_\s]+', clean_name))
    name_parts.discard("")
    if any(part in msg_lower for part in name_parts):
        return True

    return False


def get_tool_category(tool_name: str, tools_cache: dict) -> str:
    """从工具的标签推断类别。兼容旧调用方。

    Returns:
        "read" | "write" | "terminal" | "search"
    """
    meta = tools_cache.get("tools", {}).get(tool_name, {})
    tags = meta.get("tags", [])

    if "delete" in tags:
        return "write"
    if "write" in tags:
        return "write"
    if "universal" in tags:
        return "terminal"
    if "read" in tags:
        return "read"
    return "search"
