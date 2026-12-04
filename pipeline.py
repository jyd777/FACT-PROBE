"""
Pipeline：多智能体流水线

流程：
  用户问题 (question)
    ↓
  Step 1  Agent0 (需求分析器) → blackboard["analysis_result"]
    ↓
  Step 2  Agent1 (字段与时间规划器) → blackboard["field_plan"]
    ↓
  Step 3  [数据查询模块] → 执行 SQL，获取原始 DataFrame
    ↓
  Step 4  [数据序列化器] → blackboard["normalized_data"]
    ↓
  Step 5  Agent2A (逻辑分解器) → blackboard["subproblems"], blackboard["suggested_new_functions"]
    ↓
  Step 6  Agent2B-1 (新增函数实现器) → blackboard["new_atomic_functions"]
    ↓
  Step 7  [沙盒验证] + Agent3 (验证器) → blackboard["verified_functions"], blackboard["sandbox_results"]
    ↓
  Step 8  Agent2B-2 (代码生成器) → blackboard["code_snippets"], blackboard["main_function"]
    ↓
  Step 9  [执行器] + Agent3 (修复) → blackboard["execution_result"]
    ↓
  Step 10 [最终答案生成] → blackboard["final_answer"]
            若代码执行失败 → AgentFallback 兜底推理
"""

import json
import os
import re
import time as _time
from datetime import datetime, timedelta
from tool.evaluation_run import original_module, original_path
from typing import Any, Dict, List, Optional, Union

import pandas as pd

from agent.agent_0 import Agent0
from agent.agent_1 import Agent1
from agent.agent_2a import Agent2A
from agent.agent_2b import Agent2B
from agent.agent_3 import Agent3
from agent.agent_fallback import AgentFallback
from tool.database_manage import DatabaseManager
from tool.data_serialize import DataSerializer
from tool.sandbox import FunctionSandbox


# 数量单位换算到基础单位（元）的倍数。不把 % 当作单位，百分比类指标直接按数值比较。
_UNIT_SCALE = {
    "分": 0.01,
    "角": 0.1,
    "元": 1.0,
    "千": 1e3,
    "万": 1e4,
    "十万": 1e5,
    "百万": 1e6,
    "千万": 1e7,
    "亿": 1e8,
    "十亿": 1e9,
    "百亿": 1e10,
    "千亿": 1e11,
    "万亿": 1e12,
}

# 阈值描述中要匹配的单位，按字符串长度降序，保证「十万」「百万」等先于「万」匹配
_UNIT_MATCH_ORDER = [
    "万亿", "千亿", "百亿", "十亿", "千万", "百万", "十万",
    "亿", "万", "千", "元", "角", "分",
]


def _power_unit_candidates(unit: str) -> List[str]:
    u = str(unit or "").strip()
    # Only return candidates when we know the conversion is meaningful.
    groups = [
        ["MPa", "kPa", "Pa"],
        ["A", "mA"],
        ["kV", "V"],
        ["kW", "W"],
        ["Mbps", "bps"],
        ["m³/h", "L/min"],
    ]
    if u in {"°C", "℃"}:
        return [u, "K", "°F"]
    for g in groups:
        if u in g:
            return g
    return [u] if u else [""]


_POWER_UNIT_FALLBACK_POOL: List[str] = [
    "%",
    "%RH",
    "A",
    "mA",
    "V",
    "kV",
    "W",
    "kW",
    "MPa",
    "kPa",
    "Pa",
    "L/min",
    "m³/h",
    "°C",
    "K",
    "°F",
]


def _power_convert_value(value: float, from_unit: str, to_unit: str) -> float:
    fu = (from_unit or "").strip()
    tu = (to_unit or "").strip()
    if fu == tu or not fu or not tu:
        return value
    # Pressure
    if fu.lower() == "mpa" and tu.lower() == "kpa":
        return value * 1000.0
    if fu.lower() == "kpa" and tu.lower() == "mpa":
        return value / 1000.0
    if fu.lower() == "mpa" and tu.lower() == "pa":
        return value * 1000000.0
    if fu.lower() == "pa" and tu.lower() == "mpa":
        return value / 1000000.0
    if fu.lower() == "kpa" and tu.lower() == "pa":
        return value * 1000.0
    if fu.lower() == "pa" and tu.lower() == "kpa":
        return value / 1000.0
    # Current
    if fu.lower() == "a" and tu.lower() == "ma":
        return value * 1000.0
    if fu.lower() == "ma" and tu.lower() == "a":
        return value / 1000.0
    # Voltage
    if fu.lower() == "kv" and tu.lower() == "v":
        return value * 1000.0
    if fu.lower() == "v" and tu.lower() == "kv":
        return value / 1000.0
    # Power
    if fu.lower() == "kw" and tu.lower() == "w":
        return value * 1000.0
    if fu.lower() == "w" and tu.lower() == "kw":
        return value / 1000.0
    # Network rate
    if fu.lower() == "mbps" and tu.lower() == "bps":
        return value * 1000000.0
    if fu.lower() == "bps" and tu.lower() == "mbps":
        return value / 1000000.0
    # Flow
    if fu == "m³/h" and tu == "L/min":
        return value * (1000.0 / 60.0)
    if fu == "L/min" and tu == "m³/h":
        return value * (60.0 / 1000.0)
    # Temperature (use true conversion; avoid unit-only renaming)
    if fu in {"°C", "℃"} and tu == "K":
        return value + 273.15
    if fu == "K" and tu in {"°C", "℃"}:
        return value - 273.15
    if fu in {"°C", "℃"} and tu == "°F":
        return value * 9.0 / 5.0 + 32.0
    if fu == "°F" and tu in {"°C", "℃"}:
        return (value - 32.0) * 5.0 / 9.0
    if fu == "K" and tu == "°F":
        return (value - 273.15) * 9.0 / 5.0 + 32.0
    if fu == "°F" and tu == "K":
        return (value - 32.0) * 5.0 / 9.0 + 273.15
    return value


def _dataframe_to_records_preserve_precision(df) -> List[Dict[str, Any]]:
    """
    将 DataFrame 转为 list[dict]，保持数值的原始精度（不经过 pandas to_json 的 double_precision 截断）。
    """
    import pandas as pd
    records: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        d: Dict[str, Any] = {}
        for k, v in row.items():
            if pd.isna(v):
                d[k] = None
            elif hasattr(v, "isoformat") and callable(getattr(v, "isoformat")):
                d[k] = v.isoformat()
            elif hasattr(v, "item") and callable(getattr(v, "item")):
                # numpy 标量 -> 原生 Python 类型，json 序列化时保留完整精度
                d[k] = v.item()
            else:
                d[k] = v
        records.append(d)
    return records


def _normalize_threshold_units(analysis_result: Dict[str, Any], question: str = "") -> None:
    """
    在题目/描述/关注点中用正则识别「数字+单位」，并回填/修正 关系 中的阈值与单位。
    - 若 Agent0 已提取 阈值/单位：用正则结果校验或修正（如补全缺失的 阈值单位）。
    - 若 Agent0 未提取出单位：仅通过正则从题目文本中匹配到「数字+单位」时，也回填 关系，保证下游能按单位换算。

    支持负数（如 -0.48亿）；兼容 "关系" 或 "relation" 键。
    
    重要：仅当关系类型为"阈值比较"时才处理阈值相关字段。
    """
    try:
        import re
        # 兼容 Agent0 输出 "关系" 或 "relation"
        relation = analysis_result.get("关系") or analysis_result.get("relation") or {}
        if "关系" not in analysis_result and relation:
            analysis_result["关系"] = relation
        
        # 仅当关系类型为"阈值比较"时才处理阈值相关字段
        relation_type = relation.get("类型") or relation.get("type") or ""
        if relation_type != "阈值比较":
            # 如果不是阈值比较，确保阈值相关字段为 null
            threshold_fields = ["阈值", "阈值小数位", "原始阈值", "阈值单位"]
            for field in threshold_fields:
                if field in relation:
                    relation[field] = None
            if "关系" not in analysis_result and relation:
                analysis_result["关系"] = relation
            return
        
        desc = str(relation.get("描述") or "")
        raw_threshold = relation.get("阈值", None)

        focus = analysis_result.get("关注点") or []
        focus_text = " ".join(str(x) for x in focus) if isinstance(focus, list) else str(focus)
        search_text = " ".join([desc, question, focus_text])

        # 无论 Agent0 是否提取了阈值，都用正则从题目/描述/关注点中找「数字+单位」
        num_str = None
        unit = None
        for u in _UNIT_MATCH_ORDER:
            m = re.search(r"(-?[0-9]+(?:\.[0-9]+)?)\s*(" + re.escape(u) + r")", search_text)
            if m:
                num_str = m.group(1)
                unit = u
                break
        if not num_str or not unit:
            # 未从文本中匹配到「数字+单位」时，优先用 Agent0 的 原始阈值 修正 阈值；若无则从题目/描述中提取数字作为阈值，避免沿用错误默认值（如 100.0）
            cand_val = None
            raw_th = relation.get("原始阈值")
            if raw_th is not None and isinstance(raw_th, (int, float)):
                cand_val = raw_th
            if cand_val is None:
                # 从题目或描述中匹配任意数字（常用于「显示为3.82」「是否小于-21.1008」等），取最后一个作为阈值
                for block in [question, desc]:
                    nums = re.findall(r"-?[0-9]+(?:\.[0-9]+)?", str(block))
                    if nums:
                        try:
                            cand_val = float(nums[-1])
                            break
                        except ValueError:
                            pass
            if cand_val is not None:
                relation["阈值"] = cand_val
                s = str(cand_val).lstrip("-")
                if "." in s:
                    relation["阈值小数位"] = len(s.split(".", 1)[1])
                else:
                    relation["阈值小数位"] = 0
                if "关系" not in analysis_result and relation:
                    analysis_result["关系"] = relation
            return

        factor = _UNIT_SCALE.get(unit, 1.0)
        if factor == 1.0 and unit != "元":
            return
        try:
            num_val = float(num_str)
        except ValueError:
            return

        # 用正则匹配到的结果回填/修正 关系（Agent0 没提取到单位时也能被修正）
        num_str_abs = num_str.lstrip("-")
        if "." in num_str_abs:
            threshold_decimals = len(num_str_abs.split(".", 1)[1])
        else:
            threshold_decimals = 0
        relation["阈值小数位"] = threshold_decimals
        relation["原始阈值"] = raw_threshold if raw_threshold is not None else num_val
        relation["阈值单位"] = unit
        relation["阈值"] = num_val
        analysis_result["关系"] = relation
    except Exception:
        return


