"""V6 World State — 世界状态感知 + 多任务追踪 + 意图历史窗口。

追踪当前任务阶段、仓库健康、用户目标。per-session 隔离。
支持多任务切换：先生中断 task A 做 task B，之后回到 task A 自动恢复状态。
"""

import logging
from dataclasses import dataclass, field
from uuid import uuid4

logger = logging.getLogger(__name__)


# ============================================================
# TaskContext — 多任务追踪
# ============================================================

@dataclass
class TaskContext:
    task_id: str              # 唯一标识
    goal: str                 # "debug_auth" / "write_memory" / "refactor_handler"
    phase: str = "idle"       # 当前阶段
    started_at: int = 0       # 开始轮数
    last_active_at: int = 0   # 最后活跃轮数
    is_complete: bool = False
    focus_file: str = ""      # 任务关联的焦点文件


@dataclass
class WorldState:
    current_task_id: str = ""
    tasks: dict = field(default_factory=dict)    # task_id → TaskContext
    phase: str = "idle"           # idle / analysis / implementation / verification
    repo_health: str = "stable"   # stable / unstable / broken
    user_goal: str = ""
    execution_risk: float = 0.0
    active_branch: str = ""
    turn_count: int = 0           # 当前会话轮数（由外部更新）

    # ---- 任务管理 ----

    def switch_task(self, new_goal: str, focus_file: str = "") -> str:
        """切换到新任务或返回已有任务。返回 task_id。"""
        # 检查是否已有同名且未完成的任务
        for tid, ctx in self.tasks.items():
            if ctx.goal == new_goal and not ctx.is_complete:
                self.current_task_id = tid
                ctx.last_active_at = self.turn_count
                logger.info("[EE:world] 切回任务 | task=%s goal=%s", tid, new_goal)
                return tid

        # 新建任务
        tid = f"task_{uuid4().hex[:8]}"
        self.tasks[tid] = TaskContext(
            task_id=tid, goal=new_goal, phase="idle",
            started_at=self.turn_count, last_active_at=self.turn_count,
            focus_file=focus_file,
        )
        self.current_task_id = tid
        logger.info("[EE:world] 新建任务 | task=%s goal=%s", tid, new_goal)
        return tid

    def complete_task(self, task_id: str = ""):
        """标记任务完成。"""
        tid = task_id or self.current_task_id
        if tid and tid in self.tasks:
            self.tasks[tid].is_complete = True
            logger.info("[EE:world] 任务完成 | task=%s goal=%s",
                       tid, self.tasks[tid].goal)

    def get_current_task(self) -> TaskContext | None:
        return self.tasks.get(self.current_task_id)

    def get_active_tasks(self) -> list[TaskContext]:
        return [t for t in self.tasks.values() if not t.is_complete]


# ============================================================
# IntentHistory — 意图历史窗口
# ============================================================

@dataclass
class IntentRecord:
    turn: int
    mode: str
    intents: dict   # {cap: score}
    tools_used: list[str]


class IntentHistory:
    """保留最近 N 轮的 ML 输出，辅助 phase 判断和趋势分析。"""

    def __init__(self, window: int = 5):
        self.window = window
        self.records: list[IntentRecord] = []

    def push(self, turn: int, mode: str, intents: dict, tools_used: list[str]):
        self.records.append(IntentRecord(
            turn=turn, mode=mode, intents=dict(intents),
            tools_used=list(tools_used),
        ))
        if len(self.records) > self.window:
            self.records.pop(0)

    def trend(self, cap: str) -> float:
        """某个能力在窗口内的上升/下降趋势。正值=上升。"""
        if len(self.records) < 2:
            return 0.0
        scores = [r.intents.get(cap, 0) for r in self.records]
        return scores[-1] - scores[0]

    def phase_from_history(self) -> str:
        """从历史窗口推断当前阶段。"""
        tools = [t for r in self.records for t in r.tools_used]
        if not tools:
            return "idle"
        if any(t in ("write_file", "patch") for t in tools):
            return "implementation"
        if any(t in ("terminal", "process", "ga_code_run") for t in tools):
            return "verification"
        if any(t in ("read_file", "search_files") for t in tools):
            return "analysis"
        return "idle"

    def dominant_mode(self) -> str:
        """窗口内出现最多的 mode。"""
        if not self.records:
            return "exploratory"
        modes = [r.mode for r in self.records]
        return max(set(modes), key=modes.count)

    def clear(self):
        self.records.clear()


# ============================================================
# 世界状态更新
# ============================================================

def update_world_state(world: WorldState, tools_used: list[str],
                       failure_streak: int = 0,
                       user_msg: str = "",
                       intent_history: IntentHistory = None):
    """从最近工具调用和状态更新世界状态。"""

    # 阶段推断：工具优先，其次意图历史
    if any(t in ("write_file", "patch") for t in tools_used):
        world.phase = "implementation"
    elif any(t in ("terminal", "process", "ga_code_run") for t in tools_used):
        world.phase = "verification"
    elif any(t in ("read_file", "search_files") for t in tools_used):
        if world.phase == "idle":
            world.phase = "analysis"
    elif intent_history is not None:
        hist_phase = intent_history.phase_from_history()
        if hist_phase != "idle":
            world.phase = hist_phase

    # 仓库健康
    if failure_streak >= 3:
        world.repo_health = "broken"
    elif failure_streak >= 1:
        world.repo_health = "unstable"
    else:
        world.repo_health = "stable"

    # 用户目标推断（关键词）
    goal_signals = {
        "fix": "bug_fix", "修": "bug_fix",
        "add": "add_feature", "加": "add_feature",
        "refactor": "refactor", "重构": "refactor",
        "deploy": "deploy", "部署": "deploy",
    }
    m = (user_msg or "").lower()
    for sig, goal in goal_signals.items():
        if sig in m:
            world.user_goal = goal
            # 同时更新当前任务的目标
            current = world.get_current_task()
            if current and current.goal != goal:
                world.switch_task(goal)
            elif not current:
                world.switch_task(goal)

    # 更新当前任务的 phase
    current = world.get_current_task()
    if current and world.phase != "idle":
        current.phase = world.phase


# ============================================================
# 任务切回信号检测
# ============================================================

def detect_task_resume(msg: str, world: WorldState) -> str | None:
    """检测消息是否意图切回之前的某个任务。返回 task_id 或 None。"""
    m = (msg or "").lower()
    for tid, ctx in world.tasks.items():
        if ctx.is_complete:
            continue
        if tid == world.current_task_id:
            continue
        # 关键词匹配任务目标
        goal_kw = ctx.goal.replace("_", " ")
        if any(kw in m for kw in goal_kw.split()):
            return tid
    return None
