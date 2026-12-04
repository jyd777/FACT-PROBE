"""
Agent3：验证器（Verifier）

职责：
  1. 错误分析 —— 分析沙盒返回的错误信息，判断是代码bug还是测试数据错误
  2. 代码修复 —— 根据错误类型和上下文修复代码
  3. 测试数据修复 —— 如果测试用例的期望输出有误，修正测试用例
  4. 原子函数库更新 —— 验证通过的新增函数写入库

输入：待验证的代码、错误信息、（可选）上下文信息
输出：问题分析、修复后代码、修复后测试用例
黑板写入：verification_result, patched_code, patched_test_cases
"""

import sys
import os
import json
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_3_prompt import (
    agent_3_prompt,
    agent_3_snippet_review_prompt,
)
from prompt.agent_3_power_prompt import (
    agent_3_prompt as agent_3_power_prompt,
    agent_3_snippet_review_prompt as agent_3_power_snippet_review_prompt,
)
from agent.base_agent import BaseAgent
from tool.sandbox import FunctionSandbox

_ALLOWED_BUILTINS_STR = ", ".join(sorted(FunctionSandbox.ALLOWED_BUILTINS_NAMES))


class Agent3(BaseAgent):
    """验证器：分析执行错误并修复代码和/或测试数据"""

    name = "Agent3-验证器"

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        执行代码验证与修复

        Args:
            blackboard: 全局黑板
            **kwargs:
                error_message (str): 沙盒捕获的错误信息（必须提供）
                code_to_fix (str): 待修复的代码（必须提供）
                context (dict, optional): 上下文信息（如Agent2A的子命题分解），
                    用于辅助理解代码意图

        Returns:
            Dict: 包含 验证对象、原始错误、问题分析、修复后代码、修复后测试用例
        """
        error_message = kwargs.get("error_message")
        code_to_fix = kwargs.get("code_to_fix")
        if not error_message or not code_to_fix:
            raise ValueError(
                f"[{self.name}] 缺少必要参数: error_message 和 code_to_fix"
            )
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")

        # 如果有上下文信息，拼接到错误信息中帮助理解
        context = kwargs.get("context")
        full_error = error_message
        if context:
            context_str = json.dumps(context, ensure_ascii=False, indent=2)
            full_error = f"{error_message}\n\n【上下文信息（Agent2A子命题分解）】:\n{context_str}"

        # 构建prompt
        prompt_template = agent_3_power_prompt if pipeline == "power" else agent_3_prompt
        prompt = prompt_template.replace(
            "{error_message}", full_error
        ).replace(
            "{code_to_fix}", code_to_fix
        ).replace(
            "{allowed_builtins_list}", _ALLOWED_BUILTINS_STR
        )

        # 调用LLM + 解析JSON（带重试 + LLM修复）
        print(f"[{self.name}] 正在分析错误并修复...")
        parsed = self.call_llm_and_parse(prompt)

        # 获取错误来源信息
        problem_analysis = parsed.get("问题分析", {})
        error_source = problem_analysis.get("错误来源", "代码bug")

        # 写入黑板
        self.write_to_blackboard(blackboard, "verification_result", {
            "验证对象": parsed.get("验证对象"),
            "原始错误": parsed.get("原始错误"),
            "问题分析": problem_analysis,
        })
        self.write_to_blackboard(blackboard, "patched_code", parsed.get("修复后代码"))
        self.write_to_blackboard(
            blackboard, "patched_test_cases", parsed.get("修复后测试用例")
        )
        # 修改的函数列表：仅这些函数需要被替换，供 pipeline 做局部替换
        modified_list = parsed.get("修改的函数列表")
        if isinstance(modified_list, list):
            self.write_to_blackboard(blackboard, "patched_modified_functions", modified_list)
        else:
            blackboard["patched_modified_functions"] = []

        # 日志
        if "断言" in error_source or "测试数据" in error_source:
            print(f"[{self.name}] 诊断: 断言/测试数据有误，已修正测试用例")
        elif "代码" in error_source:
            print(f"[{self.name}] 诊断: 代码有bug，已修复代码")
        elif "两者" in error_source:
            print(f"[{self.name}] 诊断: 代码和断言都有问题，均已修复")
        print(f"[{self.name}] ✓ 修复完成，已写入 blackboard")

        return parsed

    def run_snippet_review(
        self,
        blackboard: Dict[str, Any],
        sp_id: str,
        current_sp_info: Dict[str, Any],
        snippet_code: str,
        existing_snippets: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """
        静态审查单条子命题代码：无运行时错误时，根据 Agent2A 规格判断 Agent2B 生成的代码是否有问题（变量名、是否实现需求等），并可返回修复后代码。

        Args:
            blackboard: 黑板（会写入 snippet_review_result）
            sp_id: 子命题 id，如 "sp1"
            current_sp_info: Agent2A 给出的该子命题完整信息（含描述、输入、输出、依赖等）
            snippet_code: Agent2B 生成的该子命题的代码字符串
            existing_snippets: 已生成或已审查修改后的前序子命题代码（多段拼接成字符串），用于统一参数名与变量引用

        Returns:
            Dict: 含 "通过", "问题列表", "修复后代码"
        """
        import json as _json
        current_sp_str = (
            current_sp_info
            if isinstance(current_sp_info, str)
            else _json.dumps(current_sp_info, ensure_ascii=False, indent=2)
        )
        existing_text = (existing_snippets or "").strip() or "（当前为第一个子命题，无前序代码）"
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(
            blackboard, "pipeline", "finance"
        )
        # finance 传公司映射；power 传设备映射
        stcode_mapping_text = ""
        if pipeline == "power":
            device_names: List[str] = []
            fp = blackboard.get("field_plan") or {}
            if isinstance(fp, dict):
                dns = fp.get("device_names")
                if isinstance(dns, list):
                    device_names.extend(str(x).strip() for x in dns if str(x).strip())
                elif isinstance(dns, str) and dns.strip():
                    device_names.append(dns.strip())
            ar = blackboard.get("analysis_result") or {}
            sub = ar.get("主体") if isinstance(ar, dict) and isinstance(ar.get("主体"), dict) else {}
            if isinstance(sub, dict):
                dns = sub.get("device_names")
                if isinstance(dns, list):
                    device_names.extend(str(x).strip() for x in dns if str(x).strip())
                dn = str(sub.get("device_name") or "").strip()
                if dn:
                    device_names.append(dn)
            # 去重保持顺序
            seen = set()
            uniq = []
            for d in device_names:
                if d and d not in seen:
                    seen.add(d)
                    uniq.append(d)
            if uniq:
                stcode_mapping_text = (
                    "- **power 场景设备映射提示**（审查时请确认代码中设备维度遍历与下列设备一致）:\n  "
                    + ", ".join(uniq)
                    + "\n\n"
                )
        elif blackboard.get("is_multi_company"):
            raw = blackboard.get("raw_query_result") or []
            mapping_parts = []
            seen = set()
            for row in raw:
                if isinstance(row, dict) and row.get("stcode") and row.get("company_name"):
                    sc = str(row["stcode"])
                    if sc not in seen:
                        seen.add(sc)
                        mapping_parts.append(f"{sc}: {row['company_name']}")
            if mapping_parts:
                stcode_mapping_text = (
                    "- **多公司 - normalized_data 中公司代码与公司名称对应**（审查时请确认代码中使用的公司代码与题目中的公司正确对应）:\n  "
                    + ", ".join(mapping_parts)
                    + "\n\n"
                )
        if not stcode_mapping_text:
            stcode_mapping_text = ""
        prompt_template = (
            agent_3_power_snippet_review_prompt
            if pipeline == "power"
            else agent_3_snippet_review_prompt
        )
        prompt = (
            prompt_template.replace("{sp_id}", sp_id)
            .replace("{current_sp_info}", current_sp_str)
            .replace("{snippet_code}", snippet_code)
            .replace("{existing_snippets}", existing_text)
            .replace("{stcode_to_company_mapping}", stcode_mapping_text)
            .replace("{allowed_builtins_list}", _ALLOWED_BUILTINS_STR)
        )
        print(f"[{self.name}] 正在静态审查子命题 {sp_id}...")
        parsed = self.call_llm_and_parse(prompt)
        passed = parsed.get("通过", False)
        issues = parsed.get("问题列表", [])
        patched = (parsed.get("修复后代码") or "").strip()
        result = {
            "通过": passed,
            "问题列表": issues,
            "修复后代码": patched,
        }
        self.write_to_blackboard(blackboard, "snippet_review_result", result)
        if passed:
            print(f"[{self.name}] 子命题 {sp_id} 审查通过")
        else:
            print(f"[{self.name}] 子命题 {sp_id} 审查未通过: {len(issues)} 个问题")
            if patched:
                print(f"[{self.name}] 已使用 Agent3 返回的修复后代码替换")
        return result