def _threshold_data_matches_relation(blackboard: Dict[str, Any]) -> bool:
    """
    阈值比较场景下：normalized_data 已按 关系.阈值单位 转换，若其数值与 关系.阈值 在 阈值小数位 内一致则返回 True。
    用于修正「代码对已换算数据再次做单位换算导致误判为否」的情况。
    """
    analysis_result = blackboard.get("analysis_result") or {}
    relation = analysis_result.get("关系") or analysis_result.get("relation") or {}
    if relation.get("类型") != "阈值比较":
        return False
    threshold = relation.get("阈值")
    if threshold is None:
        return False
    try:
        th = float(threshold)
    except (TypeError, ValueError):
        return False
    decimals = relation.get("阈值小数位")
    if decimals is not None:
        try:
            decimals = int(decimals)
        except (TypeError, ValueError):
            decimals = None
    normalized_data = blackboard.get("normalized_data") or {}
    if not normalized_data:
        return False

    def _first_numeric_value(block: Any) -> Optional[float]:
        if isinstance(block, dict):
            for k, v in block.items():
                if k == "dates":
                    continue
                if isinstance(v, list) and v and isinstance(v[0], (int, float)):
                    return float(v[0])
                if isinstance(v, (int, float)):
                    return float(v)
            for code, sub in block.items():
                if isinstance(sub, dict):
                    x = _first_numeric_value(sub)
                    if x is not None:
                        return x
        return None

    val = _first_numeric_value(normalized_data)
    if val is None:
        return False
    if decimals is not None:
        return round(val, decimals) == round(th, decimals)
    return val == th


def _infer_min_trading_days(blackboard: Dict[str, Any]) -> int:
    """
    从 Agent0 分析结果与 field_plan 中推断「至少需要多少个交易日」。
    用于 Step 3 判断首次查询结果是否足够，不足则扩大时间窗口；超过则「正正好好」裁减。
    匹配：过去N天、N个交易日、N日均线、覆盖过去N天、扩展.*N天 等表述，取所有匹配的最大值；无匹配返回 0。
    """
    candidates: List[int] = []
    analysis = blackboard.get("analysis_result") or {}
    plan = blackboard.get("field_plan") or {}
    relation = analysis.get("关系") or analysis.get("relation") or {}
    compare_obj = (relation.get("比较对象") or "") + " " + (relation.get("描述") or "")
    query_time = plan.get("查询时间") or {}
    reason = (query_time.get("调整原因") or "") if isinstance(query_time, dict) else ""
    texts_to_scan: List[str] = [compare_obj, reason]
    patterns = [
        r"过去\s*(\d+)\s*天",
        r"(\d+)\s*个?\s*交易日",
        r"(\d+)\s*日均线",  # 5日均线、60日均线等
        r"覆盖\s*过去\s*(\d+)\s*天",
        r"扩展.*?(\d+)\s*天",
    ]
    for text in texts_to_scan:
        if not isinstance(text, str):
            continue
        for pat in patterns:
            for m in re.finditer(pat, text):
                try:
                    candidates.append(int(m.group(1)))
                except (IndexError, ValueError):
                    pass
    for item in analysis.get("关注点") or []:
        if isinstance(item, str):
            for m in re.finditer(r"过去\s*(\d+)\s*天|(\d+)\s*个?\s*交易日|(\d+)\s*日均线", item):
                for g in m.groups():
                    if g:
                        try:
                            candidates.append(int(g))
                        except ValueError:
                            pass
    # 从 字段需求 的 计算说明、原始指标 中提取（如「计算过去60个交易日的收盘价」「60日均线」）
    for req in plan.get("字段需求") or []:
        for key in ("计算说明", "原始指标"):
            val = req.get(key)
            if isinstance(val, str):
                for pat in patterns:
                    for m in re.finditer(pat, val):
                        try:
                            candidates.append(int(m.group(1)))
                        except (IndexError, ValueError):
                            pass
    return max(candidates, default=0)


def _convert_normalized_data_to_threshold_unit(blackboard: Dict[str, Any]) -> None:
    """
    当问题中带单位（关系.阈值单位 已设置）时：将数据库取出的数值转换为与题目一致的单位，
    再与 关系.阈值 比较。例如题目为「364030.4万」，则把 DB 中的元换算为万，与 364030.4 同单位比较。
    """
    pipeline = blackboard.get("pipeline", "finance")
    analysis_result = blackboard.get("analysis_result") or {}
    relation = analysis_result.get("关系") or {}
    threshold_unit = relation.get("阈值单位")
    if not threshold_unit:
        return
    threshold_decimals = relation.get("阈值小数位")  # 题目中阈值的小数位数，转换后按此精度四舍五入
    normalized_data = blackboard.get("normalized_data")
    if not normalized_data:
        return

    if pipeline == "power":
        qa_ctx = blackboard.get("qa_context") or {}
        md = qa_ctx.get("mysql_data") if isinstance(qa_ctx, dict) and isinstance(qa_ctx.get("mysql_data"), dict) else {}
        source_unit = str(md.get("unit") or "").strip()
        if not source_unit:
            rows = blackboard.get("raw_query_result") or []
            unit_set = {str(r.get("unit")).strip() for r in rows if isinstance(r, dict) and str(r.get("unit") or "").strip()}
            if len(unit_set) == 1:
                source_unit = next(iter(unit_set))
        if not source_unit:
            # 没有可靠来源单位时不做 power 单位换算，避免误转。
            return

        candidate_set = set(_power_unit_candidates(source_unit))
        candidate_set.update(_POWER_UNIT_FALLBACK_POOL)
        if threshold_unit not in candidate_set:
            return

        def _convert_power_list(values: List[Any]) -> List[Any]:
            out = []
            for v in values:
                if v is None:
                    out.append(None)
                elif isinstance(v, (int, float)):
                    x = _power_convert_value(float(v), source_unit, threshold_unit)
                    if threshold_decimals is not None and isinstance(threshold_decimals, int):
                        x = round(x, threshold_decimals)
                    out.append(x)
                else:
                    out.append(v)
            return out

        def _apply_power_block(data_block: Dict[str, Any]) -> None:
            for key, val in list(data_block.items()):
                if key == "dates" or not isinstance(val, list):
                    continue
                data_block[key] = _convert_power_list(val)

        if isinstance(normalized_data, dict):
            first_val = next(iter(normalized_data.values()), None)
            if isinstance(first_val, dict) and "dates" in (first_val or {}):
                for _, sub in normalized_data.items():
                    if isinstance(sub, dict):
                        _apply_power_block(sub)
            else:
                _apply_power_block(normalized_data)
        return

    try:
        from database_info import FIELD_UNIT
    except ImportError:
        return
    if threshold_unit not in _UNIT_SCALE:
        return
    scale_target = _UNIT_SCALE[threshold_unit]  # 目标单位相对元的倍数（万=1e4，亿=1e8）

    # 将 DB 中的数值换算为题目单位，并按题目小数位四舍五入，使比较时只需比到相同位数
    def _convert_value_list(field_name: str, values: List[Any]) -> List[Any]:
        field_unit = FIELD_UNIT.get(field_name)
        scale_src = _UNIT_SCALE.get(field_unit) if field_unit else 1.0  # 无单位视为元
        if field_unit is None or (
            field_unit in _UNIT_SCALE and _UNIT_SCALE[field_unit] <= scale_target
        ):
            factor = scale_src / scale_target  # 元→万: 1/1e4；元→亿: 1/1e8
            out = []
            for v in values:
                if v is None:
                    out.append(None)
                elif isinstance(v, (int, float)):
                    x = v * factor
                    if threshold_decimals is not None and isinstance(threshold_decimals, int):
                        x = round(x, threshold_decimals)
                    out.append(x)
                else:
                    out.append(v)
            return out
        return values

    def _apply_to_block(data_block: Dict[str, Any]) -> None:
        for key, val in list(data_block.items()):
            if key == "dates" or not isinstance(val, list):
                continue
            data_block[key] = _convert_value_list(key, val)

    if isinstance(normalized_data, dict):
        first_val = next(iter(normalized_data.values()), None)
        if isinstance(first_val, dict) and "dates" in (first_val or {}):
            for code, sub in normalized_data.items():
                if isinstance(sub, dict):
                    _apply_to_block(sub)
        else:
            _apply_to_block(normalized_data)


