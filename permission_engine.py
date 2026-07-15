"""V7 Permission Engine — 三层次分类（读⊂改⊂删）。

权限由状态直接映射，不做独立判断。
"""

import logging

logger = logging.getLogger(__name__)


def get_capability(tool_tags: set = None) -> str:
    """返回工具对应的权限级别。默认返回 'read'（最安全）。

    Args:
        tool_tags: 工具的标签集合，如 {"read", "file", "always"}

    Returns:
        "read" | "write" | "delete"
    """
    if tool_tags is None:
        return "read"
    if "delete" in tool_tags:
        return "delete"
    if "write" in tool_tags:
        return "write"
    return "read"


def check_tool_permission(tool_tags: set, current_permission: str) -> bool:
    """检查工具是否在当前权限下可用。

    权限包含关系: read ⊂ write ⊂ delete
    """
    tool_level = get_capability(tool_tags)

    LEVELS = {"read": 0, "write": 1, "delete": 2}
    return LEVELS.get(tool_level, 0) <= LEVELS.get(current_permission, 0)
