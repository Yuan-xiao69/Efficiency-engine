"""V5 Observation Processor — 工具输出压缩 + 去重。

策略分工具类型：
  read_file  → 去注释空行 + 重复读降级(结构→摘要)
  terminal   → caveman 缩写 + 错误提取 + 尾部保留
  search_files → 命中行去重，最多 50 行
  其他工具   → 超过阈值自动截断
"""

import re

MAX_OBSERVATION_CHARS = 2000
TAIL_LINES = 5
ERROR_KEYWORDS = {"error", "fail", "exception", "traceback",
                  "错误", "失败", "异常"}

EMPTY_RESULT_PATTERNS = {
    "", "no results", "0 results", "not found", "empty",
    "无结果", "未找到",
}

# ── caveman 压缩表（嵌入式，零外部依赖）─────────────────────

_ABBREVS = {
    "because": "b/c", "with": "w/", "without": "w/o",
    "between": "btw", "before": "b4", "your": "ur",
    "you": "u", "are": "r", "please": "pls",
    "thanks": "thx", "people": "ppl", "number": "#",
    "and": "&", "or": "/", "information": "info",
    "function": "fn", "return": "ret", "argument": "arg",
    "parameter": "param", "variable": "var", "string": "str",
    "integer": "int", "dictionary": "dict", "implementation": "impl",
    "configuration": "cfg", "document": "doc", "directory": "dir",
    "message": "msg", "error": "err", "exception": "exc",
    "probably": "prob", "something": "sth",
}

_STOP_WORDS = {"the", "a", "an", "is", "was", "were", "been",
               "has", "have", "had", "do", "does", "did",
               "will", "would", "shall", "should", "may", "might",
               "can", "could", "must", "this", "that", "these", "those"}


def _caveman_compress(text: str, level: int = 1) -> str:
    """caveman 风格压缩。level=1 缩写，level=2 去停用词。"""
    if level >= 1:
        for full, abbr in _ABBREVS.items():
            text = re.sub(rf"\b{full}\b", abbr, text, flags=re.IGNORECASE)
    if level >= 2:
        words = text.split()
        text = " ".join(
            w for w in words
            if re.sub(r"[^a-zA-Z0-9]", "", w).lower() not in _STOP_WORDS
        )
    return re.sub(r"\s{2,}", " ", text).strip()


# ── 代码精简 ─────────────────────────────────────────────

_COMMENT_RE = re.compile(
    r'^\s*(#|//|/\*|\*|/\*\*).*$', re.MULTILINE)
_BLANK_RE = re.compile(r'\n\s*\n')
_DOCSTRING_RE = re.compile(r'""".*?"""|\'\'\'.*?\'\'\'', re.DOTALL)

# 提取结构：函数/类/方法签名
_STRUCT_RE = re.compile(
    r'^\s*(?:def |class |async def |function |func |export |import |from )'
    r'[^\n]*', re.MULTILINE)


def _strip_code(text: str) -> str:
    """去注释、去空行、去 docstring，保留代码主体。"""
    text = _DOCSTRING_RE.sub('', text)
    lines = text.split("\n")
    stripped = [l for l in lines
                if l.strip() and not re.match(r'^\s*(#|//|/\*)', l)]
    return "\n".join(stripped)


def _extract_structure(text: str) -> str:
    """只提取代码结构（导入、类、函数签名）。"""
    matches = _STRUCT_RE.findall(text)
    if not matches:
        return "(无结构信息)"
    return "\n".join(m for m in matches if m.strip())


# ── 主入口 ───────────────────────────────────────────────

def process_observation(tool_name: str, result: str,
                        file_path: str = None,
                        read_count: int = 1) -> str:
    """压缩工具输出。

    Args:
        tool_name: 工具名
        result: 原始输出
        file_path: 文件路径（read_file 去重用）
        read_count: 同一文件本轮第几次读（1=首次, 2-3=增量, 4+=摘要）
    """
    if not result:
        return "(无输出)"

    lines = result.split("\n")

    # ── read_file: 去注释空行 + 去重降级 ──
    if tool_name in ("read_file",):
        stripped = _strip_code(result)

        # 第四遍以上重读：只给结构
        if read_count >= 4:
            sig = _extract_structure(stripped)
            return (f"[已读 {read_count} 次，仅结构]\n"
                    f"文件: {file_path or '(未知)'}\n{sig}")

        # 第二三遍：结构 + 精简内容
        if read_count >= 2:
            sig = _extract_structure(stripped)
            compressed = (f"[重读 {read_count} 次]\n"
                          f"--- 结构 ---\n{sig}\n"
                          f"--- 内容 ---\n{stripped}")
            # 如果压缩后比去注释版还大，退回去注释版
            if len(compressed) >= len(stripped):
                return f"[重读 {read_count} 次]\n{stripped}"
            return compressed

        # 首次读：去注释空行
        if len(stripped) < len(result) * 0.95:
            return f"[去注释空行 | {len(stripped)}/{len(result)} 字符]\n{stripped}"
        return result

    # ── terminal/process: caveman 压缩 + 错误提取 ──
    if tool_name in ("terminal", "process"):
        if len(result) <= MAX_OBSERVATION_CHARS:
            return result

        head = result[:500]
        tail = "\n".join(lines[-TAIL_LINES:])
        error_lines = [l for l in lines
                       if any(kw in l.lower() for kw in ERROR_KEYWORDS)]

        parts = [head]
        mid = []
        if error_lines:
            mid.append("--- 错误摘要 ---")
            mid.append("\n".join(error_lines[:10]))
        # caveman level=1 压缩中间部分
        if len(lines) > 100:
            mid_sample = "\n".join(lines[50:150])
            compressed_mid = _caveman_compress(mid_sample, level=1)
            mid.append(f"\n... (省略 {len(lines)-200} 行, caveman 压缩) ...")
        parts.extend(mid)
        parts.append("--- 末尾输出 ---")
        parts.append(tail)

        compressed = "\n".join(parts)
        return compressed if len(compressed) < len(result) \
            else result[:MAX_OBSERVATION_CHARS] + "\n...(已截断)"

    # ── search_files: 命中行，最多 50 行，去重 ──
    if tool_name in ("search_files",):
        seen = set()
        matches = []
        for l in lines:
            l = l.strip()
            if not l or ":" not in l:
                continue
            # 去重：相同文件名:行号 只保留一次
            key = l.split(":", 2)[:2]
            key = tuple(key)
            if key not in seen:
                seen.add(key)
                matches.append(l)
        return "\n".join(matches[:50])

    # ── 其他工具：超阈值硬截断 ──
    if len(result) > MAX_OBSERVATION_CHARS * 2:
        return result[:MAX_OBSERVATION_CHARS] + f"\n...(已截断 {MAX_OBSERVATION_CHARS}/{len(result)} 字符)"

    return result


# ── 辅助函数 ─────────────────────────────────────────────

def _is_empty_result(result: str) -> bool:
    if result is None:
        return True
    text = result.strip().lower()
    if not text:
        return True
    return any(pat in text for pat in EMPTY_RESULT_PATTERNS)


def _is_test_failure(result: str) -> bool:
    text = (result or "").lower()
    return any(pat in text for pat in {
        "test failed", "assertionerror", "pytest", "failed",
        "tests failed", "测试失败",
    })


def _is_compile_error(result: str) -> bool:
    text = (result or "").lower()
    return any(pat in text for pat in {
        "syntaxerror", "compile error", "build failed",
        "compilation failed", "ts2304", "cannot find module", "编译失败",
    })
