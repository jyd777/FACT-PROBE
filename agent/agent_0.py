"""
Agent0：需求分析器（Requirement Analyzer）

职责：
  1. 关键词识别 —— 主体、客体、关系/动作、限定条件、修饰限定词
  2. 关注点生成 —— 供后续Agent参考

输入：原始问题文本（question）
输出：结构化需求分析对象（semantic_parse）
黑板写入：analysis_result
"""

import sys
import os
from typing import Any, Dict, List
import json

# 使prompt目录可导入
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_0_prompt import agent_0_prompt
from prompt.agent_0_power_prompt import agent_0_power_prompt
from prompt.agent_0_object_formula_prompt import (
    agent_0_object_formula_prompt,
    agent_0_object_formula_power_prompt,
)
from agent.base_agent import BaseAgent


class Agent0(BaseAgent):
    """需求分析器：将用户自然语言问题转化为结构化分析需求"""

    name = "Agent0-需求分析器"

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行需求分析

        Args:
            blackboard: 全局黑板
            **kwargs:
                question (str): 用户的原始问题文本（必须提供）

        Returns:
            Dict: analysis_result 结构化分析对象
        """
        question = kwargs.get("question")
        if not question:
            raise ValueError(f"[{self.name}] 缺少必要参数: question")
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")

        # 构建prompt（使用 replace 避免 JSON 示例中的花括号被误解析）
        if pipeline == "power":
            prompt = agent_0_power_prompt.replace("{question}", question)
            print(f"[{self.name}] pipeline=power_models：电力需求分析（含小时级时间语义）: {question[:80]}...")
            parsed = self.call_llm_and_parse(prompt)
            parsed = self._normalize_power_analysis_result(parsed)
        else:
            prompt = agent_0_prompt.replace("{question}", question)
            # 调用LLM + 解析JSON（带重试 + LLM修复）
            print(f"[{self.name}] 正在分析问题: {question[:80]}...")
            parsed = self.call_llm_and_parse(prompt)

        # 后处理：确保非阈值比较时，阈值相关字段为 null
        parsed = self._normalize_threshold_fields(parsed)

        # 二次步骤：针对客体名称单独生成“常见计算公式”，降低一次性解析误差
        formulas = self._extract_object_formulas(
            question=question,
            analysis_result=parsed,
            pipeline=pipeline,
        )
        parsed["客体公式"] = formulas

        # 写入黑板
        self.write_to_blackboard(blackboard, "analysis_result", parsed)
        print(f"[{self.name}] ✓ 需求分析完成，已写入 blackboard['analysis_result']")

        return parsed

    def _extract_object_formulas(
        self,
        question: str,
        analysis_result: Dict[str, Any],
        pipeline: str = "finance",
    ) -> Any:
        """
        基于 analysis_result 中的客体名称，单独调用一次 LLM 生成常见计算公式。
        失败时返回空列表，不阻塞主流程。
        """
        objects = analysis_result.get("客体") or []
        if not isinstance(objects, list) or not objects:
            return []

        objects_json = json.dumps(objects, ensure_ascii=False, indent=2)
        prompt_tpl = (
            agent_0_object_formula_power_prompt
            if pipeline == "power"
            else agent_0_object_formula_prompt
        )
        prompt = prompt_tpl.replace(
            "{question}", question
        ).replace(
            "{objects_json}", objects_json
        )

        try:
            print(f"[{self.name}] 正在补充客体常见计算公式...")
            formula_result = self.call_llm_and_parse(prompt)
            formula_list = formula_result.get("客体公式") if isinstance(formula_result, dict) else None
            if isinstance(formula_list, list):
                print(f"[{self.name}] ✓ 已补充客体公式: {len(formula_list)} 条")
                return formula_list
        except Exception as e:
            print(f"[{self.name}] 客体公式补充失败（已忽略，不影响主流程）: {e}")

        return []

    @staticmethod
    def _normalize_power_analysis_result(parsed: Dict[str, Any]) -> Dict[str, Any]:
        """电力 JSON：去掉股票「代码」键；整理 device_names 与 device_name。"""
        if not isinstance(parsed, dict):
            return parsed
        sub = parsed.get("主体")
        if isinstance(sub, dict):
            sub.pop("代码", None)
            dns = sub.get("device_names")
            if isinstance(dns, list):
                clean = [str(x).strip() for x in dns if x is not None and str(x).strip()]
                sub["device_names"] = clean
                if clean and not (sub.get("device_name") or "").strip():
                    sub["device_name"] = clean[0]
            elif isinstance(dns, str) and dns.strip():
                sub["device_names"] = [dns.strip()]
                if not (sub.get("device_name") or "").strip():
                    sub["device_name"] = dns.strip()
            dn = (sub.get("device_name") or "").strip()
            if dn and not isinstance(sub.get("device_names"), list):
                sub["device_names"] = [dn]
            if not (sub.get("device_name") or "").strip():
                nm = (sub.get("名称") or "").strip()
                if nm:
                    sub["device_name"] = nm
                    if not sub.get("device_names"):
                        sub["device_names"] = [nm]
            if isinstance(sub.get("device_names"), list) and not sub["device_names"]:
                if (sub.get("device_name") or "").strip():
                    sub["device_names"] = [str(sub["device_name"]).strip()]
                elif (sub.get("名称") or "").strip():
                    sub["device_name"] = str(sub["名称"]).strip()
                    sub["device_names"] = [sub["device_name"]]
            parsed["主体"] = sub
        return parsed

    def _normalize_threshold_fields(self, analysis_result: Dict[str, Any]) -> Dict[str, Any]:
        """
        确保非阈值比较时，阈值相关字段为 null。
        
        仅当关系类型为"阈值比较"时，才保留阈值相关字段；
        其他类型（趋势判断、分歧判断、复合判断）时，强制设为 null。
        """
        # 兼容 "关系" 和 "relation" 键
        relation_key = "关系" if "关系" in analysis_result else "relation"
        if relation_key not in analysis_result:
            return analysis_result
        
        relation = analysis_result[relation_key]
        if not isinstance(relation, dict):
            return analysis_result
        
        relation_type = relation.get("类型") or relation.get("type") or ""
        
        # 如果不是阈值比较，清空阈值相关字段
        if relation_type != "阈值比较":
            threshold_fields = ["阈值", "阈值小数位", "原始阈值", "阈值单位"]
            for field in threshold_fields:
                if field in relation:
                    relation[field] = None
            analysis_result[relation_key] = relation
        
        return analysis_result
