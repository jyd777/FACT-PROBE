"""
Agent1：字段与时间规划器（Field & Time Planner）

职责：
  1. 字段匹配与映射 —— 根据指标名称匹配数据库字段
  2. 时间范围规划 —— 解析/扩展查询时间
  3. 字段合规检查 —— 确认字段存在且类型正确
  4. 查询准备 —— 生成待查询列表
  5. 错误容忍与提示

输入：Agent0 输出的 analysis_result、数据库字段说明文档
输出：字段选择结果、时间范围、字段间关联逻辑
黑板写入：field_plan
"""

import sys
import os
import difflib
from typing import Any, Dict, List, Set

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_1_prompt import agent_1_prompt
from prompt.agent_1_power_prompt import agent_1_power_prompt
from prompt.agent_1_repair_prompt import agent_1_repair_prompt
from agent.base_agent import BaseAgent
from database_info import FIELD_MEANINGS
from tool.database_manage import DatabaseManager as _PowerDB
from tool.database_manage import build_power_schema_text_for_agent
from tool.power_pipeline_context import device_names_for_table


class Agent1(BaseAgent):
    """字段与时间规划器：根据分析需求确定查询字段和时间范围"""

    name = "Agent1-字段规划器"

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行字段与时间规划

        Args:
            blackboard: 全局黑板，需包含 analysis_result（由Agent0写入）
            **kwargs:
                schema_documentation (str, optional): 自定义的数据库字段说明文档。
                    如果不提供，则使用 database_info.FIELD_MEANINGS 自动生成。

        Returns:
            Dict: field_plan 字段规划结果
        """
        # 读取Agent0的输出
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result")
        if not analysis_result:
            raise ValueError(f"[{self.name}] 黑板中缺少 analysis_result，请先运行Agent0")
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")

        # 准备数据库字段说明
        schema_documentation = kwargs.get("schema_documentation")
        if not schema_documentation:
            # 自动从 FIELD_MEANINGS 生成说明文档
            schema_lines = []
            for field, meaning in FIELD_MEANINGS.items():
                schema_lines.append(f"- {field}: {meaning}")
            schema_documentation = "\n".join(schema_lines)

        # 构建prompt（使用 replace 避免 JSON 示例中的花括号被误解析）
        import json
        analysis_str = json.dumps(analysis_result, ensure_ascii=False, indent=2)
        object_formulas = analysis_result.get("客体公式", [])
        object_formulas_str = json.dumps(object_formulas, ensure_ascii=False, indent=2)
        question = self.read_from_blackboard(blackboard, "question", "")
        # 第一阶段：不给 Agent1 客体公式，先判断 direct / calculable
        prompt = agent_1_prompt.replace(
            "{question}", question
        ).replace(
            "{analysis_result}", analysis_str
        ).replace(
            "{object_formulas}", "[]"
        ).replace(
            "{schema_documentation}", schema_documentation
        )

        # 调用LLM + 解析JSON（带重试 + LLM修复）
        if pipeline == "power":
            qa_ctx = self.read_from_blackboard(blackboard, "qa_context", {}) or {}
            if not isinstance(qa_ctx, dict):
                qa_ctx = {}
            physical_table = _PowerDB._power_physical_table_from_qa(qa_ctx)
            if not physical_table:
                raise ValueError(
                    f"[{self.name}] pipeline=power：黑板 qa_context 中缺少物理表名（mysql_data.table 或 table）"
                )
            schema_documentation = build_power_schema_text_for_agent(physical_table)
            device_name_hint = self.read_from_blackboard(blackboard, "agent1_device_name_hint", "") or ""
            if not isinstance(device_name_hint, str):
                device_name_hint = ""
            prompt = (
                agent_1_power_prompt.replace("{physical_table}", physical_table)
                .replace("{schema_documentation}", schema_documentation)
                .replace("{analysis_result}", analysis_str)
                .replace("{question}", question)
                .replace("{device_name_validation_hint}", device_name_hint)
            )
            print(
                f"[{self.name}] pipeline=power_models：结合 Agent0 与表 `{physical_table}` 解析设备、字段与小时级时间窗..."
            )
            parsed = self.call_llm_and_parse(prompt)
            parsed = self._normalize_power_field_plan(parsed, physical_table)
        else:
            print(f"[{self.name}] 正在规划字段与时间范围（阶段1：先判 direct/calculable）...")
            parsed = self.call_llm_and_parse(prompt)
            parsed = self._enforce_direct_calculable_policy(parsed, object_formulas)

        # 第二阶段：仅当存在 calculable 时，再参考 Agent0 客体公式微调 calculable 条目
        has_calculable = self._has_calculable_items(parsed)
        if pipeline != "power" and has_calculable and object_formulas:
            print(f"[{self.name}] 检测到 calculable 条目，进入阶段2（参考客体公式补充 calculable）...")
            phase2_prompt = self._build_calculable_refine_prompt(
                question=question,
                analysis_result=analysis_result,
                field_plan=parsed,
                object_formulas=object_formulas,
                schema_documentation=schema_documentation,
            )
            refined = self.call_llm_and_parse(phase2_prompt)
            parsed = self._merge_phase2_refined_plan(base_plan=parsed, refined_plan=refined)
            parsed = self._enforce_direct_calculable_policy(parsed, object_formulas)

        # 写入黑板
        self.write_to_blackboard(blackboard, "field_plan", parsed)
        print(f"[{self.name}] ✓ 字段规划完成，已写入 blackboard['field_plan']")

        return parsed

    @staticmethod
    def _best_match_power_device_name(name: str, candidates: List[str]) -> str:
        """在装置清单中为 name 选一个最相近项，优先“包含关系”的最长匹配。"""
        target = (name or "").strip()
        if not target or not candidates:
            return target

        best = target
        best_score = (-1, -1, -1.0)
        tl = target.lower()
        for c in candidates:
            cand = str(c).strip()
            if not cand:
                continue
            cl = cand.lower()
            contains_len = 0
            contains_flag = 0
            if cl in tl:
                contains_flag = 1
                contains_len = len(cand)
            elif tl in cl:
                contains_flag = 1
                contains_len = len(target)
            ratio = difflib.SequenceMatcher(None, tl, cl).ratio()
            score = (contains_flag, contains_len, ratio)
            if score > best_score:
                best_score = score
                best = cand
        return best

    @staticmethod
    def _normalize_power_field_plan(parsed: Dict[str, Any], physical_table: str) -> Dict[str, Any]:
        """
        规范化电力 Agent1 输出：device_names、查询时间中的日期与小时边界。
        physical_table 仅用于校验上下文一致性（可选日志），不写入 parsed。
        """
        if not isinstance(parsed, dict):
            raise ValueError("[Agent1] power 分支期望 LLM 输出 JSON 对象(dict)")

        out = dict(parsed)
        dns = out.get("device_names")
        devices: List[str] = []
        if isinstance(dns, str) and dns.strip():
            devices = [dns.strip()]
        elif isinstance(dns, list):
            devices = [str(x).strip() for x in dns if x is not None and str(x).strip()]
        dev_alt = out.get("设备")
        if not devices and isinstance(dev_alt, str) and dev_alt.strip():
            devices = [dev_alt.strip()]
        elif not devices and isinstance(dev_alt, list):
            devices = [str(x).strip() for x in dev_alt if x is not None and str(x).strip()]
        out["device_names"] = devices

        reqs = out.get("字段需求")
        if not isinstance(reqs, list) or not reqs:
            raise ValueError("[Agent1] power：字段需求 不能为空")

        qt = out.get("查询时间")
        if not isinstance(qt, dict):
            qt = {}
        t0 = qt.get("开始时间") or qt.get("start_datetime")
        t1 = qt.get("结束时间") or qt.get("end_datetime")
        s0 = str(t0).strip() if t0 else ""
        s1 = str(t1).strip() if t1 else ""
        if s0:
            qt["开始时间"] = s0
        if s1:
            qt["结束时间"] = s1
        if s0 and not (qt.get("开始日期") or qt.get("start_date")):
            qt["开始日期"] = s0[:10]
        if s1 and not (qt.get("结束日期") or qt.get("end_date")):
            qt["结束日期"] = s1[:10]
        out["查询时间"] = qt

        if not devices:
            raise ValueError("[Agent1] power：device_names 不能为空（请从问题中解析设备全称）")
        if physical_table:
            valid_devices = device_names_for_table(physical_table)
            valid_set = {str(x).strip() for x in valid_devices if str(x).strip()}
            if valid_set:
                corrected: List[str] = []
                for d in devices:
                    if d in valid_set:
                        corrected.append(d)
                        continue
                    # 不在清单中时，按“最长匹配”纠正到清单标准名
                    m = Agent1._best_match_power_device_name(d, valid_devices)
                    corrected.append(m if m else d)
                # 去重保序
                seen = set()
                corrected = [x for x in corrected if x and not (x in seen or seen.add(x))]
                out["device_names"] = corrected
                devices = corrected

        return out

    @staticmethod
    def _has_calculable_items(field_plan: Dict[str, Any]) -> bool:
        reqs = field_plan.get("字段需求")
        if not isinstance(reqs, list):
            return False
        for item in reqs:
            if not isinstance(item, dict):
                continue
            status = str(item.get("状态") or "").strip().lower()
            calc_desc = str(item.get("计算说明") or "").strip().lower()
            if status == "calculable" or (calc_desc not in ("", "direct")):
                return True
        return False

    @staticmethod
    def _build_calculable_refine_prompt(
        question: str,
        analysis_result: Dict[str, Any],
        field_plan: Dict[str, Any],
        object_formulas: List[Any],
        schema_documentation: str,
    ) -> str:
        import json
        return (
            "你是金融数据库字段规划专家。现在做第二阶段微调：\n"
            "目标：仅针对 field_plan 中状态为 calculable 的条目，参考“客体常见计算公式”补充/修正所需字段与计算说明。\n"
            "硬性要求：\n"
            "1) direct 条目必须保持不变，不得改字段、不改计算说明；\n"
            "2) 查询时间保持不变；\n"
            "3) 输出结构与原 field_plan 一致，仅输出 JSON。\n\n"
            f"原始问题：{question}\n\n"
            f"Agent0分析：{json.dumps(analysis_result, ensure_ascii=False, indent=2)}\n\n"
            f"客体常见计算公式：{json.dumps(object_formulas, ensure_ascii=False, indent=2)}\n\n"
            f"数据库字段说明：{schema_documentation}\n\n"
            f"当前 field_plan：{json.dumps(field_plan, ensure_ascii=False, indent=2)}\n\n"
            "请输出微调后的 field_plan(JSON)："
        )

    @staticmethod
    def _merge_phase2_refined_plan(base_plan: Dict[str, Any], refined_plan: Dict[str, Any]) -> Dict[str, Any]:
        """
        只吸收 refined 中 calculable 条目的更新；direct 与 查询时间沿用 base。
        """
        base_reqs = base_plan.get("字段需求")
        ref_reqs = refined_plan.get("字段需求") if isinstance(refined_plan, dict) else None
        if not isinstance(base_reqs, list) or not isinstance(ref_reqs, list):
            return base_plan

        ref_by_name: Dict[str, Dict[str, Any]] = {}
        for r in ref_reqs:
            if isinstance(r, dict):
                name = str(r.get("原始指标") or "").strip()
                if name:
                    ref_by_name[name] = r

        merged_reqs: List[Dict[str, Any]] = []
        for b in base_reqs:
            if not isinstance(b, dict):
                continue
            name = str(b.get("原始指标") or "").strip()
            status = str(b.get("状态") or "").strip().lower()
            if status == "direct":
                merged_reqs.append(b)
                continue
            candidate = ref_by_name.get(name)
            merged_reqs.append(candidate if isinstance(candidate, dict) else b)

        out = dict(base_plan)
        out["字段需求"] = merged_reqs
        return out

    def _enforce_direct_calculable_policy(
        self,
        field_plan: Dict[str, Any],
        object_formulas: List[Any],
    ) -> Dict[str, Any]:
        """
        兜底策略：
        1) 若某条为 direct，强制计算说明=direct，且只保留一个字段；
        2) 若某条为 calculable 且计算说明为空/仍为 direct，则尝试回填 Agent0 客体公式。
        """
        reqs = field_plan.get("字段需求")
        if not isinstance(reqs, list):
            return field_plan

        formula_map: Dict[str, str] = {}
        for x in object_formulas or []:
            if not isinstance(x, dict):
                continue
            name = str(x.get("名称") or "").strip()
            formula = x.get("常见计算公式")
            if name and isinstance(formula, str) and formula.strip() and formula.strip().lower() != "null":
                formula_map[name] = formula.strip()

        for item in reqs:
            if not isinstance(item, dict):
                continue
            status = str(item.get("状态") or "").strip().lower()
            calc_desc = str(item.get("计算说明") or "").strip()
            fields = item.get("所需字段")

            if status == "direct" or calc_desc.lower() == "direct":
                item["状态"] = "direct"
                item["计算说明"] = "direct"
                if isinstance(fields, list) and len(fields) > 1:
                    item["所需字段"] = fields[:1]
                continue

            if status == "calculable":
                if (not calc_desc) or (calc_desc.lower() == "direct"):
                    obj_name = str(item.get("原始指标") or "").strip()
                    if obj_name and obj_name in formula_map:
                        item["计算说明"] = formula_map[obj_name]

        field_plan["字段需求"] = reqs
        return field_plan

    # ------------------------------------------------------------------
    # 字段修复：当初次规划中存在数据库中不存在的字段时，尝试生成替代方案
    # ------------------------------------------------------------------
    def repair_fields(self, blackboard: Dict[str, Any], missing_fields: Set[str], **kwargs) -> Dict[str, Any]:
        """
        在现有 field_plan 基础上，针对 missing_fields 进行字段修复。

        Args:
            blackboard: 全局黑板，需包含 analysis_result 和 field_plan
            missing_fields: 当前在数据库中不存在的字段名集合

        Returns:
            Dict: 更新后的 field_plan
        """
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result")
        field_plan = self.read_from_blackboard(blackboard, "field_plan")
        if not analysis_result or not field_plan:
            raise ValueError(f"[{self.name}] 无法执行字段修复：缺少 analysis_result 或 field_plan")

        # 准备数据库字段说明
        schema_documentation = kwargs.get("schema_documentation")
        if not schema_documentation:
            schema_lines = []
            for field, meaning in FIELD_MEANINGS.items():
                schema_lines.append(f"- {field}: {meaning}")
            schema_documentation = "\n".join(schema_lines)

        import json
        analysis_str = json.dumps(analysis_result, ensure_ascii=False, indent=2)
        field_plan_str = json.dumps(field_plan, ensure_ascii=False, indent=2)
        missing_fields_str = json.dumps(sorted(list(missing_fields)), ensure_ascii=False)
        question = self.read_from_blackboard(blackboard, "question", "")

        prompt = agent_1_repair_prompt.replace(
            "{question}", question
        ).replace(
            "{analysis_result}", analysis_str
        ).replace(
            "{field_plan}", field_plan_str
        ).replace(
            "{schema_documentation}", schema_documentation
        ).replace(
            "{missing_fields}", missing_fields_str
        )

        print(f"[{self.name}] 检测到 {len(missing_fields)} 个不存在的字段，正在尝试修复...")
        repaired = self.call_llm_and_parse(prompt)

        # 更新 blackboard 中的 field_plan
        self.write_to_blackboard(blackboard, "field_plan", repaired)
        print(f"[{self.name}] ✓ 字段修复完成，已更新 blackboard['field_plan']")

        return repaired

