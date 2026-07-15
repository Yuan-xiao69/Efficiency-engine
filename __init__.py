"""Efficiency Engine V7 — 状态机驱动 + 工具去重 + 精准权限。

状态判断 → 权限映射 → 工具裁剪 → 注入 LLM。
注册 5 个 Hermes 生命周期钩子 + monkey-patch 工具注入点。
"""

import json
import logging
import threading
import re

from .state_machine import (
    judge_state, state_to_permission, judge_task,
    detect_delete_confirm, detect_delete_response,
)
from .recall_layer import filter_tools
from .prompt_builder import build_prompt
from .runtime_state import RuntimeState
from .tool_sync import ToolSync

logger = logging.getLogger(__name__)

# ============================================================
# 会话状态存储
# ============================================================

_sessions: dict[str, dict] = {}
_cache_ready = False
_tool_sync = ToolSync()

# 模块级：当前活跃工具集
_active_tools: set = set()


def _get_state(session_id: str = "") -> dict:
    if session_id not in _sessions:
        _sessions[session_id] = {}
    return _sessions[session_id]


def _get_active_tools():
    """供 Hermes system_prompt.py 调用，获取 V7 当前过滤后的工具集。"""
    return _active_tools


# ============================================================
# monkey-patch（壳不变，过滤逻辑换掉）
# ============================================================

_original_build_kwargs = None
_original_build_sp = None
_patch_lock = threading.RLock()


def apply_patch():
    """替换 AIAgent._build_api_kwargs 和 _build_system_prompt。"""
    global _original_build_kwargs, _original_build_sp
    try:
        from run_agent import AIAgent as Agent
    except ImportError:
        logger.error("[EE] monkey-patch 失败: 无法导入 AIAgent")
        return False

    current_kwargs = Agent._build_api_kwargs
    if not getattr(current_kwargs, '__ee_patched__', False):
        _original_build_kwargs = current_kwargs
        Agent._build_api_kwargs = _patched

    current_sp = Agent._build_system_prompt
    if not getattr(current_sp, '__ee_patched__', False):
        _original_build_sp = current_sp
        Agent._build_system_prompt = _patched_build_sp

    logger.info("[EE:patch] monkey-patch 成功 | tools=%s skills=%s",
                getattr(Agent._build_api_kwargs, '__ee_patched__', False),
                getattr(Agent._build_system_prompt, '__ee_patched__', False))
    return True


def verify_patch():
    """检查两个 patch 是否还在。"""
    try:
        from run_agent import AIAgent as Agent
    except ImportError:
        return False
    return (getattr(getattr(Agent, '_build_api_kwargs', None), '__ee_patched__', False) and
            getattr(getattr(Agent, '_build_system_prompt', None), '__ee_patched__', False))


def _patched(self, messages, **kwargs):
    """工具侧 monkey-patch：只暴露 state["_exposed_tools"] 中的工具。

    V6: allowed = category_match(name) or name in expand
    V7: allowed = name in state["_exposed_tools"]（更简单）
    """
    state = _sessions.get(getattr(self, 'session_id', ''), {})
    saved = self.tools
    exposed = set(state.get("_exposed_tools", []))

    if not exposed:
        return _original_build_kwargs(self, messages, **kwargs)

    with _patch_lock:
        self.tools = [t for t in saved
                      if t.get("function", {}).get("name") in exposed]
        try:
            return _original_build_kwargs(self, messages, **kwargs)
        finally:
            self.tools = saved

_patched.__ee_patched__ = True


def _patched_build_sp(self, *args, **kwargs):
    """技能侧 monkey-patch：用 V7 默认工具集过滤技能索引。

    系统提示词只构建一次，用默认读权限工具集。
    """
    global _active_tools, _cache_ready
    saved_valid = self.valid_tool_names

    try:
        if not _cache_ready:
            _tool_sync.full_sync()
            _cache_ready = True
        cache = _tool_sync.cache
        rt = RuntimeState()
        rt.state = "explore"
        rt.permission = "read"

        exposed = filter_tools(
            cache.get("tools", {}), rt.permission, "general", rt.state, ""
        )
        _active_tools = set(exposed)
        self.valid_tool_names = _active_tools
        return _original_build_sp(self, *args, **kwargs)
    except Exception:
        logger.exception("[EE] _patched_build_sp 失败，使用全量工具:")
        return _original_build_sp(self, *args, **kwargs)
    finally:
        self.valid_tool_names = saved_valid

