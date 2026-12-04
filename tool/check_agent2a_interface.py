"""
解析 Agent2A 的方案（子命题 JSON），根据依赖关系检查原子命题间的接口是否正确。

供 pipeline 在 Agent2A 首次给出方案后调用；若有问题则返回错误列表，供 Agent2A 修复。

检查规则：
1. 有依赖的子命题：输入.格式 必须与每个依赖子命题的 输出.格式 一致
2. 无依赖的子命题：输入.格式 应为空或 "data"
3. 支持多个输入：输入.格式 可为字符串（所有依赖同格式）或 dict（dep_id -> 格式）
4. 依赖的 sp_id 必须存在
5. 无循环依赖
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# 格式取值（输入与输出统一）
VALID_OUTPUT_FORMATS = {"dict", "series", "scalar", "bool"}
VALID_INPUT_FORMATS = {"data", "dict", "series", "scalar", "bool"}

FORMAT_ALIASES = {
    "raw": "data",
    "float": "scalar",
    "int": "scalar",
    "list": "series",
    "list[float]": "series",
}


def _normalize_format(fmt: Any) -> Optional[str]:
    if fmt is None:
        return None
    s = str(fmt).strip().lower()
    if not s or s in ("null", "none", ""):
        return None
    return FORMAT_ALIASES.get(s, s)


def _get_output_format(sp: Dict[str, Any]) -> Optional[str]:
    out = sp.get("输出") or sp.get("output")
    if not isinstance(out, dict):
        return None
    fmt = out.get("格式") or out.get("format")
    return _normalize_format(fmt)


def _get_input_format_raw(sp: Dict[str, Any]) -> Any:
    """获取 输入.格式 的原始值（可能是 str 或 dict）。"""
    inp = sp.get("输入") or sp.get("input")
    if not isinstance(inp, dict):
        return None
    return inp.get("格式") or inp.get("format")


def _get_expected_format_for_dep(
    input_fmt_raw: Any, dep_id: str, deps: List[str]
) -> Optional[str]:
    """
    根据 输入.格式 的形态，得到对某个依赖的期望格式。
    - 若为字符串：所有依赖期望同一格式
    - 若为 dict：key 可为 dep_id 或 dep_id+"_result"，取对应格式
    """
    if input_fmt_raw is None:
        return None
    if isinstance(input_fmt_raw, str):
        return _normalize_format(input_fmt_raw)
    if isinstance(input_fmt_raw, dict):
        for key in (dep_id, f"{dep_id}_result"):
            if key in input_fmt_raw:
                return _normalize_format(input_fmt_raw[key])
        # 若 dict 无该 dep，回退：若仅一个 dep 则用 dict 中任一值
        if len(deps) == 1 and input_fmt_raw:
            return _normalize_format(next(iter(input_fmt_raw.values())))
    return None


def _get_dependencies(sp: Dict[str, Any]) -> List[str]:
    deps = sp.get("依赖") or sp.get("dependencies") or []
    if not isinstance(deps, list):
        return []
    return [str(d).strip() for d in deps if d]


def check_interface_consistency(subproblems: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    检查子命题间的接口一致性。
    返回问题列表，每项为 {
        "sp_id", "type", "message", "detail",
        "related_sp_ids": [至少2个，涉及需修改的子命题 id]
    }。
    """
    issues: List[Dict[str, Any]] = []
    sp_by_id: Dict[str, Dict] = {}

    for sp in subproblems:
        if not isinstance(sp, dict):
            continue
        sp_id = sp.get("id") or sp.get("sp_id")
        if not sp_id:
            continue
        sp_id = str(sp_id).strip()
        sp_by_id[sp_id] = sp

    # 1. 检查依赖是否存在
    for sp_id, sp in sp_by_id.items():
        deps = _get_dependencies(sp)
        for dep in deps:
            if dep not in sp_by_id:
                issues.append({
                    "sp_id": sp_id,
                    "type": "missing_dependency",
                    "message": f"依赖的 {dep} 不存在",
                    "detail": {"依赖": dep},
                    "related_sp_ids": [sp_id, dep],
                })

    # 2. 检查循环依赖
    def has_cycle(sp_id: str, visited: set, stack: set, path: List[str]) -> bool:
        visited.add(sp_id)
        stack.add(sp_id)
        path.append(sp_id)
        for dep in _get_dependencies(sp_by_id.get(sp_id, {})):
            if dep not in sp_by_id:
                continue
            if dep not in visited:
                if has_cycle(dep, visited, stack, path):
                    return True
            elif dep in stack:
                path_str = " -> ".join(path + [dep])
                cycle_nodes = list(dict.fromkeys(path + [dep]))
                issues.append({
                    "sp_id": sp_id,
                    "type": "circular_dependency",
                    "message": f"循环依赖: {path_str}",
                    "detail": {"路径": path + [dep]},
                    "related_sp_ids": cycle_nodes,
                })
                return True
        stack.remove(sp_id)
        path.pop()
        return False

    visited_all = set()
    for sid in sp_by_id:
        if sid not in visited_all:
            has_cycle(sid, visited_all, set(), [])

    # 3. 检查输入/输出格式一致性（支持多输入）
    for sp_id, sp in sp_by_id.items():
        deps = _get_dependencies(sp)
        input_fmt_raw = _get_input_format_raw(sp)
        output_fmt = _get_output_format(sp)

        # 无依赖
        if not deps:
            if input_fmt_raw is not None:
                n = _normalize_format(input_fmt_raw)
                if n and n != "data":
                    issues.append({
                        "sp_id": sp_id,
                        "type": "input_format_no_dep",
                        "message": f"无依赖时 输入.格式 应为空或 data，当前为 {input_fmt_raw}",
                        "detail": {"输入.格式": input_fmt_raw},
                        "related_sp_ids": [sp_id],
                    })
            if not output_fmt:
                issues.append({
                    "sp_id": sp_id,
                    "type": "missing_output_format",
                    "message": "缺少 输出.格式",
                    "detail": {},
                    "related_sp_ids": [sp_id],
                })
            elif output_fmt not in VALID_OUTPUT_FORMATS:
                issues.append({
                    "sp_id": sp_id,
                    "type": "invalid_output_format",
                    "message": f"输出.格式 不在合法取值内: {output_fmt}",
                    "detail": {"合法取值": list(VALID_OUTPUT_FORMATS)},
                    "related_sp_ids": [sp_id],
                })
            continue

        # 有依赖：按每个依赖检查
        if input_fmt_raw is None:
            issues.append({
                "sp_id": sp_id,
                "type": "missing_input_format",
                "message": "有依赖但缺少 输入.格式。多个依赖时可用 dict 分别指定，如 {\"sp1\": \"dict\", \"sp2\": \"series\"}",
                "detail": {"依赖": deps},
                "related_sp_ids": [sp_id] + deps,
            })
        else:
            # 校验 input_fmt 形态
            if isinstance(input_fmt_raw, dict):
                for k, v in input_fmt_raw.items():
                    nv = _normalize_format(v)
                    if nv and nv not in VALID_INPUT_FORMATS:
                        issues.append({
                            "sp_id": sp_id,
                            "type": "invalid_input_format",
                            "message": f"输入.格式 中 {k} 的取值 {v} 不合法",
                            "detail": {"合法取值": list(VALID_INPUT_FORMATS)},
                            "related_sp_ids": [sp_id] + deps,
                        })
            else:
                n = _normalize_format(input_fmt_raw)
                if n and n not in VALID_INPUT_FORMATS:
                    issues.append({
                        "sp_id": sp_id,
                        "type": "invalid_input_format",
                        "message": f"输入.格式 不在合法取值内: {input_fmt_raw}",
                        "detail": {"合法取值": list(VALID_INPUT_FORMATS)},
                        "related_sp_ids": [sp_id] + deps,
                    })

        for dep in deps:
            if dep not in sp_by_id:
                continue
            dep_output = _get_output_format(sp_by_id[dep])
            expected = _get_expected_format_for_dep(input_fmt_raw, dep, deps)

            if not dep_output:
                issues.append({
                    "sp_id": sp_id,
                    "type": "dep_missing_output_format",
                    "message": f"依赖 {dep} 缺少 输出.格式",
                    "detail": {"依赖": dep},
                    "related_sp_ids": [sp_id, dep],
                })
            elif expected and dep_output != expected:
                issues.append({
                    "sp_id": sp_id,
                    "type": "interface_mismatch",
                    "message": f"{sp_id} 的 输入.格式 与 依赖 {dep} 的 输出.格式({dep_output}) 不一致，期望 {expected}",
                    "detail": {"依赖": dep, "期望格式": expected, "依赖.输出.格式": dep_output},
                    "related_sp_ids": [sp_id, dep],
                })

        if not output_fmt:
            issues.append({
                "sp_id": sp_id,
                "type": "missing_output_format",
                "message": "缺少 输出.格式",
                "detail": {},
                "related_sp_ids": [sp_id],
            })
        elif output_fmt not in VALID_OUTPUT_FORMATS:
            issues.append({
                "sp_id": sp_id,
                "type": "invalid_output_format",
                "message": f"输出.格式 不在合法取值内: {output_fmt}",
                "detail": {"合法取值": list(VALID_OUTPUT_FORMATS)},
                "related_sp_ids": [sp_id],
            })

    return issues


def format_issues_for_agent2a(issues: List[Dict[str, Any]]) -> str:
    """
    将接口检查问题格式化为给 Agent2A 的修复提示文本。
    按 related_sp_ids 分组，便于 Agent2A 定位需修改的子命题。
    """
    if not issues:
        return ""

    lines = [
        "【子命题接口检查发现以下问题，请修正后重新输出完整 JSON】",
        "",
    ]
    for i, iss in enumerate(issues, 1):
        related = iss.get("related_sp_ids", [iss["sp_id"]])
        related_str = "、".join(related)
        lines.append(f"{i}. 涉及子命题: {related_str}")
        lines.append(f"   问题: {iss['message']}")
        if iss.get("detail"):
            lines.append(f"   详情: {iss['detail']}")
        lines.append("")

    lines.append("请修改上述子命题的 输入.格式 或 输出.格式，确保：")
    lines.append("- 无依赖时 输入.格式 为空或 data；有依赖时 输入.格式 与各依赖的 输出.格式 一致")
    lines.append("- 多个依赖且格式不同时，可用 输入.格式 为 dict，如 {\"sp1\": \"dict\", \"sp2\": \"series\"}")
    lines.append("- 依赖的 sp_id 必须存在且无循环")
    return "\n".join(lines)
