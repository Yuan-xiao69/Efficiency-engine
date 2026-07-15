"""V7 State Machine — 状态判断协调器 + 权限映射 + 任务判断。

状态判断: ML 主导 + 关键词辅助
权限映射: chat/explore → read, execute → write
任务判断: 简单关键词扫描
"""

import logging

logger = logging.getLogger(__name__)

STATES = ("chat", "explore", "execute")

STATE_KEYWORDS = {
    "chat":    ["聊", "说", "讲讲", "什么是", "你觉得", "讨论",
                "how to", "explain", "写一篇", "写作", "讲解"],
    "explore": ["看看", "分析", "查", "搜索", "定位", "找", "读",
                "inspect", "search", "find", "read", "为什么", "原因"],
    "execute": ["改", "修", "跑", "执行", "构建", "安装", "部署", "生成", "创建",
                "fix", "build", "run", "install", "新建", "重构", "添加", "保存"],
}

PRIORITY = ("execute", "explore", "chat")

TASK_KEYWORDS = {
    "code": ["改", "修", "代码", "函数", "bug", "构建", "部署",
             "fix", "build", "refactor", "patch", "重构"],
    "kb":   ["知识库", "记忆", "记下来", "存到", "brain", "memory", "笔记"],
    "web":  ["网上", "网页", "上网", "internet", "在线", "百度", "谷歌", "google"],
    "msg":  ["发送", "通知", "发给", "discord", "send", "推送"],
}

# 删权限触发关键词
DELETE_TRIGGER = ["删除", "删掉", "清除", "清理", "移除", "remove", "delete", "purge"]

# 删权限确认关键词
DELETE_CONFIRM = ["确认", "删吧", "可以", "删", "行", "yes", "ok", "confirm"]


def judge_state(msg: str, conversation: list[str],
                prev_state: str = "chat") -> tuple[str, float, str]:
    """状态判断：ML 主导 + 关键词辅助。

    Returns:
        (state, confidence, source)
    """
    if not conversation:
        context = msg
        is_first = True
    else:
        context = " ".join(conversation[-3:] + [msg])
        is_first = False

    # 1. 关键词快速匹配（确定性，毫秒级）—— 状态变化的核心灵敏度保障
    for state in PRIORITY:
        if any(kw in context for kw in STATE_KEYWORDS[state]):
            return (state, 0.85, "keyword")

    # 2. ML 语义兜底（关键词没命中时，才走 ML 做语义判断）
    try:
        from .ml_controller import infer_state
        ml_state, ml_conf = infer_state(conversation[-3:] + [msg])
        if ml_conf >= 0.7:
            return (ml_state, ml_conf, "ml")
    except Exception:
        ml_state, ml_conf = None, 0.0

    # 3. ML 有结果但不达阈值 → 降级采用
    if ml_state and ml_conf >= 0.4:
        return (ml_state, ml_conf, "ml_lowconf")

    # 4. 首轮消息兜底：默认闲聊
    if is_first:
        return ("chat", 0.5, "first_turn")

    # 5. 都拿不准 → 保持上一轮
    return (prev_state, 0.3, "fallback")


def state_to_permission(state: str, delete_granted: bool = False) -> str:
    """状态 → 模型权限。chat/explore = read, execute = write。"""
    if delete_granted:
        return "delete"
    return "write" if state == "execute" else "read"


def judge_task(conversation: list[str]) -> str:
    """从最近对话扫关键词，判断任务类型。"""
    context = " ".join(conversation[-2:])
    for task, keywords in TASK_KEYWORDS.items():
        if any(kw in context for kw in keywords):
            return task
    return "general"


def detect_delete_request(msg: str) -> bool:
    """检测用户是否请求了删除操作。"""
    return any(kw in (msg or "").lower() for kw in DELETE_TRIGGER)


# 确认前的否定词（"不行"≠"行"）
DELETE_NEGATION = ["不", "别", "没", "不要", "no", "not", "don", "cancel"]


def detect_delete_confirm(msg: str) -> bool:
    """检测用户是否确认了删除。排除否定式（"不行"≠"行"）。"""
    m = (msg or "").lower()
    for kw in DELETE_CONFIRM:
        idx = m.find(kw)
        if idx < 0:
            continue
        # 检查前面是否有否定词
        before = m[max(0, idx - 4):idx]
        if any(neg in before for neg in DELETE_NEGATION):
            continue
        return True
    return False


def detect_delete_response(assistant_response: str) -> bool:
    """检测 LLM 回复是否在请求用户确认删除。"""
    import re
    DELETE_CONFIRM_PATTERNS = [
        r"是否.*删", r"确认.*删", r"将要.*删", r"以下.*删",
        r"这些.*删", r"列出.*删", r"批量.*删",
    ]
    return any(re.search(p, assistant_response) for p in DELETE_CONFIRM_PATTERNS)
