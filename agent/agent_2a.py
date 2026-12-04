"""
Agent2A：逻辑分解器（Logical Decomposer）

职责：
  1. 问题建模 —— 将问题拆解为原子级可计算子命题
  2. 序列依赖分析 —— 标注subproblem之间的依赖
  3. 建议新增函数识别 —— 识别值得封装的计算逻辑
  4. 数据需求检查

输入：Agent1 的 field_plan、原子计算器API列表
输出：子命题（subproblems）、建议新增函数列表
黑板写入：task_type, subproblems, suggested_new_functions, missing_requirements
"""

import sys
import os
import json
from tool.evaluation_run import original_module
from typing import Any, Dict, List

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_2a_prompt import (
    agent_2a_prompt,
    agent_2a_whole_plan_prompt,
    agent_2a_whole_plan_logic_and_suggest_functions_prompt,
    agent_2a_interface_fix_prompt,
)
from prompt.agent_2a_power_prompt import (
    agent_2a_power_prompt,
    agent_2a_power_whole_plan_prompt,
    agent_2a_power_whole_plan_logic_and_suggest_functions_prompt,
    agent_2a_power_interface_fix_prompt,
)
from agent.base_agent import BaseAgent


class Agent2A(BaseAgent):
    """逻辑分解器：将问题拆解为可独立计算的原子子命题"""

    name = "Agent2A-逻辑分解器"

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行逻辑分解

        Args:
            blackboard: 全局黑板，需包含 field_plan（由Agent1写入）
            **kwargs:
                available_atomic_capabilities (str | list, optional):
                    可用的原子计算能力列表（如 ["加法","减法","取最新值",...]）。
                    如果不提供，则使用默认的基础能力列表。

        Returns:
            Dict: 包含 task_type, subproblems, suggested_new_functions 等
        """
        # 读取Agent0和Agent1的输出
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result")
        # 允许 analysis_result / field_plan 为空 dict（消融模式可能刻意置空），但不允许缺失(None)
        if analysis_result is None:
            raise ValueError(f"[{self.name}] 黑板中缺少 analysis_result，请先运行Agent0")

        field_plan = self.read_from_blackboard(blackboard, "field_plan")
        if field_plan is None:
            raise ValueError(f"[{self.name}] 黑板中缺少 field_plan，请先运行Agent1")

        question = self.read_from_blackboard(blackboard, "question", "")
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")

        # 准备原子能力列表（从注册表加载）
        available = kwargs.get("available_atomic_capabilities")
        if available is None:
            try:
                format_for_agent2a = original_module("origin_registry").format_for_agent2a
                available = format_for_agent2a()
            except ImportError:
                # 回退：使用简单列表
                available = json.dumps([
                    "取最新值", "取序列", "加法", "减法", "乘法", "除法",
                    "平均值", "标准差", "最大值", "最小值", "求和",
                    "斜率", "大于", "小于", "等于", "逻辑与", "逻辑或",
                ], ensure_ascii=False)
        if isinstance(available, list):
            available = json.dumps(available, ensure_ascii=False)

        # 多公司时：从 raw_query_result 构建 股票代码->公司名称 映射，供子命题描述中正确引用公司
        stcode_mapping_str = "（单公司，无此信息）"
        if self.read_from_blackboard(blackboard, "is_multi_company", False):
            raw = blackboard.get("raw_query_result") or []
            mapping_parts = []
            seen = set()
            for row in raw:
                if not isinstance(row, dict):
                    continue
                stcode = row.get("stcode")
                company_name = row.get("company_name")
                if stcode and company_name and stcode not in seen:
                    seen.add(stcode)
                    mapping_parts.append(f"{stcode}: {company_name}")
            if mapping_parts:
                stcode_mapping_str = (
                    "**多公司问题 - normalized_data 中公司代码与公司名称对应**（子命题描述中引用公司时请用此映射）：\n"
                    + ", ".join(mapping_parts)
                )

        # 构建prompt（使用 replace 避免 JSON 示例中的花括号被误解析）
        whole_plan = kwargs.get("whole_plan", False)
        whole_plan_suggest_functions = kwargs.get(
            "whole_plan_suggest_functions", False
        )
        if whole_plan:
            if pipeline == "power":
                prompt_template = (
                    agent_2a_power_whole_plan_logic_and_suggest_functions_prompt
                    if whole_plan_suggest_functions
                    else agent_2a_power_whole_plan_prompt
                )
            else:
                prompt_template = (
                    agent_2a_whole_plan_logic_and_suggest_functions_prompt
                    if whole_plan_suggest_functions
                    else agent_2a_whole_plan_prompt
                )
        else:
            prompt_template = agent_2a_power_prompt if pipeline == "power" else agent_2a_prompt
        analysis_result_str = json.dumps(analysis_result, ensure_ascii=False, indent=2)
        field_plan_str = json.dumps(field_plan, ensure_ascii=False, indent=2)
        prompt = prompt_template.replace(
            "{question}", question
        ).replace(
            "{analysis_result}", analysis_result_str
        ).replace(
            "{field_plan}", field_plan_str
        ).replace(
            "{available_atomic_capabilities}", available
        ).replace(
            "{stcode_to_company_mapping}", stcode_mapping_str
        )

        # 调用LLM + 解析JSON（带重试 + LLM修复）
        if whole_plan:
            print(f"[{self.name}] 正在整体规划（不分解子命题）...")
        else:
            print(f"[{self.name}] 正在分解子命题...")
        parsed = self.call_llm_and_parse(prompt)

        # 写入黑板
        self.write_to_blackboard(blackboard, "task_type", parsed.get("任务类型"))
        self.write_to_blackboard(blackboard, "subproblems", parsed.get("子命题"))
        self.write_to_blackboard(blackboard, "suggested_new_functions", parsed.get("建议新增函数"))
        self.write_to_blackboard(blackboard, "missing_requirements", parsed.get("缺失需求"))
        if parsed.get("原子命题映射") is not None:
            blackboard["原子命题映射"] = parsed.get("原子命题映射")
        print(f"[{self.name}] ✓ {'整体规划' if whole_plan else '逻辑分解'}完成，已写入 blackboard")

        return parsed

    def run_fix_interface(
        self, blackboard: Dict[str, Any], interface_issues: List[Dict[str, Any]], **kwargs
    ) -> Dict[str, Any]:
        """
        根据接口检查问题修正子命题的 输入.格式/输出.格式，并更新 blackboard。

        Args:
            blackboard: 全局黑板，需包含 subproblems、task_type、suggested_new_functions 等
            interface_issues: check_interface_consistency 返回的问题列表

        Returns:
            修正后的解析结果（含 任务类型、子命题、建议新增函数、原子命题映射）
        """
        from tool.check_agent2a_interface import format_issues_for_agent2a

        subproblems = blackboard.get("subproblems") or []
        task_type = blackboard.get("task_type", "未知")
        suggested = blackboard.get("suggested_new_functions") or []
        mapping = blackboard.get("原子命题映射") or {}

        current_plan = json.dumps(
            {
                "任务类型": task_type,
                "子命题": subproblems,
                "建议新增函数": suggested,
                "原子命题映射": mapping,
            },
            ensure_ascii=False,
            indent=2,
        )
        issues_text = format_issues_for_agent2a(interface_issues)

        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")
        interface_fix_template = (
            agent_2a_power_interface_fix_prompt if pipeline == "power" else agent_2a_interface_fix_prompt
        )

        prompt = interface_fix_template.replace(
            "{current_plan}", current_plan
        ).replace("{interface_issues}", issues_text)

        print(f"[{self.name}] 正在根据接口检查结果修正子命题...")
        parsed = self.call_llm_and_parse(prompt)

        self.write_to_blackboard(blackboard, "task_type", parsed.get("任务类型"))
        self.write_to_blackboard(blackboard, "subproblems", parsed.get("子命题"))
        self.write_to_blackboard(blackboard, "suggested_new_functions", parsed.get("建议新增函数"))
        if parsed.get("原子命题映射") is not None:
            blackboard["原子命题映射"] = parsed.get("原子命题映射")
        print(f"[{self.name}] ✓ 接口修正完成，已更新 blackboard")

        return parsed