def run_pipeline(
    question: str,
    db_manager: DatabaseManager,
    model: str = "deepseek-v3-huawei-910b",
    api_key: str = None,
    base_url: str = None,
    temperature: float = 0.1,
    blackboard: Dict[str, Any] = None,
    stcode_override: Union[str, List[str], None] = None,
    agent2b2_mode: str = "batch",
    check_each_sp_with_agent3: bool = False,
    run_until_agent1: bool = False,
    enable_function_reuse: bool = False,
    check_agent2a_interface: bool = True,
    ablation_wo_agent2a: bool = False,
    ablation_agent2a_whole_plan_logic_suggest_funcs: bool = False,
    ablation_wo_agent3: bool = False,
    ablation_wo_fallback: bool = False,
    new_registry_top_k: int = 5,
    new_registry_min_score: float = 1.0,
    pipeline: str = "finance",
    qa_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if blackboard is None:
        blackboard = {}
    blackboard["question"] = question
    blackboard["pipeline"] = pipeline
    if qa_context is not None:
        blackboard["qa_context"] = qa_context

    # 所有 Agent 共享的 LLM 配置
    agent_kwargs = dict(
        model=model,
        temperature=temperature,
    )
    if api_key:
        agent_kwargs["api_key"] = api_key
    if base_url:
        agent_kwargs["base_url"] = base_url

    # 总计时 & 每步计时
    _pipeline_t0 = _time.time()
    _step_timings: Dict[str, float] = {}
    # 保存所有 agent 实例，最后统一收集 token
    _all_agents: List = []

    # 记录当前执行阶段，用于异常兜底时打印信息
    _current_stage = "初始化"
    

    try:
        _current_stage = "Step 1: Agent0-需求分析"
        print("\n" + "=" * 60)
        print("[Pipeline Step 1/10] Agent0 - 需求分析")
        print("=" * 60)

        _t = _time.time()
        agent0 = Agent0(**agent_kwargs)
        agent0.run(blackboard, question=question, pipeline=pipeline)
        _step_timings["step1_agent0"] = round(_time.time() - _t, 3)
        _all_agents.append(agent0)

        analysis_result = blackboard["analysis_result"]

        _normalize_threshold_units(analysis_result, question=question)
        blackboard["analysis_result"] = analysis_result
        blackboard["agent1_device_name_hint"] = ""
        from tool.database_manage import DatabaseManager as _DM
        if pipeline == "power":
            try:
                from tool.power_pipeline_context import device_names_for_table

                qa_ctx = blackboard.get("qa_context") or {}
                table = _DM._power_physical_table_from_qa(qa_ctx if isinstance(qa_ctx, dict) else {})
                valid_devices = device_names_for_table(table) if table else []
                valid_set = {str(x).strip() for x in valid_devices if str(x).strip()}

                subj = (
                    analysis_result.get("主体")
                    if isinstance(analysis_result, dict) and isinstance(analysis_result.get("主体"), dict)
                    else {}
                )
                cand_devices: List[str] = []
                if isinstance(subj, dict):
                    dns = subj.get("device_names")
                    if isinstance(dns, list):
                        cand_devices.extend(str(x).strip() for x in dns if str(x).strip())
                    dn = str(subj.get("device_name") or "").strip()
                    if dn:
                        cand_devices.append(dn)
                seen = set()
                cand_devices = [x for x in cand_devices if not (x in seen or seen.add(x))]

                invalid = [x for x in cand_devices if valid_set and x not in valid_set]
                if invalid and valid_devices:
                    blackboard["agent1_device_name_hint"] = (
                        "【设备名校验提醒】Agent0 给出的部分设备名不在当前物理表装置清单中："
                        + "、".join(invalid)
                        + "。这些名称可能写成了具体到某个指标的短语或截断字符串。"
                          "请你在输出时务必改为清单中的标准设备全称；若 Agent0 名称已在清单中则保持不变。"
                    )
                    print(f"[Pipeline] Agent0 设备名校验发现 {len(invalid)} 个疑似不合法名称，已提示 Agent1 修正")
                else:
                    print("[Pipeline] Agent0 设备名校验通过，无需额外提示 Agent1 修正")
            except Exception as _e:
                print(f"[Pipeline] Agent0 设备名校验步骤异常，已跳过: {_e}")

        print(f"[Pipeline] analysis_result 摘要:")
        print(json.dumps(analysis_result, ensure_ascii=False, indent=2)[:500])
        _current_stage = "Step 2: Agent1-字段规划"
        print("\n" + "=" * 60)
        print("[Pipeline Step 2/10] Agent1 - 字段与时间规划")
        print("=" * 60)

        _t = _time.time()
        agent1 = Agent1(**agent_kwargs)
        agent1.run(blackboard)
        _step_timings["step2_agent1"] = round(_time.time() - _t, 3)
        _all_agents.append(agent1)
        field_plan = blackboard["field_plan"]
        print(f"[Pipeline] field_plan 摘要:")
        print(json.dumps(field_plan, ensure_ascii=False, indent=2)[:500])

        field_plan = blackboard.get("field_plan") or {}
        analysis_result = blackboard.get("analysis_result") or {}
        from database_info import FIELD_MEANINGS as _ALL_FIELDS, MEANING_TO_FIELD

        def _align_to_db_direct_match(plan: Dict[str, Any]) -> Dict[str, Any]:
            """
            若 原始指标 与 database_info 中某字段的中文名完全一致，则直接使用该字段，
            替换 Agent1 给出的 所需字段，并在后续查询与 blackboard 中保留此替换结果。
            """
            reqs = plan.get("字段需求", [])
            if not isinstance(reqs, list) or not reqs:
                return plan
            for r in reqs:
                if not isinstance(r, dict):
                    continue
                raw = (r.get("原始指标") or "").strip()
                if not raw or raw not in MEANING_TO_FIELD:
                    continue
                db_field = MEANING_TO_FIELD[raw]
                needed = r.get("所需字段") or []
                if isinstance(needed, str):
                    needed = [needed]
                if not isinstance(needed, list):
                    continue
                needed_set = {str(x).strip() for x in needed if isinstance(x, str) and str(x).strip()}
                if needed_set != {db_field}:
                    r["所需字段"] = [db_field]
                    r["计算说明"] = "direct"
                    r["状态"] = "direct"
                    print(f"[Pipeline] 原始指标「{raw}」与数据库字段中文名完全一致，已替换为 {db_field}")
            return plan

        def _dedupe_field_requirements(plan: Dict[str, Any]) -> Dict[str, Any]:
            """
            后处理：若同一「原始指标」重复出现，优先保留 direct，过滤 calculable。
            - 若存在 direct（状态=direct 或 计算说明=direct）：仅保留第一条 direct；
            - 否则：保留第一条（避免重复）。
            """
            reqs = plan.get("字段需求", [])
            if not isinstance(reqs, list) or not reqs:
                return plan

            grouped: Dict[str, List[Dict[str, Any]]] = {}
            order: List[str] = []
            for r in reqs:
                if not isinstance(r, dict):
                    continue
                k = str(r.get("原始指标") or "").strip()
                if not k:
                    continue
                if k not in grouped:
                    grouped[k] = []
                    order.append(k)
                grouped[k].append(r)

            new_reqs: List[Dict[str, Any]] = []
            removed = 0
            for k in order:
                items = grouped.get(k, [])
                if len(items) <= 1:
                    if items:
                        new_reqs.append(items[0])
                    continue
                # 找 direct
                direct_items = []
                for it in items:
                    status = str(it.get("状态") or "").strip().lower()
                    calc_desc = str(it.get("计算说明") or "").strip().lower()
                    if status == "direct" or calc_desc == "direct":
                        direct_items.append(it)
                if direct_items:
                    new_reqs.append(direct_items[0])
                    removed += len(items) - 1
                else:
                    new_reqs.append(items[0])
                    removed += len(items) - 1

            if removed:
                print(f"[Pipeline] 字段需求去重：检测到重复原始指标，已移除 {removed} 条（优先保留 direct）")
                plan["字段需求"] = new_reqs
            return plan

        def _is_valid_date_str(s: Any) -> bool:
            """是否为合法的 YYYY-MM-DD 日期字符串（用于查询时间校验）。"""
            if not isinstance(s, str) or not s.strip():
                return False
            return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", s.strip()))

        def _get_agent0_time_range(bb: Dict[str, Any]) -> tuple:
            """
            从 Agent0 的 条件.时间 获取合并后的开始/结束日期。
            若存在 时间要素 数组，取各要素 开始 的最小值、结束 的最大值；否则用 开始/结束。
            Returns:
                (agent0_start, agent0_end) 或 ("", "") 当无有效范围时
            """
            analysis = bb.get("analysis_result") or {}
            cond = analysis.get("条件") or analysis.get("condition") or {}
            time_cond = cond.get("时间") or cond.get("time") or {}
            elements = time_cond.get("时间要素")
            if isinstance(elements, list) and elements:
                starts, ends = [], []
                for el in elements:
                    if isinstance(el, dict):
                        s = (el.get("开始") or el.get("start") or "").strip()
                        e = (el.get("结束") or el.get("end") or "").strip()
                        if _is_valid_date_str(s):
                            starts.append(s)
                        if _is_valid_date_str(e):
                            ends.append(e)
                if starts and ends:
                    return (min(starts), max(ends))
            agent0_start = (time_cond.get("开始") or time_cond.get("start") or "").strip()
            agent0_end = (time_cond.get("结束") or time_cond.get("end") or "").strip()
            return (agent0_start, agent0_end)

        def _normalize_query_time_from_agent0(bb: Dict[str, Any]) -> None:
            """
            若 Agent1 输出的 查询时间 中 开始日期/结束日期 非合法 YYYY-MM-DD（如占位符），
            用 Agent0 的 条件.时间（含 时间要素 合并）回退覆盖，避免下游查询失败或错误调整。
            """
            plan = bb.get("field_plan") or {}
            agent0_start, agent0_end = _get_agent0_time_range(bb)
            if not _is_valid_date_str(agent0_start) and not _is_valid_date_str(agent0_end):
                return
            query_time = plan.get("查询时间")
            if not isinstance(query_time, dict):
                return
            start = query_time.get("开始日期") or query_time.get("start_date")
            end = query_time.get("结束日期") or query_time.get("end_date")
            changed = False
            if not _is_valid_date_str(start) and _is_valid_date_str(agent0_start):
                query_time["开始日期"] = agent0_start
                changed = True
            if not _is_valid_date_str(end) and _is_valid_date_str(agent0_end):
                query_time["结束日期"] = agent0_end
                changed = True
            if changed:
                print("[Pipeline] 查询时间校验：开始/结束日期含非法值，已用 Agent0 条件.时间 回退覆盖")

        def _expand_query_time_if_narrower_than_question(bb: Dict[str, Any]) -> bool:
            """
            若 Agent1 最后决定的 查询时间 比 Agent0 给出的 条件.时间（含 时间要素 合并）更小，
            则改用 Agent0 的时间范围，避免漏掉题目要求的时间段。
            Returns:
                True 若已修改 field_plan，调用方需用新范围重新查询，保证数据与 field_plan 对齐。
            """
            plan = bb.get("field_plan") or {}
            agent0_start, agent0_end = _get_agent0_time_range(bb)
            if not _is_valid_date_str(agent0_start) or not _is_valid_date_str(agent0_end):
                return False
            query_time = plan.get("查询时间")
            if not isinstance(query_time, dict):
                return False
            start = (query_time.get("开始日期") or query_time.get("start_date") or "").strip()
            end = (query_time.get("结束日期") or query_time.get("end_date") or "").strip()
            if not _is_valid_date_str(start) or not _is_valid_date_str(end):
                return False
            if start > agent0_start or end < agent0_end:
                query_time["开始日期"] = agent0_start
                query_time["结束日期"] = agent0_end
                prev = query_time.get("调整原因") or ""
                if "改用 Agent0" not in prev:
                    query_time["调整原因"] = prev + ("；" if prev else "") + "Agent1 时间范围比 Agent0 给出的更小，已改用 Agent0 条件.时间"
                bb["field_plan"] = plan
                print(f"[Pipeline] Agent1 时间范围比 Agent0 给出的更小，已改用 Agent0 条件.时间：{agent0_start}～{agent0_end}")
                return True
            return False

        missing_fields = set()

        if pipeline != "power":
            field_plan = _align_to_db_direct_match(field_plan)
            field_plan = _dedupe_field_requirements(field_plan)
            blackboard["field_plan"] = field_plan

            def _collect_missing_fields(plan: Dict[str, Any]) -> set:
                existing = set(_ALL_FIELDS.keys())
                missing = set()
                for req in plan.get("字段需求", []):
                    needed = req.get("所需字段", [])
                    if isinstance(needed, str):
                        needed = [needed]
                    if not isinstance(needed, list):
                        continue
                    for f in needed:
                        if not isinstance(f, str):
                            continue
                        name = f.strip()
                        if not name:
                            continue
                        if name not in existing:
                            missing.add(name)
                return missing

            attempt = 0
            missing_fields = _collect_missing_fields(field_plan)
            while missing_fields and attempt < 2:
                print(f"[Pipeline] 检测到字段规划中存在 {len(missing_fields)} 个数据库中不存在的字段，将请求 Agent1 进行第 {attempt+1} 次修复:")
                print(f"  Missing fields: {sorted(list(missing_fields))}")
                agent1_repair = Agent1(**agent_kwargs)
                agent1_repair.repair_fields(blackboard, missing_fields)
                _all_agents.append(agent1_repair)
                field_plan = blackboard["field_plan"]
                field_plan = _align_to_db_direct_match(field_plan)
                field_plan = _dedupe_field_requirements(field_plan)
                blackboard["field_plan"] = field_plan
                missing_fields = _collect_missing_fields(field_plan)
                attempt += 1

            _normalize_query_time_from_agent0(blackboard)
            _expand_query_time_if_narrower_than_question(blackboard)
            field_plan = blackboard["field_plan"]

            if missing_fields:
                msg = (
                    f"[Pipeline] 在尝试 2 次字段修复后，仍有以下字段不在数据库中: "
                    f"{sorted(list(missing_fields))}"
                )
                print(msg)
                blackboard["pipeline_error"] = msg
                blackboard["pipeline_error_stage"] = "Agent1-field-validation"
                raise RuntimeError(msg)
            else:
                print("[Pipeline] 字段验证通过（无缺失字段）")
                field_plan = blackboard.get("field_plan", {})
        else:
            field_plan = _dedupe_field_requirements(field_plan)
            blackboard["field_plan"] = field_plan
            print(
                "[Pipeline] pipeline=power：跳过金融库字段对齐/缺失修复与 Agent0 日期回退；"
                "设备、字段与小时级时间由 Agent1 从题目解析"
            )
            field_plan = blackboard.get("field_plan", {})

        if run_until_agent1:
            _total_elapsed = round(_time.time() - _pipeline_t0, 3)
            _step_timings["total"] = _total_elapsed
            _per_agent_usage = [ag.get_token_usage() for ag in _all_agents]
            _total_input_tokens = sum(u["input_tokens"] for u in _per_agent_usage)
            _total_output_tokens = sum(u["output_tokens"] for u in _per_agent_usage)
            _total_tokens = _total_input_tokens + _total_output_tokens
            _total_llm_latency = sum(u["latency_ms"] for u in _per_agent_usage)
            blackboard["pipeline_timing"] = _step_timings
            blackboard["token_usage"] = {
                "total_input_tokens": _total_input_tokens,
                "total_output_tokens": _total_output_tokens,
                "total_tokens": _total_tokens,
                "total_llm_latency_ms": round(_total_llm_latency, 1),
                "per_agent": _per_agent_usage,
            }
            print("[Pipeline] run_until_agent1=True，仅执行到 Agent1 结束并返回")
            return blackboard

        _current_stage = "Step 3: 数据查询"
        print("\n" + "=" * 60)
        print("[Pipeline Step 3/10] 数据查询模块 - 执行 SQL")
        print("=" * 60)

        _t = _time.time()
        from tool.database_manage import DatabaseManager as _DM

        def _is_stock_code_format(code_str: str) -> bool:
            """
            检查字符串是否是股票代码格式
            股票代码格式：纯数字（如 300750）或带后缀（如 301258.SZ、600519.SH）
            """
            if not code_str:
                return False
            code_str = code_str.strip()
            if code_str.upper().endswith((".SZ", ".SH", ".BJ")):
                return True
            if code_str.isdigit() and len(code_str) >= 4:
                return True
            return False

        stcode_lookup_failed = False
        stcode_lookup_error = None
        stcode_list = []

        if pipeline == "power":
            print("[Pipeline] pipeline=power：跳过股票代码解析，使用物理表 + device_name(s) + 时间窗口查询")
            stcode_list = []
            is_multi_company = False
            blackboard["stcode_list"] = []
            blackboard["is_multi_company"] = is_multi_company
            blackboard["stcode_lookup_failed"] = False
            blackboard["stcode_lookup_error"] = None
        else:
            subject = analysis_result.get("主体", {})
            raw_code = (subject.get("代码") or "").strip()
            carrier = (subject.get("载体") or "").strip()
            subject_name = (subject.get("名称") or "").strip()

            if subject_name and carrier and raw_code and raw_code.upper().endswith((".SZ", ".SH", ".BJ")):
                stcode_list = _DM._normalize_stcodes(raw_code)
                print(f"[Pipeline] 主体名称/载体/代码均存在，且代码为完整格式，直接使用代码: {stcode_list}")
            if not stcode_list and carrier:
                print(f"[Pipeline] 主体.载体非空，按载体查询股票代码: {carrier}")
                company_names = [c.strip() for c in carrier.split(",") if c.strip()]
                not_found_companies = []

                for company_name in company_names:
                    try:
                        query_sql = "SELECT stock_code FROM stock_data WHERE company_name = %s LIMIT 1"
                        df_code = db_manager.execute_sql_query(query_sql, [company_name])
                        if not df_code.empty:
                            found_code = str(df_code.iloc[0]["stock_code"])
                            stcode_list.append(found_code)
                            print(f"[Pipeline]   {company_name} → {found_code}")
                        else:
                            print(f"[Pipeline]   {company_name} → 未找到")
                            not_found_companies.append(company_name)
                    except Exception as e:
                        print(f"[Pipeline]   查询 {company_name} 时出错: {e}")
                        not_found_companies.append(company_name)

                if stcode_list:
                    updated_code_str = ",".join(stcode_list)
                    blackboard["analysis_result"]["主体"]["代码"] = updated_code_str
                    print(f"[Pipeline] 已按载体查库并更新 blackboard['analysis_result']['主体']['代码'] = {updated_code_str!r}")
                if not stcode_list:
                    stcode_lookup_failed = True
                    stcode_lookup_error = f"所有公司都未找到: {company_names}"
                elif not_found_companies:
                    stcode_lookup_failed = True
                    stcode_lookup_error = f"部分公司未找到: {not_found_companies}，将使用已找到的公司: {stcode_list}"
                    print(f"[Pipeline] 警告: {stcode_lookup_error}")
            else:
                if raw_code and _is_stock_code_format(raw_code):
                    stcode_list = _DM._normalize_stcodes(raw_code)
                    print(f"[Pipeline] 主体.载体为空，主体.代码是股票代码格式，直接使用: {stcode_list}")
                else:
                    stcode_lookup_failed = True
                    stcode_lookup_error = "analysis_result 中未找到载体或有效的股票代码"
                    print(f"[Pipeline] 警告: {stcode_lookup_error}")
            if stcode_lookup_failed and not stcode_list:
                if stcode_override:
                    print(f"[Pipeline] 载体查询完全失败，使用 stcode_override 作为兜底（Agent1 字段确认后）: {stcode_override}")
                    stcode_list = _DM._normalize_stcodes(stcode_override)
                    stcode_lookup_failed = False 
                    stcode_lookup_error = None
                else:
                    blackboard["stcode_lookup_failed"] = True
                    blackboard["stcode_lookup_error"] = stcode_lookup_error
                    print(f"[Pipeline] 股票代码查询完全失败，且无 stcode_override: {stcode_lookup_error}")
                    raise ValueError(
                        f"[Pipeline] 无法获取股票代码: {stcode_lookup_error}。"
                        f"请使用 stcode_override 参数提供股票代码，或检查 analysis_result 中的载体字段。"
                    )
            elif stcode_lookup_failed and stcode_list:
                print(f"[Pipeline] 部分公司找到，继续执行（使用已找到的公司）")

            if stcode_lookup_failed:
                blackboard["stcode_lookup_failed"] = True
                blackboard["stcode_lookup_error"] = stcode_lookup_error
            else:
                blackboard["stcode_lookup_failed"] = False
                blackboard["stcode_lookup_error"] = None

            is_multi_company = len(stcode_list) > 1
            blackboard["stcode_list"] = stcode_list
            blackboard["is_multi_company"] = is_multi_company

            if stcode_list:
                print(f"[Pipeline] 股票代码: {stcode_list} ({'多公司' if is_multi_company else '单公司'})")
            else:
                print(f"[Pipeline] 股票代码: 未获取到")

        min_trading_days = _infer_min_trading_days(blackboard)
        if pipeline == "power":
            min_trading_days = 0
        query_time = field_plan.get("查询时间") or {}
        original_start = query_time.get("开始日期") or ""
        max_retries = 5
        expand_calendar_days_per_round = 30
        max_expand_calendar_days = 365

        df = None
        for data_retry in range(max_retries):
            field_plan = blackboard.get("field_plan") or {}
            if pipeline == "power":
                df = db_manager.query_power_for_qa(field_plan, blackboard.get("qa_context") or {})
                if not df.empty and "timestamp" in df.columns and "dt" not in df.columns:
                    df = df.copy()
                    df["dt"] = pd.to_datetime(df["timestamp"], errors="coerce").dt.strftime("%Y-%m-%d")
            else:
                df = db_manager.query_by_field_plan(field_plan, stcode_list)

            if df.empty:
                print("[Pipeline] 警告: SQL 查询返回空结果")
                blackboard["raw_query_result"] = []
                blackboard["normalized_data"] = {}
                _step_timings["step3_sql_query"] = round(_time.time() - _t, 3)
                raise RuntimeError("SQL 查询返回空结果，无可用数据")

            if min_trading_days > 0 and "dt" in df.columns:
                if is_multi_company and "stcode" in df.columns:
                    try:
                        n_days = int(df.groupby("stcode")["dt"].nunique().min())
                    except (ValueError, TypeError):
                        n_days = df["dt"].nunique()
                else:
                    n_days = df["dt"].nunique()
                if n_days >= min_trading_days:
                    if data_retry > 0:
                        print(f"[Pipeline] 重新检索后数据已满足：当前 {n_days} 个交易日 >= 所需 {min_trading_days}")
                    break
                query_time = field_plan.get("查询时间") or {}
                start_str = query_time.get("开始日期")
                if not start_str or not re.match(r"^\d{4}-\d{2}-\d{2}$", str(start_str).strip()):
                    break
                try:
                    start_d = datetime.strptime(str(start_str).strip(), "%Y-%m-%d")
                except ValueError:
                    break
                if original_start and re.match(r"^\d{4}-\d{2}-\d{2}$", str(original_start).strip()):
                    try:
                        orig_d = datetime.strptime(str(original_start).strip(), "%Y-%m-%d")
                        if (orig_d - start_d).days >= max_expand_calendar_days:
                            print(f"[Pipeline] 已扩展至最大允许范围（{max_expand_calendar_days} 天），停止扩展，使用当前数据")
                            break
                    except ValueError:
                        pass
                new_start_d = start_d - timedelta(days=expand_calendar_days_per_round)
                new_start_str = new_start_d.strftime("%Y-%m-%d")
                if "查询时间" not in field_plan:
                    field_plan["查询时间"] = {}
                field_plan["查询时间"]["开始日期"] = new_start_str
                if "调整原因" not in field_plan["查询时间"]:
                    field_plan["查询时间"]["调整原因"] = ""
                prev_reason = field_plan["查询时间"]["调整原因"] or ""
                if "数据不足时已向前扩展" not in prev_reason:
                    field_plan["查询时间"]["调整原因"] = prev_reason + ("；" if prev_reason else "") + "数据不足时已向前扩展时间窗口重新检索"
                blackboard["field_plan"] = field_plan
                print(f"[Pipeline] 数据不足（当前 {n_days} 个交易日，需要至少 {min_trading_days}），向前扩展开始日期至 {new_start_str} 并重新检索（第 {data_retry + 2} 次查询）")
            else:
                break

        if df is None:
            raise RuntimeError("SQL 查询未返回数据")
        field_plan = blackboard.get("field_plan") or field_plan
        if min_trading_days > 0 and "dt" in df.columns:
            if is_multi_company and "stcode" in df.columns:
                n_per_stock = df.groupby("stcode")["dt"].nunique()
                if (n_per_stock > min_trading_days).any():
                    df = (
                        df.groupby("stcode", group_keys=False)
                        .apply(lambda g: g.sort_values("dt").tail(min_trading_days))
                        .reset_index(drop=True)
                    )
                    qt = field_plan.setdefault("查询时间", {})
                    qt["开始日期"] = str(df["dt"].min())[:10]
                    qt["结束日期"] = str(df["dt"].max())[:10]
                    blackboard["field_plan"] = field_plan
                    print(f"[Pipeline] 已按「正正好好」裁剪为每公司最近 {min_trading_days} 个交易日，查询时间已更新为 {qt['开始日期']}～{qt['结束日期']}")
            else:
                n_days = df["dt"].nunique()
                if n_days > min_trading_days:
                    df = df.sort_values("dt").tail(min_trading_days)
                    qt = field_plan.setdefault("查询时间", {})
                    qt["开始日期"] = str(df["dt"].min())[:10]
                    qt["结束日期"] = str(df["dt"].max())[:10]
                    blackboard["field_plan"] = field_plan
                    print(f"[Pipeline] 已按「正正好好」裁剪为最近 {min_trading_days} 个交易日（原 {n_days} 天），查询时间已更新为 {qt['开始日期']}～{qt['结束日期']}")

        expanded = False
        if pipeline != "power":
            expanded = _expand_query_time_if_narrower_than_question(blackboard)
        field_plan = blackboard.get("field_plan") or field_plan

        if expanded and pipeline != "power":
            df_new = db_manager.query_by_field_plan(field_plan, stcode_list)
            if df_new.empty:
                print("[Pipeline] 警告: 沿用 Agent0 范围后重新查询返回空结果，保留原数据")
            else:
                df = df_new
                print(f"[Pipeline] 已按 Agent0 范围重新检索，得到 {len(df)} 行（{df['dt'].nunique()} 个交易日），与 field_plan 对齐")

        raw_records = _dataframe_to_records_preserve_precision(df)
        blackboard["raw_query_result"] = raw_records
        print(f"[Pipeline] 原始查询结果: {len(raw_records)} 行")

        _step_timings["step3_sql_query"] = round(_time.time() - _t, 3)

        _current_stage = "Step 4: 数据序列化"
        print("\n" + "=" * 60)
        print("[Pipeline Step 4/10] 数据序列化器 - 标准化数据")
        print("=" * 60)

        _t = _time.time()

        indicator_fields = []
        for req in field_plan.get("字段需求", []):
            needed = req.get("所需字段", [])
            if isinstance(needed, list):
                indicator_fields.extend(needed)
            elif isinstance(needed, str):
                indicator_fields.append(needed)
        indicator_fields = list(dict.fromkeys(indicator_fields))

        normalized = DataSerializer.serialize(df, indicator_fields)
        blackboard["normalized_data"] = normalized
        _convert_normalized_data_to_threshold_unit(blackboard)

        if is_multi_company:
            print(f"[Pipeline] normalized_data (多公司) 共 {len(normalized)} 个公司:")
            for code, sub in normalized.items():
                if isinstance(sub, dict):
                    n_dates = len(sub.get("dates", []))
                    field_keys = [k for k in sub if k != "dates"]
                    print(f"  - {code}: {n_dates} 个日期, 字段={field_keys}")
        else:
            print(f"[Pipeline] normalized_data 共 {len(normalized)} 个键:")
            for key, val in normalized.items():
                if isinstance(val, list):
                    print(f"  - {key}: {len(val)} 个值")

        _step_timings["step4_serialize"] = round(_time.time() - _t, 3)

        if ablation_wo_agent2a:
            print("\n" + "=" * 60)
            print("[Pipeline Step 5/10] Agent2A - 逻辑分解 [SKIPPED - 消融模式 w/o Agent2A]")
            print("=" * 60)
            blackboard["task_type"] = "整题生成"
            blackboard["subproblems"] = []
            blackboard["suggested_new_functions"] = []
            print("[Pipeline] 消融模式：跳过 Agent2A，将直接整题生成代码")
            _step_timings["step5_agent2a"] = 0.0
        else:
            _current_stage = "Step 5: Agent2A-逻辑分解"
            print("\n" + "=" * 60)
            print("[Pipeline Step 5/10] Agent2A - 逻辑分解")
            print("=" * 60)

            _t = _time.time()
            available_atomic = None
            if enable_function_reuse:
                blackboard["new_registry_retrieval_top_k"] = int(new_registry_top_k)
                blackboard["new_registry_retrieval_min_score"] = float(new_registry_min_score)
                try:
                    from tool.atomatic_calculator.new.new_registry import (
                        select_topk_new_function_names as _select_new_topk_names,
                    )
                    _filter_text_for_bm25 = (blackboard.get("question") or "") + "\n" + json.dumps(
                        blackboard.get("analysis_result") or {}, ensure_ascii=False
                    )
                    blackboard["bm25_top5_new_functions"] = _select_new_topk_names(
                        _filter_text_for_bm25,
                        top_k=int(new_registry_top_k),
                        min_score=new_registry_min_score,
                    )
                except Exception as _bm25_bb_err:
                    print(
                        f"[Pipeline] bm25_top5_new_functions 计算异常（将写空列表）: {_bm25_bb_err}",
                        flush=True,
                    )
                    blackboard["bm25_top5_new_functions"] = []
                try:
                    format_origin_2a = original_module("origin_registry").format_for_agent2a
                    available_origin = format_origin_2a()
                    try:
                        from tool.atomatic_calculator.new.new_registry import (
                            format_for_agent2a_topk as format_new_2a_topk,
                            format_for_agent2a as format_new_2a_full,
                        )
                        filter_text = (blackboard.get("question") or "") + "\n" + json.dumps(
                            blackboard.get("analysis_result") or {}, ensure_ascii=False
                        )
                        available_new = (
                            format_new_2a_topk(
                                filter_text,
                                top_k=int(new_registry_top_k),
                                min_score=new_registry_min_score,
                            )
                            or format_new_2a_full()
                        )
                        available_atomic = available_origin.rstrip() + "\n" + available_new if available_new else available_origin
                    except ImportError:
                        available_atomic = available_origin
                except ImportError:
                    pass
            agent2a = Agent2A(**agent_kwargs)
            if ablation_agent2a_whole_plan_logic_suggest_funcs:
                agent2a.run(
                    blackboard,
                    available_atomic_capabilities=available_atomic,
                    whole_plan=True,
                    whole_plan_suggest_functions=True,
                )
            else:
                agent2a.run(blackboard, available_atomic_capabilities=available_atomic)
            _step_timings["step5_agent2a"] = round(_time.time() - _t, 3)
            _all_agents.append(agent2a)

            if check_agent2a_interface:
                subproblems_pre = blackboard.get("subproblems") or []
                if subproblems_pre:
                    try:
                        from tool.check_agent2a_interface import check_interface_consistency
                        interface_issues = check_interface_consistency(subproblems_pre)
                        if interface_issues:
                            print(f"[Pipeline] 子命题接口检查发现 {len(interface_issues)} 个问题，要求 Agent2A 修正...")
                            _t_fix = _time.time()
                            agent2a.run_fix_interface(blackboard, interface_issues)
                            _step_timings["step5_agent2a_interface_fix"] = round(_time.time() - _t_fix, 3)
                            print(f"[Pipeline] Agent2A 接口修正完成")
                    except Exception as e:
                        print(f"[Pipeline] 接口检查或修正异常（继续执行）: {e}")

        task_type = blackboard.get("task_type", "未知")
        subproblems = blackboard.get("subproblems", [])
        suggested_new_funcs = blackboard.get("suggested_new_functions", [])

        print(f"[Pipeline] 任务类型: {task_type}")
        print(f"[Pipeline] 子命题数量: {len(subproblems) if subproblems else 0}")
        if subproblems:
            for sp in subproblems:
                sp_id = sp.get("id", "?")
                sp_desc = sp.get("描述", "")
                print(f"  - {sp_id}: {sp_desc[:60]}")
        print(f"[Pipeline] 建议新增函数: {len(suggested_new_funcs) if suggested_new_funcs else 0} 个")
        if suggested_new_funcs:
            for fn in suggested_new_funcs:
                print(f"  - {fn.get('函数名', '?')}: {fn.get('功能描述', '')[:60]}")
        _current_stage = "Step 6: Agent2B-1-新增函数"
        print("\n" + "=" * 60)
        print("[Pipeline Step 6/10] Agent2B-1 - 新增函数实现器")
        print("=" * 60)

        _t = _time.time()
        if enable_function_reuse and suggested_new_funcs:
            try:
                from tool.atomatic_calculator.new.new_registry import get_new_functions as _get_new_functions
                _registered = _get_new_functions()
                registered_names = set(_registered.keys()) if isinstance(_registered, dict) else set()
            except Exception:
                registered_names = set()
            if registered_names and isinstance(suggested_new_funcs, list):
                before_n = len(suggested_new_funcs)
                filtered = []
                for fn in suggested_new_funcs:
                    name = fn.get("函数名") if isinstance(fn, dict) else None
                    if isinstance(name, str) and name in registered_names:
                        continue
                    filtered.append(fn)
                suggested_new_funcs = filtered
                blackboard["suggested_new_functions"] = suggested_new_funcs
                after_n = len(suggested_new_funcs)
                if before_n != after_n:
                    print(f"[Pipeline] 复用启用：已注册函数无需再实现，已从建议新增函数中剔除 {before_n - after_n} 个")

        if suggested_new_funcs:
            try:
                format_for_agent2b = original_module("origin_registry").format_for_agent2b
                atomic_library_doc = format_for_agent2b()
                if enable_function_reuse:
                    try:
                        from tool.atomatic_calculator.new.new_registry import format_for_agent2b as format_new
                        new_part = format_new()
                        if new_part:
                            atomic_library_doc = atomic_library_doc.rstrip() + "\n\n" + new_part
                    except ImportError:
                        pass
            except ImportError:
                atomic_lib_path = original_path()
                atomic_library_doc = ""
                if os.path.exists(atomic_lib_path):
                    with open(atomic_lib_path, "r", encoding="utf-8") as f:
                        atomic_library_doc = f.read().strip()
            if not atomic_library_doc:
                atomic_library_doc = "暂无已有函数库"

            agent2b1 = Agent2B(mode="2b1", **agent_kwargs)
            agent2b1.run(blackboard, atomic_library_doc=atomic_library_doc)
            _all_agents.append(agent2b1)

            new_funcs = blackboard.get("new_atomic_functions", [])
            print(f"[Pipeline] 生成新增函数: {len(new_funcs) if new_funcs else 0} 个")
            if new_funcs:
                for fn in new_funcs:
                    fn_name = fn.get("函数名", "?")
                    fn_type = fn.get("类型", "?")
                    test_count = len(fn.get("测试用例", []))
                    print(f"  - {fn_name} ({fn_type}), 测试用例: {test_count} 个")
        else:
            print("[Pipeline] 无建议新增函数，跳过 Agent2B-1")

        _step_timings["step6_agent2b1"] = round(_time.time() - _t, 3)
        _current_stage = "Step 7: 沙盒验证+Agent3修复"
        print("\n" + "=" * 60)
        print("[Pipeline Step 7/10] 沙盒验证 + Agent3 修复")
        print("=" * 60)

        _t = _time.time()

        new_funcs = blackboard.get("new_atomic_functions", [])

        if new_funcs:
            sandbox = FunctionSandbox(exec_timeout=15)
            agent3 = Agent3(**agent_kwargs)
            _all_agents.append(agent3)

            MAX_AGENT3_RETRIES = 2

            verified_functions: List[Dict[str, Any]] = []
            sandbox_results: List[Dict[str, Any]] = []

            for func_idx, func_info in enumerate(new_funcs):
                func_name = func_info.get("函数名", f"unknown_{func_idx}")
                func_code = func_info.get("代码", "")
                test_cases = func_info.get("测试用例", [])

                print(f"\n  --- 验证函数 [{func_idx + 1}/{len(new_funcs)}]: {func_name} ---")

                func_history: Dict[str, Any] = {
                    "函数名": func_name,
                    "attempts": [],
                    "final_status": "pending",
                    "final_code": func_code,
                }

                current_code = func_code
                current_test_cases = list(test_cases)
                passed = False

                for attempt in range(1 + MAX_AGENT3_RETRIES):
                    attempt_label = (
                        "原始代码" if attempt == 0
                        else f"Agent3 第{attempt}次修复"
                    )
                    print(f"  [{attempt_label}] 沙盒执行中...")

                    verify_result = sandbox.verify_function(
                        func_name, current_code, current_test_cases
                    )

                    attempt_record = {
                        "attempt": attempt,
                        "label": attempt_label,
                        "code": current_code,
                        "test_cases": current_test_cases,
                        "sandbox_result": {
                            "success": verify_result["success"],
                            "passed_tests": verify_result["passed_tests"],
                            "failed_tests": verify_result["failed_tests"],
                            "define_error": verify_result.get("define_error"),
                            "details": verify_result["details"],
                        },
                    }

                    if verify_result["success"]:
                        print(f"  [{attempt_label}] 全部 {verify_result['passed_tests']} "
                              f"个测试通过!")
                        attempt_record["agent3_needed"] = False
                        func_history["attempts"].append(attempt_record)
                        passed = True
                        break

                    error_parts = []
                    if verify_result.get("define_error"):
                        error_parts.append(
                            f"[函数定义错误]\n{verify_result['define_error']}"
                        )
                    for d in verify_result["details"]:
                        if not d["passed"]:
                            error_parts.append(
                                f"[测试用例 #{d['test_index']}] "
                                f"断言类型={d.get('assertion_type', '未知')}, "
                                f"断言={d.get('assertion', '')}, "
                                f"输入={d['input']}, "
                                f"实际={d.get('actual')}, "
                                f"错误={d.get('error')}"
                            )
                    error_message = "\n".join(error_parts)
                    print(f"  [{attempt_label}] 失败 — "
                          f"通过 {verify_result['passed_tests']}/"
                          f"{verify_result['total_tests']}")

                    if attempt < MAX_AGENT3_RETRIES and not ablation_wo_agent3:
                        print(f"  → 调用 Agent3 进行第{attempt + 1}次修复...")
                        try:
                            agent3.run(
                                blackboard,
                                error_message=error_message,
                                code_to_fix=current_code,
                            )
                            patched = blackboard.get("patched_code", "")
                            if patched and isinstance(patched, str) and patched.strip():
                                current_code = patched.strip()
                                attempt_record["agent3_needed"] = True
                                attempt_record["agent3_patched_code"] = current_code

                            patched_tests = blackboard.get("patched_test_cases")
                            if patched_tests and isinstance(patched_tests, list) and len(patched_tests) > 0:
                                current_test_cases = patched_tests
                                attempt_record["agent3_patched_test_cases"] = patched_tests

                            verification = blackboard.get("verification_result", {})
                            error_source = verification.get("问题分析", {}).get("错误来源", "")
                            if "断言" in error_source or "测试数据" in error_source:
                                print(f"  → Agent3 判断: 断言有误，已修正测试用例")
                            elif "两者" in error_source:
                                print(f"  → Agent3 判断: 代码和断言都有问题，均已修复")
                            else:
                                print(f"  → Agent3 返回了修复后的代码")

                            has_code_fix = patched and isinstance(patched, str) and patched.strip()
                            has_test_fix = patched_tests and isinstance(patched_tests, list) and len(patched_tests) > 0
                            if not has_code_fix and not has_test_fix:
                                print(f"  → Agent3 未返回有效修复，停止重试")
                                attempt_record["agent3_error"] = "Agent3未返回有效修复"
                                func_history["attempts"].append(attempt_record)
                                break
                        except Exception as e:
                            print(f"  → Agent3 调用出错: {e}")
                            attempt_record["agent3_needed"] = True
                            attempt_record["agent3_error"] = str(e)
                            func_history["attempts"].append(attempt_record)
                            break
                    elif ablation_wo_agent3:
                        print(f"  → [消融模式 w/o Agent3] 跳过 Agent3 修复（新增函数沙盒验证失败）")
                        attempt_record["agent3_needed"] = False
                        attempt_record["agent3_skipped"] = True
                    elif attempt >= MAX_AGENT3_RETRIES:
                        attempt_record["agent3_needed"] = False
                        print(f"  → 已达 Agent3 最大重试次数({MAX_AGENT3_RETRIES})，放弃该函数")

                    func_history["attempts"].append(attempt_record)

                if passed:
                    func_history["final_status"] = "verified"
                    func_history["final_code"] = current_code
                    func_history["final_test_cases"] = current_test_cases
                    verified_func = dict(func_info)
                    verified_func["代码"] = current_code
                    verified_func["测试用例"] = current_test_cases
                    verified_functions.append(verified_func)
                    print(f"  ✓ {func_name}: 验证通过")
                else:
                    func_history["final_status"] = "failed"
                    func_history["final_code"] = current_code
                    func_history["final_test_cases"] = current_test_cases
                    print(f"  ✗ {func_name}: 验证失败")

                sandbox_results.append(func_history)

            blackboard["sandbox_results"] = sandbox_results
            blackboard["verified_functions"] = verified_functions

            n_verified = len(verified_functions)
            n_total = len(new_funcs)
            print(f"\n  [沙盒验证汇总] {n_verified}/{n_total} 个函数通过验证")
            for sr in sandbox_results:
                status_icon = "✓" if sr["final_status"] == "verified" else "✗"
                n_attempts = len(sr["attempts"])
                print(f"    {status_icon} {sr['函数名']}: {sr['final_status']} "
                      f"(共 {n_attempts} 次尝试)")

            if enable_function_reuse and verified_functions:
                try:
                    from tool.atomatic_calculator.new.new_registry import (
                        register_new_function,
                        build_registry_entry_from_verified,
                    )
                    for vf in verified_functions:
                        name = vf.get("函数名")
                        code = vf.get("代码")
                        if not name or not code:
                            continue
                        entry = build_registry_entry_from_verified(vf)
                        try:
                            register_new_function(entry, code)
                            print(f"  [持久化] 已写入 new/ 并更新注册表: {name}")
                        except Exception as e:
                            print(f"  [持久化] 写入 {name} 失败: {e}")
                except ImportError as e:
                    print(f"  [持久化] 无法导入 new_registry: {e}")
        else:
            print("[Pipeline] 无新增函数，跳过沙盒验证")
            blackboard["sandbox_results"] = []
            blackboard["verified_functions"] = []

        _step_timings["step7_sandbox_verify"] = round(_time.time() - _t, 3)

        _current_stage = "Step 8: Agent2B-2-代码生成"
        print("\n" + "=" * 60)
        print("[Pipeline Step 8/10] Agent2B-2 - 代码生成器")
        print("=" * 60)

        _t = _time.time()

        try:
            format_for_agent2b = original_module("origin_registry").format_for_agent2b
            atomic_lib_doc_2b2 = format_for_agent2b()
        except ImportError:
            atomic_lib_path = original_path()
            atomic_lib_doc_2b2 = ""
            if os.path.exists(atomic_lib_path):
                with open(atomic_lib_path, "r", encoding="utf-8") as f:
                    atomic_lib_doc_2b2 = f.read().strip()
        if not atomic_lib_doc_2b2:
            atomic_lib_doc_2b2 = "暂无已有函数库"

        verified_funcs = blackboard.get("verified_functions", [])
        if enable_function_reuse:
            try:
                from tool.atomatic_calculator.new.new_registry import format_for_agent2b as format_new
                new_part = format_new()
                if new_part:
                    atomic_lib_doc_2b2 = atomic_lib_doc_2b2.rstrip() + "\n\n" + new_part
                    print(f"[Pipeline] 原子函数库已包含 new/ 下已注册的新增函数")
            except ImportError:
                pass
        elif verified_funcs:
            new_doc_lines = ["\n\n## 新增原子函数（已验证通过）", ""]
            for vf in verified_funcs:
                fname = vf.get("函数名", "unknown")
                fparams = vf.get("输入参数", [])
                ftype = vf.get("输出类型", "unknown")
                new_doc_lines.append(f"### {fname}")
                new_doc_lines.append(f"  功能: {vf.get('类型', '')} 函数")
                new_doc_lines.append(f"  调用: {fname}({', '.join(fparams)})")
                new_doc_lines.append(f"  输入参数:")
                for p in fparams:
                    new_doc_lines.append(f"    - {p}")
                new_doc_lines.append(f"  返回值: {ftype}")
                new_doc_lines.append(f"  注意: 直接通过函数名调用，不需要 calc. 前缀")
                new_doc_lines.append("")
            atomic_lib_doc_2b2 += "\n".join(new_doc_lines)
            print(f"[Pipeline] 原子函数库已包含 {len(verified_funcs)} 个新增函数")

        _mode_label = "顺序逐子命题" if agent2b2_mode == "parallel" else "批量一次性"
        print(f"[Pipeline] Agent2B-2 模式: {_mode_label} ({agent2b2_mode})")

        agent2b2 = Agent2B(mode="2b2", **agent_kwargs)
        agent2b2.run(
            blackboard,
            atomic_library_doc=atomic_lib_doc_2b2,
            agent2b2_mode=agent2b2_mode,
            check_each_sp_with_agent3=check_each_sp_with_agent3,
            agent_kwargs=agent_kwargs,
        )
        _all_agents.append(agent2b2)

        code_snippets = blackboard.get("code_snippets", {})
        execution_order = blackboard.get("execution_order", [])
        main_function = blackboard.get("main_function", {})
        dep_check = blackboard.get("dependency_check", {})

        print(f"[Pipeline] 代码片段: {len(code_snippets)} 个")
        print(f"[Pipeline] 执行顺序: {execution_order}")
        if dep_check:
            missing = dep_check.get("缺失", [])
            if missing:
                print(f"[Pipeline] 警告 — 依赖检查发现缺失: {missing}")

        _step_timings["step8_agent2b2"] = round(_time.time() - _t, 3)
        _current_stage = "Step 8.5: 字段完整性检查"
        _t = _time.time()
        dep_required_fields = dep_check.get("所需字段", []) if dep_check else []
        if dep_required_fields:
            normalized_data = blackboard.get("normalized_data", {})

            if is_multi_company and isinstance(normalized_data, dict):
                existing_fields: set = set()
                for code_key, sub in normalized_data.items():
                    if isinstance(sub, dict):
                        existing_fields.update(
                            k for k in sub.keys() if k != "dates"
                        )
            else:
                existing_fields = set(
                    k for k in normalized_data.keys() if k != "dates"
                )

            meta_cols = {"id", "stcode", "dt", "dates", "stock_name",
                         "company_name", "gics", "industry"}
            missing_fields = [
                f for f in dep_required_fields
                if f not in existing_fields and f not in meta_cols
            ]

            if missing_fields:
                print("\n" + "=" * 60)
                print("[Pipeline Step 8.5] 字段完整性检查 — 补查缺失字段")
                print("=" * 60)
                print(f"[Pipeline] 代码所需字段: {dep_required_fields}")
                print(f"[Pipeline] 已有字段:     {sorted(existing_fields)}")
                print(f"[Pipeline] 缺失字段:     {missing_fields}")

                stcode_list_for_sup = blackboard.get("stcode_list", [])
                date_range_for_sup = field_plan.get("查询时间", {})

                if stcode_list_for_sup and db_manager.is_connected:
                    try:
                        sup_sql, sup_params = DatabaseManager.build_sql_query(
                            stcode_list_for_sup, missing_fields, date_range_for_sup
                        )
                        print(f"[Pipeline] 补充查询 SQL: {sup_sql[:200]}...")
                        print(f"[Pipeline] 补充查询参数: {sup_params}")

                        sup_df = db_manager.execute_sql_query(sup_sql, sup_params)

                        if sup_df.empty:
                            print(f"[Pipeline] 补充查询返回空结果，缺失字段无法补全")
                        else:
                            print(f"[Pipeline] 补充查询返回 {len(sup_df)} 行")

                            sup_normalized = DataSerializer.serialize(
                                sup_df, missing_fields
                            )

                            if is_multi_company and isinstance(normalized_data, dict):
                                for code_key, sub_data in sup_normalized.items():
                                    if isinstance(sub_data, dict):
                                        if code_key in normalized_data and isinstance(
                                            normalized_data[code_key], dict
                                        ):
                                            for fk, fv in sub_data.items():
                                                if fk != "dates":
                                                    normalized_data[code_key][fk] = fv
                                        else:
                                            normalized_data[code_key] = sub_data
                            else:
                                for fk, fv in sup_normalized.items():
                                    if fk != "dates":
                                        normalized_data[fk] = fv

                            blackboard["normalized_data"] = normalized_data

                            sup_records = _dataframe_to_records_preserve_precision(sup_df)
                            existing_raw = blackboard.get("raw_query_result", [])
                            existing_raw.extend(sup_records)
                            blackboard["raw_query_result"] = existing_raw

                            if is_multi_company:
                                merged_fields: set = set()
                                for code_key, sub in normalized_data.items():
                                    if isinstance(sub, dict):
                                        merged_fields.update(
                                            k for k in sub.keys() if k != "dates"
                                        )
                            else:
                                merged_fields = set(
                                    k for k in normalized_data.keys()
                                    if k != "dates"
                                )
                            still_missing = [
                                f for f in missing_fields
                                if f not in merged_fields
                            ]
                            if still_missing:
                                print(f"[Pipeline] 警告: 补查后仍缺失字段: {still_missing}")
                            else:
                                print(f"[Pipeline] ✓ 字段补全成功，已补充: {missing_fields}")

                    except Exception as e:
                        print(f"[Pipeline] 补充查询出错: {e}")
                        import traceback
                        traceback.print_exc()
                else:
                    print(f"[Pipeline] 无法补充查询（数据库未连接或无股票代码）")
            else:
                print(f"\n[Pipeline] 字段完整性检查: 所有 {len(dep_required_fields)} 个字段均已具备")

        _step_timings["step8_5_field_check"] = round(_time.time() - _t, 3)
        _current_stage = "Step 9: 代码执行"
        print("\n" + "=" * 60)
        print("[Pipeline Step 9/10] 执行器 - 拼接代码并执行")
        print("=" * 60)

        _t = _time.time()

        code_parts: List[str] = []
        for sp_id in execution_order:
            snippet = code_snippets.get(sp_id, {})
            snippet_code = snippet.get("代码", "") if isinstance(snippet, dict) else ""
            if snippet_code and snippet_code.strip():
                code_parts.append(snippet_code.strip())

        main_code = main_function.get("代码", "") if isinstance(main_function, dict) else ""
        if main_code and main_code.strip():
            code_parts.append(main_code.strip())

        assembled_code = "\n\n".join(code_parts)
        try:
            rel = blackboard.get("analysis_result", {}).get("关系", {}) or {}
            raw_th = rel.get("原始阈值", None)
            norm_th = rel.get("阈值", None)
            threshold_unit = rel.get("阈值单位")
            if threshold_unit and norm_th is not None and isinstance(norm_th, (int, float)):
                th_str = repr(norm_th)
                for wrong_suffix in [" * 1e8", " * 1e4", " * 1e5", " * 1e6", " * 1e7"]:
                    wrong_phrase = th_str + wrong_suffix
                    if wrong_phrase in assembled_code:
                        assembled_code = assembled_code.replace(wrong_phrase, th_str)
                        print(f"[Pipeline] 检测到代码中错误的单位换算 {wrong_phrase}，已替换为阈值 {th_str}（数据已为{threshold_unit}，无需再乘）")

            if (
                raw_th is not None
                and norm_th is not None
                and isinstance(raw_th, (int, float))
                and isinstance(norm_th, (int, float))
                and raw_th != norm_th
            ):
                raw_str = repr(raw_th)
                norm_str = repr(norm_th)
                if raw_str in assembled_code:
                    print(f"[Pipeline] 检测到代码中使用原始阈值 {raw_str}，替换为归一化阈值 {norm_str}")
                    assembled_code = assembled_code.replace(raw_str, norm_str)
        except Exception:
            pass

        blackboard["assembled_code"] = assembled_code
        new_func_codes: List[str] = []
        new_func_names_to_bind: List[str] = []
        reused_new_function_counts: Dict[str, int] = {}
        new_verified_doc_for_agent3: str = ""
        if enable_function_reuse:
            try:
                from tool.atomatic_calculator.new.new_registry import (
                    increment_reuse_counts,
                    get_new_function_codes,
                    get_new_functions,
                )
                registered = get_new_functions()
                new_func_codes = list(get_new_function_codes())
                if isinstance(registered, dict):
                    new_func_names_to_bind.extend([str(k) for k in registered.keys() if isinstance(k, str) and k])
                if assembled_code and isinstance(registered, dict):
                    for fname in registered.keys():
                        if not isinstance(fname, str) or not fname:
                            continue
                        call_pat = re.compile(rf"(?<!def\s)\b{re.escape(fname)}\s*\(")
                        cnt = len(call_pat.findall(assembled_code))
                        if cnt > 0:
                            reused_new_function_counts[fname] = cnt
                    if reused_new_function_counts:
                        increment_reuse_counts(reused_new_function_counts)
                for vf in verified_funcs:
                    if vf.get("函数名") not in registered and vf.get("代码"):
                        new_func_codes.append(vf["代码"])
            except ImportError:
                new_func_codes = [vf["代码"] for vf in verified_funcs if vf.get("代码")]
        else:
            new_func_codes = [vf["代码"] for vf in verified_funcs if vf.get("代码")]

        new_func_names_to_bind.extend([vf.get("函数名") for vf in verified_funcs if vf.get("函数名")])
        new_func_names_to_bind = list(dict.fromkeys([str(x) for x in new_func_names_to_bind if isinstance(x, str) and x]))

        if enable_function_reuse and verified_funcs:
            try:
                from tool.atomatic_calculator.new.new_registry import (
                    build_registry_entry_from_verified as _build_entry,
                )
                lines = ["## 本轮新实现并验证通过的新增原子函数（可直接用 calc.<fn>(...) 调用）", ""]
                for vf in verified_funcs:
                    if not isinstance(vf, dict):
                        continue
                    name = vf.get("函数名")
                    if not name or not isinstance(name, str):
                        continue
                    entry = _build_entry(vf)
                    call_way = entry.get("调用方式", f"calc.{name}(...)")
                    inp = entry.get("输入参数") or {}
                    ret = (entry.get("返回值") or {}).get("类型", "")
                    lines.append(
                        f"- {call_way}  // 输入: ({', '.join(f'{k}: {v}' for k, v in inp.items())})  返回: {ret}"
                    )
                if len(lines) > 2:
                    new_verified_doc_for_agent3 = "\n".join(lines)
            except Exception:
                new_verified_doc_for_agent3 = ""

        blackboard["reused_new_function_counts"] = reused_new_function_counts
        blackboard["reused_new_function_names"] = sorted(reused_new_function_counts.keys())
        blackboard["reused_new_function_total_calls"] = int(sum(reused_new_function_counts.values()))
        if reused_new_function_counts:
            print(f"[Pipeline] 复用新增原子函数: {reused_new_function_counts}")
            print(f"[Pipeline] 新增原子函数复用总调用次数: {blackboard['reused_new_function_total_calls']}")

        if not assembled_code.strip():
            print("[Pipeline] 警告: 拼接后的代码为空，跳过执行")
            blackboard["execution_result"] = {
                "success": False, "result": None, "error": "拼接后代码为空"
            }
        else:
            print(f"[Pipeline] 拼接代码完成:")
            print(f"  - 代码片段: {len(code_parts)} 段")
            print(f"  - 新增函数: {len(new_func_codes)} 个 (已验证)")
            print(f"  - 代码总长度: {len(assembled_code)} 字符")

            AtomicCalculators = original_module("origin").AtomicCalculators
            calc = AtomicCalculators()

            normalized_data = blackboard.get("normalized_data", {})
            sandbox_exec = FunctionSandbox(exec_timeout=30)

            MAX_EXEC_RETRIES = 2
            agent3_exec = Agent3(**agent_kwargs)
            _all_agents.append(agent3_exec)
            current_code = assembled_code
            exec_result = None
            exec_history: List[Dict[str, Any]] = []

            for attempt in range(1 + MAX_EXEC_RETRIES):
                attempt_label = (
                    "原始代码" if attempt == 0
                    else f"Agent3 第{attempt}次修复"
                )
                print(f"\n  [{attempt_label}] 沙盒执行中...")

                exec_result = sandbox_exec.execute_pipeline_code(
                    assembled_code=current_code,
                    data=normalized_data,
                    calc_instance=calc,
                    new_func_codes=new_func_codes,
                    new_func_names=new_func_names_to_bind,
                )

                attempt_record = {
                    "attempt": attempt,
                    "label": attempt_label,
                    "success": exec_result["success"],
                    "error": exec_result.get("error"),
                }

                if exec_result["success"]:
                    print(f"  [{attempt_label}] 执行成功!")
                    exec_history.append(attempt_record)
                    break

                error_preview = (exec_result["error"] or "")[:300]
                print(f"  [{attempt_label}] 执行失败: {error_preview}...")

                if attempt < MAX_EXEC_RETRIES:
                    if ablation_wo_agent3:
                        print("  → [消融模式 w/o Agent3] 跳过主代码执行阶段的 Agent3 修复")
                        attempt_record["agent3_skipped"] = True
                        exec_history.append(attempt_record)
                        break
                    print(f"  → 调用 Agent3 进行第{attempt + 1}次修复...")
                    context_for_fix: Dict[str, Any] = {
                        "子命题": blackboard.get("subproblems", []),
                        "任务类型": blackboard.get("task_type", ""),
                    }
                    _norm = blackboard.get("normalized_data") or {}
                    _multi = blackboard.get("is_multi_company", False)
                    _stcode_map = Agent2B()._build_stcode_to_company(blackboard)
                    context_for_fix["可用数据结构"] = Agent2B._describe_data_schema(
                        _norm, _multi, _stcode_map
                    )
                    if new_func_codes:
                        context_for_fix["已验证新增函数签名"] = [
                            {"函数名": vf.get("函数名"), "输入参数": vf.get("输入参数")}
                            for vf in verified_funcs
                        ]
                    if enable_function_reuse:
                        try:
                            from tool.atomatic_calculator.new.new_registry import (
                                format_for_agent3_subset as format_new_for_agent3_subset,
                            )
                            suggested = blackboard.get("suggested_new_functions") or []
                            suggested_names: List[str] = []
                            if isinstance(suggested, list):
                                for it in suggested:
                                    if isinstance(it, dict) and it.get("函数名"):
                                        suggested_names.append(str(it.get("函数名")))
                                    elif isinstance(it, str):
                                        suggested_names.append(it)
                            new_lib_doc = format_new_for_agent3_subset(suggested_names)
                            if new_lib_doc:
                                context_for_fix["可用新增原子函数说明"] = new_lib_doc
                            if new_verified_doc_for_agent3:
                                context_for_fix["本轮新增原子函数说明"] = new_verified_doc_for_agent3
                        except ImportError:
                            pass
                    if blackboard.get("is_multi_company"):
                        _raw = blackboard.get("raw_query_result") or []
                        _mapping = {}
                        for _r in _raw:
                            if isinstance(_r, dict) and _r.get("stcode") and _r.get("company_name"):
                                _mapping[str(_r["stcode"])] = str(_r["company_name"])
                        if _mapping:
                            context_for_fix["公司代码与公司名称对应"] = _mapping

                    try:
                        agent3_exec.run(
                            blackboard,
                            error_message=exec_result["error"],
                            code_to_fix=current_code,
                            context=context_for_fix,
                        )
                        patched = blackboard.get("patched_code", "")
                        modified_funcs = blackboard.get("patched_modified_functions") or []
                        if patched and isinstance(patched, str) and patched.strip():
                            if modified_funcs and isinstance(modified_funcs, list) and len(modified_funcs) > 0:
                                from tool.code_utils import replace_functions_in_code
                                current_code = replace_functions_in_code(
                                    current_code, patched.strip(), modified_funcs
                                )
                                print(f"  → Agent3 返回了 {len(modified_funcs)} 个函数的修复，已局部替换: {modified_funcs}")
                            else:
                                current_code = patched.strip()
                                print(f"  → Agent3 返回了修复后的代码（全量替换）")
                            attempt_record["agent3_patched"] = True
                            attempt_record["agent3_patched_code"] = current_code
                        else:
                            print(f"  → Agent3 未返回有效修复，停止重试")
                            exec_history.append(attempt_record)
                            break
                    except Exception as e:
                        print(f"  → Agent3 调用出错: {e}")
                        attempt_record["agent3_error"] = str(e)
                        exec_history.append(attempt_record)
                        break
                else:
                    print(f"  → 已达最大重试次数({MAX_EXEC_RETRIES})，放弃执行")

                exec_history.append(attempt_record)

            blackboard["assembled_code"] = current_code
            blackboard["execution_history"] = exec_history
            blackboard["execution_result"] = {
                "success": exec_result["success"] if exec_result else False,
                "result": exec_result["result"] if exec_result else None,
                "error": exec_result["error"] if exec_result else "未执行",
            }

            if exec_result and exec_result["success"]:
                blackboard["final_answer_raw"] = exec_result["result"]
                print(f"\n  ✓ 最终计算结果: {exec_result['result']}")
            else:
                blackboard["final_answer_raw"] = None
                print(f"\n  ✗ 执行失败，无法获取最终答案")

        _step_timings["step9_executor"] = round(_time.time() - _t, 3)

        _current_stage = "Step 10: 最终答案"
        print("\n" + "=" * 60)
        print("[Pipeline Step 10/10] 最终答案")
        print("=" * 60)

        _t = _time.time()

        raw_result = blackboard.get("final_answer_raw")
        exec_success = blackboard.get("execution_result", {}).get("success", False)

        if exec_success and raw_result is not None:
            if isinstance(raw_result, bool):
                blackboard["final_answer"] = "是" if raw_result else "否"
                blackboard["answer_source"] = "code_execution"
                print(f"[Pipeline] ✓ 原始结果: {raw_result}")
                print(f"[Pipeline] ✓ 最终答案: {blackboard['final_answer']}")
            elif isinstance(raw_result, str) and raw_result.strip().lower() in ("true", "false"):
                blackboard["final_answer"] = "是" if raw_result.strip().lower() == "true" else "否"
                blackboard["answer_source"] = "code_execution"
                print(f"[Pipeline] ✓ 原始结果: {raw_result}")
                print(f"[Pipeline] ✓ 最终答案: {blackboard['final_answer']}")
            elif isinstance(raw_result, str) and raw_result.strip() in ("是", "否"):
                blackboard["final_answer"] = raw_result.strip()
                blackboard["answer_source"] = "code_execution"
                print(f"[Pipeline] ✓ 原始结果: {raw_result}")
                print(f"[Pipeline] ✓ 最终答案: {blackboard['final_answer']}")
            else:
                if ablation_wo_fallback:
                    print(
                        f"[Pipeline] 代码执行结果为非是/否 [消融模式 w/o Fallback] 直接判错: {raw_result!r}"
                    )
                    blackboard["final_answer"] = "否"
                    blackboard["answer_source"] = "failed_no_fallback"
                else:
                    print(f"[Pipeline] 代码执行结果为非是/否: {raw_result}，启用兜底 Agent 生成最终答案（仅输出是/否）...")
                    try:
                        agent_fallback = AgentFallback(**agent_kwargs)
                        agent_fallback.run(
                            blackboard,
                            question=question,
                            execution_result_raw=raw_result,
                            pipeline=pipeline,
                        )
                        _all_agents.append(agent_fallback)
                        blackboard["answer_source"] = "fallback_llm"
                        print(f"[Pipeline] ✓ 兜底完成，最终答案: {blackboard.get('final_answer', '?')}")
                    except Exception as fb_err:
                        print(f"[Pipeline] ✗ 兜底推理失败: {fb_err}")
                        blackboard["final_answer"] = "否"
                        blackboard["answer_source"] = "failed"
        else:
            exec_error = blackboard.get("execution_result", {}).get("error", "未知错误")
            if ablation_wo_fallback:
                print(f"[Pipeline] ✗ 代码执行失败 [消融模式 w/o Fallback] 直接判错")
                print(f"[Pipeline]   失败原因: {str(exec_error)[:200]}")
                blackboard["final_answer"] = "否"
                blackboard["answer_source"] = "failed_no_fallback"
            else:
                print(f"[Pipeline] ✗ 代码执行失败，启用兜底推理...")
                print(f"[Pipeline]   失败原因: {str(exec_error)[:200]}")

                try:
                    agent_fallback = AgentFallback(**agent_kwargs)
                    agent_fallback.run(
                        blackboard,
                        question=question,
                        error_info=str(exec_error),
                        pipeline=pipeline,
                    )
                    _all_agents.append(agent_fallback)
                    blackboard["answer_source"] = "fallback_llm"
                    print(f"[Pipeline] ✓ 兜底推理完成，最终答案: {blackboard.get('final_answer', '?')}")
                except Exception as fb_err:
                    print(f"[Pipeline] ✗ 兜底推理也失败: {fb_err}")
                    blackboard["final_answer"] = f"执行失败且兜底推理失败: {exec_error}"
                    blackboard["answer_source"] = "failed"

        _step_timings["step10_final_answer"] = round(_time.time() - _t, 3)

    except Exception as pipeline_error:
        import traceback as _tb
        _step_timings[f"error_at_{_current_stage}"] = round(_time.time() - _pipeline_t0, 3)

        error_str = f"[{_current_stage}] {pipeline_error}"
        print(f"\n{'!' * 60}")
        print(f"[Pipeline] 流水线在 {_current_stage} 阶段发生异常:")
        print(f"  {error_str}")
        _tb.print_exc()
        print(f"{'!' * 60}")

        blackboard["pipeline_error"] = error_str
        blackboard["pipeline_error_stage"] = _current_stage

        if ablation_wo_fallback:
            print("\n[Pipeline] [消融模式 w/o Fallback] 流水线异常，跳过全局兜底推理")
            blackboard["final_answer"] = "否"
            blackboard["final_answer_raw"] = None
            blackboard["answer_source"] = "failed_no_fallback"
        else:
            print(f"\n[Pipeline] 启用 AgentFallback 兜底推理...")
            try:
                agent_fallback = AgentFallback(**agent_kwargs)
                agent_fallback.run(
                    blackboard,
                    question=question,
                    error_info=error_str,
                    pipeline=pipeline,
                )
                _all_agents.append(agent_fallback)
                blackboard["answer_source"] = "fallback_llm"
                print(f"[Pipeline] ✓ 兜底推理完成，最终答案: {blackboard.get('final_answer', '?')}")
            except Exception as fb_err:
                print(f"[Pipeline] ✗ 兜底推理也失败: {fb_err}")
                blackboard["final_answer"] = "无法判断"
                blackboard["final_answer_raw"] = None
                blackboard["answer_source"] = "failed"

    _total_elapsed = round(_time.time() - _pipeline_t0, 3)
    _step_timings["total"] = _total_elapsed

    _per_agent_usage = [ag.get_token_usage() for ag in _all_agents]
    _total_input_tokens = sum(u["input_tokens"] for u in _per_agent_usage)
    _total_output_tokens = sum(u["output_tokens"] for u in _per_agent_usage)
    _total_tokens = _total_input_tokens + _total_output_tokens
    _total_llm_latency = sum(u["latency_ms"] for u in _per_agent_usage)

    blackboard["pipeline_timing"] = _step_timings
    blackboard["token_usage"] = {
        "total_input_tokens": _total_input_tokens,
        "total_output_tokens": _total_output_tokens,
        "total_tokens": _total_tokens,
        "total_llm_latency_ms": round(_total_llm_latency, 1),
        "per_agent": _per_agent_usage,
    }

    print("\n" + "=" * 60)
    print("[Pipeline] 流水线执行完成!")
    print("=" * 60)
    print(f"  blackboard 包含的键: {list(blackboard.keys())}")
    print(f"  final_answer: {blackboard.get('final_answer', '(未生成)')}")
    print(f"  answer_source: {blackboard.get('answer_source', '(无)')}")
    print(f"  总耗时: {_total_elapsed:.1f}s")
    print(f"  Token 使用: 输入={_total_input_tokens}, 输出={_total_output_tokens}, "
          f"合计={_total_tokens}")

    return blackboard