_patched_build_sp.__ee_patched__ = True


# ============================================================
# 透明度报告 ?ee
# ============================================================

def _build_transparency_report(state: dict) -> dict:
    rt = state.get("_rt")
    tools = state.get("_exposed_tools") or []

    st = rt.state if rt else "?"
    perm = rt.permission if rt else "?"
    task = rt.task if rt else "general"

    perm_label = {"read": "只读", "write": "读写", "delete": "读写删"}.get(perm, perm)
    state_label = {"chat": "闲聊", "explore": "探索", "execute": "执行"}.get(st, st)

    return {"context": (
        f"[EE V7] 状态: {state_label} | 权限: {perm_label} | "
        f"任务: {task} | 工具: {len(tools)}个 | "
        f"来源: {rt.state_source if rt else '?'} | "
        f"置信度: {rt.state_conf:.0%}" if rt and hasattr(rt, 'state_conf') else ""
        f"轮数: {rt.turn_count if rt else 0}"
    )}


# ============================================================
# 钩子实现
# ============================================================

def on_pre_llm_call(session_id="", user_message="", **kw):
    state = _get_state(session_id)
    state["_session_id"] = session_id
    msg = user_message

    # ?ee 透明度报告
    _trigger = re.sub(r'\[Workspace[^\]]*\]', '', msg).strip()
    if _trigger in ("?", "?ee", "？", "？ee"):
        return _build_transparency_report(state)

    try:
        global _cache_ready
        if not _cache_ready:
            _tool_sync.full_sync()
            _cache_ready = True

        # 初始化 RuntimeState
        rt = state.get("_rt")
        if rt is None:
            rt = RuntimeState()
            state["_rt"] = rt
        rt.turn_count = rt.turn_count + 1

        # 1. 状态判断
        history = state.get("_history", [])
        prev = rt.state
        st, conf, source = judge_state(msg, history, prev)

        rt.state = st
        rt.state_conf = conf
        rt.state_source = source

        # 2. 状态 → 模型权限
        # 删除授权检查
        delete_granted = False
        if state.get("_delete_requested"):
            if detect_delete_confirm(msg):
                delete_granted = True
                state["_delete_requested"] = False

        perm = state_to_permission(st, delete_granted)
        rt.permission = perm
        rt.permission_conf = conf

        # 3. 任务判断
        task = judge_task([msg])
        rt.task = task
        rt.task_conf = 0.7  # 关键词匹配默认置信度

        # 4. 工具过滤
        cache = _tool_sync.cache
        exposed = filter_tools(
            cache.get("tools", {}), perm, task, st, msg,
        )

        # 5. 写入 state
        state["_exposed_tools"] = exposed
        state["_tools_used_this_round"] = []
        state["_last_user_msg"] = msg

        # 6. 更新全局活跃工具集
        global _active_tools
        _active_tools = set(exposed)

        # 7. 构建 prompt 注入
        prompt_text = build_prompt(rt, exposed)

        logger.info(
            "[EE:V7] state=%s perm=%s task=%s tools=%s/%s turn=%s source=%s",
            st, perm, task, len(exposed), exposed[:8],
            rt.turn_count, source,
        )
        return {"context": prompt_text}

    except Exception:
        logger.exception("[EE] on_pre_llm_call 崩溃:")
        return {}


def on_pre_tool_call(tool_name="", args=None, session_id="", **kw):
    try:
        return _on_pre_tool_impl(tool_name, args, session_id)
    except Exception:
        logger.exception("[EE] on_pre_tool_call 崩溃: tool=%s", tool_name)
        return None


