
# Efficiency Engine V7

**Hermes Agent 智能效率引擎** — 状态机驱动的多维度工具路由与安全中间件。

在 LLM 与工具系统之间充当"路由器 + 防火墙 + 上下文增强器"，通过状态感知动态裁剪工具集，在保证安全的前提下让模型只看到当前任务真正需要的工具。

---

## 架构总览

```mermaid
graph TB
    subgraph "Hermes Agent 主循环"
        USER[用户消息]
        LLM[LLM 推理]
        TOOL[工具执行]
    end

    subgraph "Efficiency Engine 核心"
        HOOK_PRE["on_pre_llm_call<br/>━━━━━━━━━━<br/>状态判断 · 工具过滤 · 上下文注入"]
        HOOK_POST["on_post_llm_call<br/>━━━━━━━━━━<br/>删除确认 · 历史管理"]
        HOOK_PRETOOL["on_pre_tool_call<br/>━━━━━━━━━━<br/>安全拦截"]
        HOOK_POSTTOOL["on_post_tool_call<br/>━━━━━━━━━━<br/>输出压缩"]
        MONKEY["monkey-patch<br/>_build_api_kwargs<br/>━━━━━━━━━━<br/>动态替换工具集"]
    end

    subgraph "决策层"
        SM[state_machine<br/>状态判断 · 权限映射 · 任务分类]
        RL[recall_layer<br/>四层工具过滤]
        PB[prompt_builder<br/>上下文构建]
        OP[observation_processor<br/>输出压缩]
    end

    subgraph "数据层"
        TS[tool_sync<br/>工具同步 · 自动标签]
        ML[ml_controller<br/>BGE-small-zh · 语义推理]
        PE[permission_engine<br/>权限检查]
        WS[world_state<br/>多任务追踪]
    end

    subgraph "感知层"
        TC[time_context<br/>时间 · 位置 · 天气 · 节气 · 节日]
        LOC[location<br/>多来源定位]
        WEA[weather<br/>天气 API]
        HOL[holidays<br/>节日 · 节气]
    end

    USER --> HOOK_PRE
    HOOK_PRE --> SM
    SM --> ML
    SM --> PE
    HOOK_PRE --> RL
    RL --> PE
    HOOK_PRE --> PB
    PB --> TC
    TC --> LOC
    TC --> WEA
    TC --> HOL
    HOOK_PRE --> MONKEY
    MONKEY --> LLM
    LLM --> HOOK_PRETOOL
    HOOK_PRETOOL --> TOOL
    TOOL --> HOOK_POSTTOOL
    HOOK_POSTTOOL --> OP
    HOOK_POSTTOOL --> HOOK_POST
    HOOK_POST --> USER
```

---

## 核心工作流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant EE as Efficiency Engine
    participant SM as State Machine
    participant RL as Recall Layer
    participant PB as Prompt Builder
    participant LLM as LLM
    participant TL as 工具层

    U->>EE: 发送消息
    EE->>EE: ① 工具同步检查 (ToolSync)
    EE->>SM: ② 状态判断
    SM->>SM: 关键词匹配 (优先)
    SM->>SM: ML 语义推理 (兜底)
    SM-->>EE: state + permission + task
    EE->>RL: ③ 工具过滤
    RL->>RL: 权限过滤 → 任务匹配 → 专用优先 → 关键词触发 → 闲聊裁剪
    RL-->>EE: 暴露工具列表
    EE->>PB: ④ 构建上下文
    PB->>PB: 时间/位置/天气/节气/节日
    PB-->>EE: 注入 prompt
    EE->>LLM: ⑤ 替换工具集 + 注入上下文
    LLM->>EE: 生成回复 (含工具调用)
    EE->>EE: ⑥ 安全拦截
    EE->>TL: ⑦ 执行工具
    TL->>EE: 工具输出
    EE->>EE: ⑧ 输出压缩
    EE->>EE: ⑨ 删除确认检测
    EE->>U: 返回结果
```

---

## 三层权限体系

```
       ┌──────────────────────────────┐
       │         delete               │
       │   ┌──────────────────────┐   │
       │   │       write          │   │
       │   │   ┌──────────────┐   │   │
       │   │   │    read      │   │   │
       │   │   │              │   │   │
       │   │   └──────────────┘   │   │
       │   └──────────────────────┘   │
       └──────────────────────────────┘
