"""V7 Prompt Builder — 精简注入 + 时间上下文。

注入: [当前状态] [模型权限] [可用工具: N个]
      + [时间/位置/节气/节日/天气/工作时长]（模块一）
"""

from .runtime_state import RuntimeState

PERM_LABEL = {
    "read": "只读",
    "write": "读写（不含删除）",
    "delete": "读写删",
}

STATE_LABEL = {
    "chat": "闲聊",
    "explore": "探索",
    "execute": "执行",
}


def build_prompt(state: RuntimeState, exposed_tools: list[str]) -> str:
    """构建 V7 注入文本。"""
    import logging
    logger = logging.getLogger(__name__)

    state_text = STATE_LABEL.get(state.state, state.state)
    perm_text = PERM_LABEL.get(state.permission, state.permission)

    lines = [
        f"[当前用户状态: {state_text}] [你的权限: {perm_text}] [可用工具: {len(exposed_tools)}个]",
    ]

    # ── 模块一：时间上下文注入 ──
    try:
        from .utils.time_context import get_time_context

        ctx = get_time_context(state.session_started_at or None)

        # 基础时间
        if ctx.get("base"):
            b = ctx["base"]
            lines.append(
                f"[当前时间: {b['date_str']} {b['weekday']} {b['time_str']}]"
            )

        # 位置信息
        if ctx.get("location"):
            loc = ctx["location"]
            parts = []
            if loc.get("city"):
                parts.append(loc["city"])
            if loc.get("country"):
                parts.append(loc["country"])
            if parts:
                lines.append(f"[位置: {', '.join(parts)}]")

        # 节气（仅东亚文化圈）
        if ctx.get("solar") and ctx["solar"].get("current_term"):
            s = ctx["solar"]
            parts = [f"节气: {s['current_term']['name']}"]
            if s.get("next_term"):
                n = s["next_term"]
                parts.append(
                    f"下一个: {n['name']}（{n['date']}，{n['days']}天后）"
                )
            lines.append("[" + " | ".join(parts) + "]")

        # 本地节日
        if ctx.get("holidays"):
            h_text = " | ".join(
                f"{h['name']}（{h['date']}，{h['days']}天后）"
                for h in ctx["holidays"]
            )
            lines.append(f"[最近节日: {h_text}]")

        # 天气
        if ctx.get("weather"):
            w = ctx["weather"]
            lines.append(
                f"[天气: {w['condition']} {w['temp_c']}°C | "
                f"湿度{w['humidity']}% | 风速{w['wind']}]"
            )

        # 工作时长
        if ctx.get("work") and ctx["work"].get("elapsed_minutes", 0) >= 1:
            w = ctx["work"]
            if w["should_remind"]:
                lines.append(
                    f"[本次工作已持续: {w['elapsed_text']} | 建议提醒用户适当休息]"
                )
            else:
                lines.append(f"[本次工作已持续: {w['elapsed_text']}]")

    except Exception:
        # 时间上下文获取失败，静默跳过，不影响核心功能
        pass

    logger.debug("[EE:prompt] turn=%s state=%s perm=%s tools=%s",
                state.turn_count, state.state, state.permission, len(exposed_tools))

    # 执行态提醒
    if state.state == "execute":
        lines.append(
            "请从可用工具中选择，有专用工具（read_file/search_files/write_file）"
            "不要用 terminal 替代。"
        )

    # 删除权限提醒
    if state.permission != "delete":
        lines.append(
            "你当前没有删除权限。如需删除请先列出待删内容，等待用户确认。"
        )

    return "\n".join(lines)
