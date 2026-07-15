"""V7 Runtime State — 精简数据类。

V6 的 20+ 字段缩减为 5 个核心字段。
"""

from dataclasses import dataclass


@dataclass
class RuntimeState:
    state: str = "chat"           # chat / explore / execute
    state_conf: float = 0.5        # 状态置信度
    state_source: str = "unknown"  # ml / keyword / fallback
    permission: str = "read"       # read / write / delete
    permission_conf: float = 0.5   # 权限置信度
    task: str = "general"          # code / kb / web / msg / general
    task_conf: float = 0.5         # 任务置信度
    turn_count: int = 0            # 当前轮数
    session_started_at: float = 0.0  # session 开始时间戳（time.time()）