def _on_pre_tool_impl(tool_name, args, session_id):
    state = _get_state(session_id)
    rt = state.get("_rt")
    if rt is None:
        return None

    state.setdefault("_tools_used_this_round", []).append(tool_name)

    # 从缓存获取工具标签
    cache = _tool_sync.cache
    tool_info = cache.get("tools", {}).get(tool_name, {})
    tool_tags = tool_info.get("tags", [])

    # 删权限拦截：模型无 delete 权限但调了 delete 工具 → block
    if "delete" in tool_tags and rt.permission != "delete":
        logger.warning("[EE:V7] 删权限拦截 | tool=%s perm=%s", tool_name, rt.permission)
        return {
            "action": "block",
            "message": "你没有删除权限。如需删除请先列出内容，等待用户确认。"
        }

    # 其余安全检查（C盘/rm -rf等）由 Hermes v0.15 原生 approval.py 处理
    # V7 不再做额外 permission 检查（monkey-patch 已过滤）

    return None  # 放行


def on_post_tool_call(tool_name="", args=None, result="",
                       session_id="", **kw):
    state = _get_state(session_id)
    rt = state.get("_rt")
    if rt is None:
        return

    # 输出压缩
    try:
        from .observation_processor import process_observation
        compressed = process_observation(tool_name, result or "")
        return compressed
    except Exception:
        logger.debug("[EE] observation_processor 失败，使用原始输出")
        return None


def on_post_llm_call(session_id="", assistant_response="", **kw):
    state = _get_state(session_id)
    rt = state.get("_rt")
    if rt is None:
        return

    # 检测 LLM 是否请求了删除确认
    if detect_delete_response(assistant_response or ""):
        state["_delete_requested"] = True
        logger.info("[EE:V7] 检测到删除请求确认")

    # 如果本轮用了删除工具 → 下轮自动收回删权限
    tools_used = state.get("_tools_used_this_round", [])
    for tool in tools_used:
        cache = _tool_sync.cache
        tool_info = cache.get("tools", {}).get(tool, {})
        if "delete" in tool_info.get("tags", []):
            state["_delete_requested"] = False
            logger.info("[EE:V7] 删除工具已使用，下轮收回删权限")
            break

    # 更新对话历史（用于状态机的上下文判断）
    history = state.setdefault("_history", [])
    history.append(state.get("_last_user_msg", ""))
    if len(history) > 10:
        history = history[-10:]
        state["_history"] = history

    # V7 精简日志
    exposed = state.get("_exposed_tools") or []
    record = {
        "turn": rt.turn_count,
        "state": rt.state,
        "perm": rt.permission,
        "task": rt.task,
        "tools_given": len(exposed),
        "tools_used": len(tools_used),
        "source": rt.state_source,
    }
    logger.info("[EE:V7:turn] %s", json.dumps(record, ensure_ascii=False))


# ============================================================
# 插件入口
# ============================================================

def register(ctx):
    logger.info("[EE:register] V7 开始注册")
    ctx.register_hook("pre_llm_call", on_pre_llm_call)
    ctx.register_hook("post_llm_call", on_post_llm_call)
    ctx.register_hook("pre_tool_call", on_pre_tool_call)

    def _on_session_start(session_id="", **kw):
        import time
        state = _get_state(session_id)
        state["_session_id"] = session_id
        state["_rt"] = RuntimeState()
        state["_rt"].session_started_at = time.time()
        state["_history"] = []
        state["_delete_requested"] = False

        try:
            global _active_tools, _cache_ready
            if not _cache_ready:
                _tool_sync.full_sync()
                _cache_ready = True
            cache = _tool_sync.cache
            rt = RuntimeState()
            rt.state = "explore"
            rt.permission = "read"
            exposed = filter_tools(
                cache.get("tools", {}), "read", "general", "explore", "",
            )
            _active_tools = set(exposed)
            if state.get("_rt") and state["_rt"].turn_count > 0:
                logger.info("[EE:V7:session] 恢复会话 | turn=%s tools=%s",
                           state["_rt"].turn_count, len(_active_tools))
        except Exception:
            logger.exception("[EE:V7:session] 崩溃:")

    def _on_post_tool(tool_name="", args=None, result="",
                       session_id="", **kw):
        return on_post_tool_call(
            tool_name=tool_name, args=args, result=result,
            session_id=session_id,
        )

    ctx.register_hook("on_session_start", _on_session_start)
    ctx.register_hook("post_tool_call", _on_post_tool)

    try:
        apply_patch()
    except Exception as e:
        logger.warning("[EE] monkey-patch 延迟注册: %s", e)

    logger.info("[EE:register] V7 注册完成 | hooks=5 monkey_patch=True")
