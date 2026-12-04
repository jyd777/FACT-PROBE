"""
新增原子计算器函数注册表（支持动态更新）

记录由 Agent2B 生成且通过沙盒验证的新增函数：
  - 函数名称
  - 函数功能
  - 输入参数（各自的意义）
  - 返回值（类型与意义）
  - 调用方式

新增函数代码存放在 new/ 目录下的 <函数名>.py 文件中，
注册信息存放在 new_registry.json，便于运行时动态加载与持久化更新。

与 origin_registry.py 格式保持一致，供 prompt 填充与后续 QA 复用。
"""

from __future__ import annotations

import argparse
from tool.atomic_io import atomic_replace
import json
import os
from datetime import datetime
import re
import sys
import threading
import functools
from uuid import uuid4
from typing import Any, Dict, List

_NEW_DIR = os.path.dirname(os.path.abspath(__file__))
_REGISTRY_JSON = os.path.join(_NEW_DIR, "new_registry.json")

_REGISTRY_LOCK = threading.RLock()

def _synchronized(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        with _REGISTRY_LOCK:
            return fn(*args, **kwargs)
    return wrapped

@_synchronized
def configure_directory(directory):
    global _NEW_DIR, _REGISTRY_JSON, NEW_FUNCTIONS
    _NEW_DIR = os.path.abspath(directory)
    _REGISTRY_JSON = os.path.join(_NEW_DIR, "new_registry.json")
    NEW_FUNCTIONS = _load_registry()



@_synchronized
def _load_registry() -> Dict[str, Dict[str, Any]]:
    """从 new_registry.json 加载注册表；文件不存在或为空时返回空 dict。"""
    if not os.path.isfile(_REGISTRY_JSON):
        return {}
    try:
        with open(_REGISTRY_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@_synchronized
def _save_registry(registry: Dict[str, Dict[str, Any]]) -> None:
    """将注册表写回 new_registry.json。"""
    temp = _REGISTRY_JSON + "." + uuid4().hex + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(registry, f, ensure_ascii=False, indent=2)
    atomic_replace(temp, _REGISTRY_JSON)


# 运行时从 JSON 加载，支持动态更新
NEW_FUNCTIONS = _load_registry()


def get_new_functions() -> Dict[str, Dict[str, Any]]:
    """返回当前新增函数注册表（每次调用时从磁盘重新加载，保证拿到最新）。"""
    return _load_registry()


@_synchronized
def increment_reuse_counts(reuse_counts: Dict[str, int]) -> Dict[str, Dict[str, Any]]:
    """
    按本次运行的复用计数，更新注册表中的累计复用次数。

    Args:
        reuse_counts: {函数名: 本次复用次数}，仅处理次数 > 0 的项

    Returns:
        更新后的完整注册表
    """
    if not reuse_counts:
        return _load_registry()

    registry = _load_registry()
    now = datetime.now().isoformat(timespec="seconds")
    changed = False
    for name, cnt in reuse_counts.items():
        if not isinstance(cnt, int) or cnt <= 0:
            continue
        info = registry.get(name)
        if not isinstance(info, dict):
            continue
        base = info.get("复用次数", 0)
        try:
            base_i = int(base)
        except Exception:
            base_i = 0
        info["复用次数"] = base_i + cnt
        info["最近复用时间"] = now
        changed = True

    if changed:
        _save_registry(registry)
        globals()["NEW_FUNCTIONS"] = registry
    return registry


@_synchronized
def register_new_function(entry: Dict[str, Any], code: str) -> None:
    """
    将已验证的新增函数注册到 new 目录并更新注册表。

    - 在 new/<函数名>.py 写入函数代码
    - 在 new_registry.json 中追加/更新该函数的元数据

    Args:
        entry: 与 origin_registry 同结构的单条注册信息，需包含
               函数名, 功能, 输入参数(dict), 返回值(dict), 调用方式
        code: 该函数的完整 Python 源码（含 def 与 docstring）
    """
    name = entry.get("函数名") or entry.get("name")
    if not name or not isinstance(name, str):
        raise ValueError("register_new_function 需要有效的 函数名")
    name = name.strip()
    # 规范为合法模块名：仅保留字母数字下划线
    safe_name = "".join(c if c.isalnum() or c == "_" else "_" for c in name)

    # 写入 new/<函数名>.py
    py_path = os.path.join(_NEW_DIR, f"{safe_name}.py")
    temp_path = py_path + "." + uuid4().hex + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        f.write(code.strip())
        if not code.endswith("\n"):
            f.write("\n")

    atomic_replace(temp_path, py_path)

    # 更新内存与 JSON
    registry = _load_registry()
    registry[name] = dict(entry)
    _save_registry(registry)
    # 更新当前模块的 NEW_FUNCTIONS，便于当前进程后续使用
    globals()["NEW_FUNCTIONS"] = registry


def build_registry_entry_from_verified(verified: Dict[str, Any]) -> Dict[str, Any]:
    """
    从 pipeline 的 verified_func（沙盒验证通过项）构建与 origin_registry 同结构的注册条目。

    Args:
        verified: 至少包含 函数名, 类型, 输入参数(list), 输出类型

    Returns:
        包含 函数名, 功能, 输入参数(dict), 返回值(dict), 调用方式 的 dict
    """
    name = verified.get("函数名", "unknown")
    params = verified.get("输入参数") or []
    input_params: Dict[str, Any] = {}

    # 兼容两种格式：
    # 1) 旧格式：verified["输入参数"] = ["a", "b"]（只给参数名）
    # 2) 新格式：verified["输入参数"] = [{"名称": "a", "类型": "float"}, ...]
    if isinstance(params, list):
        for p in params:
            if isinstance(p, str):
                # 仅参数名：类型未知，用参数名兜底
                input_params[p] = p
            elif isinstance(p, dict):
                pname = p.get("名称")
                ptype = p.get("类型")
                if pname and isinstance(pname, str):
                    input_params[pname] = ptype if isinstance(ptype, str) else pname
    elif isinstance(params, dict):
        # 已是 dict：{param_name: param_type_or_desc}
        input_params = dict(params)

    def _extract_doc_first_line(fn_name: str, code: str) -> str:
        """
        从函数代码中提取“函数定义后紧跟的 docstring 第一行”（去掉空行后返回）。
        """
        if not fn_name or not isinstance(code, str) or not code.strip():
            return ""
        # 尽量匹配：函数定义后紧跟 docstring（多行；非贪婪）
        pattern = (
            rf"def\s+{re.escape(fn_name)}\s*\([^)]*\)\s*:\s*\"\"\"(.*?)\"\"\""
        )
        m = re.search(pattern, code, flags=re.DOTALL)
        if not m:
            return ""
        doc = (m.group(1) or "").strip()
        if not doc:
            return ""
        # 取第一条非空行
        for line in doc.splitlines():
            s = line.strip()
            if s:
                return s
        return ""

    ret_type = verified.get("输出类型", "unknown")
    if isinstance(ret_type, str):
        ret = {"类型": ret_type}
    elif isinstance(ret_type, dict):
        ret = {"类型": ret_type.get("类型", "unknown")}
    else:
        ret = {"类型": "unknown"}

    name_code = verified.get("函数名") or verified.get("name") or name
    code = verified.get("代码") or ""
    extracted_func = _extract_doc_first_line(str(name_code), code)
    feature = extracted_func or verified.get("功能") or verified.get("类型", "")

    call_params = ", ".join(input_params.keys())
    return {
        "函数名": name,
        "功能": feature,
        "输入参数": input_params,
        "返回值": ret,
        "调用方式": f"calc.{name}({call_params})",
    }


@_synchronized
def get_new_function_codes() -> List[str]:
    """
    从 new/ 目录下已注册的函数文件中读取代码，供沙盒注入使用。
    仅读取 new_registry.json 中已注册函数对应的 .py 文件。
    """
    registry = _load_registry()
    codes: List[str] = []
    for name in registry:
        safe_name = "".join(c if c.isalnum() or c == "_" else "_" for c in name)
        py_path = os.path.join(_NEW_DIR, f"{safe_name}.py")
        if os.path.isfile(py_path):
            try:
                with open(py_path, "r", encoding="utf-8") as f:
                    codes.append(f.read().strip())
            except Exception:
                continue
    return codes


def _call_way(info: Dict[str, Any], name: str) -> str:
    """返回统一带 calc. 前缀的调用方式。"""
    way = info.get("调用方式", "")
    if way.startswith("calc."):
        return way
    params = ", ".join((info.get("输入参数") or {}).keys())
    return f"calc.{name}({params})"


def format_for_agent2a() -> str:
    """
    将新增函数注册表格式化为 Agent2A prompt 中的 {available_atomic_capabilities} 片段。
    与 origin_registry.format_for_agent2a 格式一致（紧凑的一行一条），调用方式统一为 calc.函数名()。
    """
    registry = get_new_functions()
    if not registry:
        return ""
    lines = []
    for name, info in registry.items():
        params = ", ".join(
            f"{p}: {desc}" for p, desc in (info.get("输入参数") or {}).items()
        )
        ret = info.get("返回值") or {}
        call_way = _call_way(info, name)
        lines.append(
            f"- {call_way}  // {info.get('功能', '')}  "
            f"输入: ({params})  "
            f"返回: {ret.get('类型', '')}"
        )
    return "\n".join(lines)


def format_for_agent2a_topk(
    filter_text: str,
    top_k: int = 5,
    *,
    min_score: int = 1,
) -> str:
    """
    将新增函数注册表按与 filter_text 的相关性筛选 Top-K 后，格式化为 Agent2A prompt 片段。

    目的：在 enable_function_reuse 下避免把整个 new_registry.json 全量塞进 prompt 导致 token 过大。
    """
    registry = get_new_functions()
    if not registry:
        return ""
    if not filter_text or not isinstance(filter_text, str):
        return format_for_agent2a()

    def _tokenize(s: str) -> List[str]:
        """
        轻量分词（与本仓库一致）：英文/数字/下划线词 + 单个中文字符。
        用于喂给 BM25 库（rank-bm25）。
        """
        if not s:
            return []
        words = re.findall(r"[A-Za-z0-9_]+", s)
        zh = re.findall(r"[\u4e00-\u9fff]", s)
        return [w.lower() for w in words] + zh

    # --- 正统 BM25：直接调用库 rank-bm25 ---
    try:
        from rank_bm25 import BM25Okapi  # type: ignore
    except Exception:
        # 若环境未安装 rank-bm25，则回退到全量（避免运行时报错）
        return format_for_agent2a()

    query_tokens = _tokenize(filter_text)
    if not query_tokens:
        return ""

    docs: List[Dict[str, Any]] = []
    corpus: List[List[str]] = []
    for name, info in registry.items():
        if not isinstance(info, dict):
            continue
        feature = str(info.get("功能") or "")
        blob = f"{name}\n{feature}"
        tokens = _tokenize(blob)
        if not tokens:
            continue
        docs.append({"name": name, "info": info})
        corpus.append(tokens)

    if not corpus:
        return ""

    bm25 = BM25Okapi(corpus)
    scores = bm25.get_scores(query_tokens)

    scored = []
    for idx, s in enumerate(scores):
        name = docs[idx]["name"]
        info = docs[idx]["info"]
        score = float(s)
        # 强匹配：函数名直接出现在问题里（额外加分）
        if isinstance(name, str) and name and name in filter_text:
            score += 2.0
        if score >= float(min_score):
            scored.append((score, name, info))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen = scored[: max(0, int(top_k))]
    if not chosen:
        return ""

    lines = []
    for _, name, info in chosen:
        # 更紧凑：不再输出长描述，只输出 param:type
        params = ", ".join(
            f"{p}: {t}" for p, t in (info.get("输入参数") or {}).items()
        )
        ret = info.get("返回值") or {}
        call_way = _call_way(info, name)
        lines.append(
            f"- {call_way}  // {info.get('功能', '')}  "
            f"输入: ({params})  "
            f"返回: {ret.get('类型', '')}"
        )
    return "\n".join(lines)


def select_topk_new_function_names(
    filter_text: str,
    top_k: int = 5,
    *,
    min_score: int = 1,
) -> List[str]:
    """
    返回与 filter_text 最相关的 Top-K 新增函数名（BM25）。

    - 与 format_for_agent2a_topk 使用同一套分词/打分逻辑
    - 用于 pipeline 记录 bm25 命中函数名到 blackboard，做可追溯性分析
    """
    registry = get_new_functions()
    if not registry or not isinstance(registry, dict):
        return []
    if not filter_text or not isinstance(filter_text, str):
        return []

    def _tokenize(s: str) -> List[str]:
        if not s:
            return []
        words = re.findall(r"[A-Za-z0-9_]+", s)
        zh = re.findall(r"[\u4e00-\u9fff]", s)
        return [w.lower() for w in words] + zh

    try:
        from rank_bm25 import BM25Okapi  # type: ignore
    except Exception:
        # 环境缺库时返回空，避免误导
        return []

    query_tokens = _tokenize(filter_text)
    if not query_tokens:
        return []

    docs: List[str] = []
    corpus: List[List[str]] = []
    for name, info in registry.items():
        if not isinstance(name, str) or not name:
            continue
        if not isinstance(info, dict):
            continue
        feature = str(info.get("功能") or "")
        blob = f"{name}\n{feature}"
        tokens = _tokenize(blob)
        if not tokens:
            continue
        docs.append(name)
        corpus.append(tokens)

    if not corpus:
        return []

    bm25 = BM25Okapi(corpus)
    scores = bm25.get_scores(query_tokens)

    scored: List[tuple] = []
    for idx, s in enumerate(scores):
        name = docs[idx]
        score = float(s)
        if name in filter_text:
            score += 2.0
        if score >= float(min_score):
            scored.append((score, name))

    scored.sort(key=lambda x: (-x[0], x[1]))
    names = [name for _, name in scored[: max(0, int(top_k))]]
    return list(dict.fromkeys(names))


def format_for_agent2b() -> str:
    """
    将新增函数注册表格式化为 Agent2B prompt 中的 {atomic_library_doc} 片段。
    与 origin_registry.format_for_agent2b 格式一致。
    """
    registry = get_new_functions()
    if not registry:
        return ""
    lines = ["## 新增原子函数（new，已通过验证可复用）", ""]
    for name, info in registry.items():
        call_way = _call_way(info, name)
        lines.append(f"### {name}")
        lines.append(f"  功能: {info.get('功能', '')}")
        lines.append(f"  调用: {call_way}")
        lines.append("  输入参数:")
        for p, desc in (info.get("输入参数") or {}).items():
            lines.append(f"    - {p}: {desc}")
        ret = info.get("返回值") or {}
        lines.append(f"  返回值: {ret.get('类型', '')}")
        lines.append("")
    return "\n".join(lines)


def format_for_agent3_subset(function_names: List[str]) -> str:
    """
    给 Agent3（修复器）提供“精简版”新增原子函数说明：
    只输出 function_names 中出现、且已在 new_registry.json 注册的函数。
    目的：避免把整个 new registry（可能很长）塞进修复上下文，降低噪声与 token 消耗。
    """
    names = [str(x).strip() for x in (function_names or []) if str(x).strip()]
    # 去重保序
    names = list(dict.fromkeys(names))
    if not names:
        return ""
    registry = get_new_functions()
    if not registry:
        return ""

    chosen = [(n, registry.get(n)) for n in names if isinstance(registry.get(n), dict)]
    if not chosen:
        return ""

    lines = ["## 可用新增原子函数（仅 Agent2A 当时建议/可选的子集）", ""]
    for name, info in chosen:
        call_way = _call_way(info, name)
        lines.append(f"### {name}")
        lines.append(f"  功能: {info.get('功能', '')}")
        lines.append(f"  调用: {call_way}")
        lines.append("  输入参数:")
        for p, desc in (info.get("输入参数") or {}).items():
            lines.append(f"    - {p}: {desc}")
        ret = info.get("返回值") or {}
        lines.append(f"  返回值: {ret.get('类型', '')}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    """
    命令行：按 BM25 从 new_registry.json 检索与查询文本最相关的 Top-K 条公式。

    示例：
        python new_registry.py -f "KDJ 金叉" -k 10
        python -m tool.atomatic_calculator.new.new_registry --filter "均线" --top-k 8 --names-only
    """
    parser = argparse.ArgumentParser(
        description="BM25 检索 new_registry 中与查询最相关的 Top-K 条新增公式（写入 Agent2A 的片段或仅函数名）。"
    )
    parser.add_argument(
        "-f",
        "--filter",
        required=True,
        help="检索用文本（题目片段、指标名、关键词等）",
    )
    parser.add_argument(
        "-k",
        "--top-k",
        type=int,
        default=5,
        metavar="N",
        help="返回最相关的公式条数（默认 5）",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=1.0,
        help="BM25 最低分阈值，低于此分的条目不入选（默认 1）",
    )
    parser.add_argument(
        "--names-only",
        action="store_true",
        help="仅输出函数名（每行一个）；否则输出 format_for_agent2a_topk 的完整片段",
    )
    args = parser.parse_args()
    top_k = max(0, int(args.top_k))
    filt = str(args.filter or "").strip()
    if not filt:
        parser.error("--filter 不能为空")
    min_score = float(args.min_score)

    if args.names_only:
        names = select_topk_new_function_names(
            filt, top_k=top_k, min_score=min_score
        )
        for n in names:
            print(n)
        return

    text = format_for_agent2a_topk(
        filt, top_k=top_k, min_score=min_score
    )
    if not text.strip():
        print(
            "(无匹配：请检查 new_registry.json 是否为空、是否安装 rank-bm25，或调低 --min-score / 增大 --top-k)",
            file=sys.stderr,
        )
        sys.exit(1)
    print(text)


if __name__ == "__main__":
    main()