```

| 权限 | 能力 | 触发场景 |
|:--:|------|------|
| `read` | 只读 | 闲聊、探索、信息查询 |
| `write` | 读写 | 编码、修改、构建 |
| `delete` | 读写删 | 显式授权删除操作 |

---

## 三种状态模式

| 状态 | 含义 | 典型触发词 | 工具暴露 |
|:--:|------|------|:--:|
| 💬 **chat** | 闲聊对话 | 聊、说、什么是、你觉得 | 知识/网页/记忆/技能 |
| 🔍 **explore** | 探索分析 | 看看、分析、搜索、找 | 读文件/搜索/知识库 |
| ⚡ **execute** | 执行操作 | 改、修、执行、构建 | 全量工具 (含写/终端) |

---

## 四层工具过滤

```mermaid
flowchart LR
    ALL[全部工具<br/>200+] --> L1{① 权限过滤}
    L1 -->|"read ⊂ write ⊂ delete"| L1R[~150]
    L1R --> L2{② 任务匹配}
    L2 -->|"code/kb/web/msg/general"| L2R[~60]
    L2R --> L3{③ 专用优先}
    L3 -->|"有专用工具 → 隐藏通用工具"| L3R[~30]
    L3R --> L4{④ 关键词触发}
    L4 -->|"用户提及 → 才暴露"| L4R[~25]
    L4R --> L5{⑤ 闲聊裁剪}
    L5 -->|"chat 态 → 仅知识/网页/记忆"| FINAL[最终暴露<br/>10~30 个]
```

---

## 输出压缩策略

| 工具 | 首次 | 第 2-3 次 | 第 4 次+ |
|------|------|------|------|
| `read_file` | 去注释空行 | 结构+精简 | 仅结构签名 |
| `terminal` | 缩写+错误提取+尾部 | 同左 | 同左 |
| `search_files` | 去重截断 (≤50行) | 同左 | 同左 |
| 其他 | >4000字符硬截断 | 同左 | 同左 |

---

## 上下文注入

引擎自动向 LLM 系统提示词注入以下感知信息：

```
[状态: execute] [权限: write] [工具: 28/234]
[2026年7月15日 周三] [下午 14:30]
[位置: 深圳, 广东, 中国]
[小暑 · 第9天] [最近节日: 端午节]
[天气: 多云 32°C]
[已连续工作 3.5h · 建议休息]
```

---

## 模块清单

| 模块 | 文件 | 职责 |
|------|------|------|
| **入口** | `__init__.py` | 插件注册、钩子实现、monkey-patch、会话管理 |
| **状态机** | `state_machine.py` | 状态判断、权限映射、任务分类、删除检测 |
| **召回层** | `recall_layer.py` | 四层工具过滤核心 |
| **权限引擎** | `permission_engine.py` | 三层权限检查 |
| **提示构建** | `prompt_builder.py` | 上下文注入文本构建 |
| **工具同步** | `tool_sync.py` | 工具注册表同步、自动标签、去重 |
| **ML 控制器** | `ml_controller.py` | BGE-small-zh 语义状态推理 |
| **观察处理** | `observation_processor.py` | 工具输出压缩与去重 |
| **世界状态** | `world_state.py` | 多任务追踪、意图历史 |
| **运行时** | `runtime_state.py` | RuntimeState 数据结构 |
| **感知层** | `utils/` | 时间、定位、天气、节日、节气 |

---

## 配置

编辑 `mode_strategies.yaml` 可自定义三种模式下的 LLM 行为策略提示词。

编辑 `plugin.yaml` 可调整引擎基础参数。

---

## 模型

引擎使用 **BGE-small-zh** 做语义级状态推理。模型文件需单独下载放到 `ml_model/bge_small_zh/`：

- `model.safetensors` (92MB)
- `pytorch_model.bin` (92MB)
- 其余配置文件（已内置在 `ml_model/bge_small_zh/` 中）

> 分类头 `heads.pt` 需训练后放入 `ml_model/heads/`。
