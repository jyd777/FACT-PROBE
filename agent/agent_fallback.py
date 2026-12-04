"""
AgentFallback：兜底推理器（Fallback Reasoner）

职责：
  当自动代码执行流程（Agent2B-2 → 执行器 → Agent3修复）全部失败时，
  直接使用 LLM 基于已有的分析信息和数据库实际数据进行推理判断。

输入：
  - question（原始问题）
  - analysis_result（Agent0 输出）
  - field_plan（Agent1 输出）
  - subproblems（Agent2A 输出）
  - normalized_data（数据库查询结果）
  - error_info（执行失败的错误信息）

输出：
  - fallback_result（推理结果，包含推理过程、计算细节、最终答案）

黑板写入：
  - fallback_result
  - final_answer（最终答案）
  - final_answer_raw（原始计算结果）
"""

import sys
import os
import json
from typing import Any, Dict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_fallback_prompt import (
    agent_fallback_prompt,
    agent_fallback_normalize_answer_prompt,
    agent_fallback_power_prompt,
    agent_fallback_normalize_answer_power_prompt,
)
from agent.base_agent import BaseAgent


class AgentFallback(BaseAgent):
    """兜底推理器：当代码执行失败时，直接用 LLM 推理回答问题"""

    name = "AgentFallback-兜底推理器"

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行兜底推理

        Args:
            blackboard: 全局黑板，需包含:
                - analysis_result (Agent0)
                - field_plan (Agent1)
                - subproblems (Agent2A)
                - normalized_data (数据查询结果)
            **kwargs:
                question (str): 用户原始问题
                error_info (str): 执行失败的错误信息（执行失败时）
                execution_result_raw: 代码执行得到的原始结果（非是/否时用于生成最终答案）

        Returns:
            Dict: fallback_result 推理结果
        """
        question = kwargs.get("question", "")
        error_info = kwargs.get("error_info")
        execution_result_raw = kwargs.get("execution_result_raw")
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")

        # 模式：代码执行成功但返回值不是 是/否 → 用 LLM 根据问题与执行结果生成仅「是」或「否」
        if execution_result_raw is not None and error_info is None:
            return self._run_normalize_answer(blackboard, question, execution_result_raw, pipeline=pipeline)

        error_info = error_info or "未知错误"

        # 从黑板读取各阶段的输出
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result", {})
        field_plan = self.read_from_blackboard(blackboard, "field_plan", {})
        task_type = self.read_from_blackboard(blackboard, "task_type", "未知")
        subproblems = self.read_from_blackboard(blackboard, "subproblems", [])
        normalized_data = self.read_from_blackboard(blackboard, "normalized_data", {})

        # 序列化为字符串
        analysis_str = json.dumps(analysis_result, ensure_ascii=False, indent=2)
        field_plan_str = json.dumps(field_plan, ensure_ascii=False, indent=2)
        subproblems_str = json.dumps(subproblems, ensure_ascii=False, indent=2)
        normalized_str = json.dumps(normalized_data, ensure_ascii=False, indent=2)

        # 构建 prompt
        prompt_tpl = agent_fallback_power_prompt if pipeline == "power" else agent_fallback_prompt
        prompt = prompt_tpl.replace(
            "{question}", question
        ).replace(
            "{analysis_result}", analysis_str
        ).replace(
            "{field_plan}", field_plan_str
        ).replace(
            "{task_type}", task_type
        ).replace(
            "{subproblems}", subproblems_str
        ).replace(
            "{normalized_data}", normalized_str
        ).replace(
            "{error_info}", str(error_info)
        )

        # 调用 LLM（带重试 + LLM JSON 修复）
        print(f"[{self.name}] 启用 LLM 兜底推理...")
        try:
            fallback_result = self.call_llm_and_parse(prompt)
        except RuntimeError:
            # 所有 JSON 解析尝试都失败了，使用纯文本提取兜底
            print(f"[{self.name}] JSON 解析均失败，尝试从原始文本提取答案...")
            try:
                raw_response = self.call_llm(prompt)
            except Exception as e2:
                raw_response = f"LLM调用失败: {e2}"
            fallback_result = {
                "推理过程": ["LLM 返回内容无法解析为 JSON，从原始文本提取答案"],
                "计算细节": {},
                "最终答案": self._extract_answer_from_text(raw_response),
                "原始LLM响应": raw_response[:2000],
            }

        # 提取最终答案
        final_answer = fallback_result.get("最终答案", "")
        if not final_answer:
            final_answer = "无法判断"

        # 写入黑板（兜底推理失败场景：final_answer_raw 用兜底答案）
        self.write_to_blackboard(blackboard, "fallback_result", fallback_result)
        self.write_to_blackboard(blackboard, "final_answer", final_answer)
        self.write_to_blackboard(blackboard, "final_answer_raw", final_answer)

        print(f"[{self.name}] ✓ 兜底推理完成")
        print(f"[{self.name}]   最终答案: {final_answer}")
        if fallback_result.get("推理过程"):
            for i, step in enumerate(fallback_result["推理过程"]):
                print(f"[{self.name}]   推理 {i+1}: {str(step)[:80]}")

        return fallback_result

    def _run_normalize_answer(
        self,
        blackboard: Dict[str, Any],
        question: str,
        execution_result_raw: Any,
        pipeline: str = "finance",
    ) -> Dict[str, Any]:
        """
        代码已执行成功但返回值不是 是/否 或 true/false 时：
        基于 question、Agent2A/2B 结果与代码执行结果，用 LLM 生成最终答案，且仅输出「是」或「否」。
        """
        subproblems = self.read_from_blackboard(blackboard, "subproblems", [])
        assembled_code = self.read_from_blackboard(blackboard, "assembled_code", "")
        normalized_data = self.read_from_blackboard(blackboard, "normalized_data", {})

        subproblems_str = json.dumps(subproblems, ensure_ascii=False, indent=2)
        normalized_str = json.dumps(normalized_data, ensure_ascii=False, indent=2)
        exec_result_str = json.dumps(execution_result_raw, ensure_ascii=False, default=str)

        prompt_tpl = (
            agent_fallback_normalize_answer_power_prompt
            if pipeline == "power"
            else agent_fallback_normalize_answer_prompt
        )
        prompt = prompt_tpl.replace(
            "{question}", question
        ).replace(
            "{subproblems}", subproblems_str
        ).replace(
            "{assembled_code}", assembled_code or ""
        ).replace(
            "{execution_result_raw}", exec_result_str
        ).replace(
            "{normalized_data}", normalized_str
        )

        print(f"[{self.name}] 代码执行结果非是/否，启用 LLM 生成最终答案（仅输出是/否）...")
        try:
            raw_response = self.call_llm(prompt)
        except Exception as e:
            raw_response = f"LLM调用失败: {e}"
        final_answer = self._normalize_to_yes_no(raw_response)

        fallback_result = {
            "mode": "normalize_answer",
            "execution_result_raw": execution_result_raw,
            "最终答案": final_answer,
            "原始LLM响应": raw_response[:2000] if isinstance(raw_response, str) else str(raw_response)[:2000],
        }
        self.write_to_blackboard(blackboard, "fallback_result", fallback_result)
        self.write_to_blackboard(blackboard, "final_answer", final_answer)
        # final_answer_raw 保持为代码执行结果，不覆盖
        if blackboard.get("final_answer_raw") is None:
            self.write_to_blackboard(blackboard, "final_answer_raw", execution_result_raw)

        print(f"[{self.name}] ✓ 已生成最终答案（仅是/否）: {final_answer}")
        return fallback_result

    @classmethod
    def _normalize_to_yes_no(cls, text: str) -> str:
        """从 LLM 输出中提取并规范为仅「是」或「否」。"""
        if not text or not isinstance(text, str):
            return "否"
        text = text.strip()
        # 先尝试解析 JSON
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                ans = parsed.get("最终答案", "")
                if ans in ("是", "否"):
                    return ans
            if isinstance(parsed, str) and parsed in ("是", "否"):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
        # 再从纯文本提取（复用兜底逻辑）
        extracted = cls._extract_answer_from_text(text)
        return "否" if extracted == "无法判断" else extracted

    @staticmethod
    def _extract_answer_from_text(text: str) -> str:
        """从 LLM 原始文本中尝试提取答案（最后手段）"""
        text_lower = text.strip()
        # 检查是否包含明确的 "是" 或 "否" 结论
        if "最终答案" in text_lower:
            # 尝试找 "最终答案" 后面的内容
            idx = text_lower.index("最终答案")
            after = text_lower[idx + 4:idx + 50]
            if "否" in after[:10]:
                return "否"
            if "是" in after[:10]:
                return "是"
        # 简单启发式
        last_lines = text_lower.strip().split("\n")[-5:]
        last_text = " ".join(last_lines)
        if "否" in last_text and "是" not in last_text:
            return "否"
        if "是" in last_text and "否" not in last_text:
            return "是"
        return "无法判断"
