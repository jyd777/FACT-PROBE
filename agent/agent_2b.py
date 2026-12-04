"""
Agent2B：代码智能体（包含两个子角色）

  Agent2B-1（新增函数实现器 New Function Implementer）
    职责：根据Agent2A建议的新增函数列表生成可复用的原子函数代码 + 测试用例
    输入：suggested_new_functions、当前原子计算器库
    黑板写入：new_atomic_functions, atomic_mapping_updates

  Agent2B-2（代码生成器 Code Generator）
    职责：根据子命题分解和原子计算器库，为每个子命题生成可执行代码片段并组合主函数
    输入：subproblems、原子计算器库文档
    黑板写入：code_snippets, execution_order, main_function, dependency_check
    支持 batch（一次性处理所有子命题）和 parallel（并行处理每个子命题）两种模式

两个子角色共享同一个Agent2B类，通过 mode 参数区分使用哪套prompt。
"""

import sys
import os
import json
from collections import deque
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from prompt.agent_2b_prompt import (
    agent_2b1_prompt,
    agent_2b2_prompt,
    agent_2b2_whole_prompt,
    agent_2b2_single_sp_prompt,
    agent_2b2_assembly_prompt,
)
from prompt.agent_2b_power_prompt import (
    agent_2b1_prompt as agent_2b1_power_prompt,
    agent_2b2_prompt as agent_2b2_power_prompt,
    agent_2b2_whole_prompt as agent_2b2_power_whole_prompt,
    agent_2b2_single_sp_prompt as agent_2b2_power_single_sp_prompt,
    agent_2b2_assembly_prompt as agent_2b2_power_assembly_prompt,
)
from agent.base_agent import BaseAgent
from agent.agent_3 import Agent3
from tool.sandbox import FunctionSandbox

# 沙盒允许的内置列表，供 prompt 占位符注入
_ALLOWED_BUILTINS_STR = ", ".join(sorted(FunctionSandbox.ALLOWED_BUILTINS_NAMES))


class Agent2B(BaseAgent):
    """
    代码智能体，支持两种模式：
      - mode="2b1": 新增函数实现器
      - mode="2b2": 代码生成器
    """

    name = "Agent2B"

    def __init__(self, mode: str = "2b1", **kwargs):
        """
        初始化Agent2B

        Args:
            mode: "2b1"（新增函数实现器）或 "2b2"（代码生成器）
            **kwargs: 传给 BaseAgent 的参数
        """
        if mode not in ("2b1", "2b2"):
            raise ValueError(f"mode 必须是 '2b1' 或 '2b2'，收到: {mode}")
        self.mode = mode
        self.name = f"Agent2B-{'新增函数实现器' if mode == '2b1' else '代码生成器'}"
        super().__init__(**kwargs)

    def run(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        根据 mode 执行对应的子角色逻辑

        Args:
            blackboard: 全局黑板

        对于 2b1 模式:
            黑板中需要: suggested_new_functions（由Agent2A写入）
            **kwargs:
                atomic_library_doc (str, optional): 当前原子计算器库文档

        对于 2b2 模式:
            黑板中需要: subproblems（由Agent2A写入）
            **kwargs:
                atomic_library_doc (str, optional): 更新后的原子计算器库文档
                agent2b2_mode (str): "batch"（默认，一次生成全部）或 "parallel"（顺序逐子命题，每次传入已生成的代码）

        Returns:
            Dict: 对应模式的输出结果
        """
        if self.mode == "2b1":
            return self._run_2b1(blackboard, **kwargs)
        else:
            agent2b2_mode = kwargs.pop("agent2b2_mode", "batch")
            check_each_sp_with_agent3 = kwargs.pop("check_each_sp_with_agent3", False)
            agent_kwargs = kwargs.pop("agent_kwargs", None)
            if agent2b2_mode == "parallel":
                return self._run_2b2_parallel(
                    blackboard,
                    check_each_sp_with_agent3=check_each_sp_with_agent3,
                    agent_kwargs=agent_kwargs or {},
                    **kwargs,
                )
            else:
                return self._run_2b2(blackboard, **kwargs)

    # ------------------------------------------------------------------
    # Agent2B-1: 新增函数实现器
    # ------------------------------------------------------------------
    def _run_2b1(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """新增函数实现器"""
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")
        suggested = self.read_from_blackboard(blackboard, "suggested_new_functions")
        if not suggested:
            print(f"[{self.name}] 没有建议新增的函数，跳过")
            return {"新增函数": [], "原子命题映射更新": {}}

        atomic_library_doc = kwargs.get("atomic_library_doc", "暂无已有函数库")

        # 构建prompt
        suggested_str = json.dumps(
            {"建议新增函数": suggested}, ensure_ascii=False, indent=2
        )
        prompt_template = agent_2b1_power_prompt if pipeline == "power" else agent_2b1_prompt
        prompt = prompt_template.replace("{suggested_functions}", suggested_str).replace(
            "{allowed_builtins_list}", _ALLOWED_BUILTINS_STR
        )

        # 调用LLM + 解析JSON（带重试 + LLM修复）
        print(f"[{self.name}] 正在生成 {len(suggested)} 个新增函数代码...")
        parsed = self.call_llm_and_parse(prompt)

        # 写入黑板
        self.write_to_blackboard(blackboard, "new_atomic_functions", parsed.get("新增函数"))
        self.write_to_blackboard(
            blackboard, "atomic_mapping_updates", parsed.get("原子命题映射更新")
        )
        print(f"[{self.name}] ✓ 新增函数代码生成完成，已写入 blackboard")

        return parsed

    # ------------------------------------------------------------------
    # Agent2B-2: 代码生成器
    # ------------------------------------------------------------------
    def _run_2b2(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """代码生成器"""
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")
        subproblems = self.read_from_blackboard(blackboard, "subproblems")
        if not subproblems:
            # w/o Agent2A 消融：允许整题生成
            task_type = self.read_from_blackboard(blackboard, "task_type", "")
            if task_type == "整题生成":
                return self._run_2b2_whole(blackboard, **kwargs)
            raise ValueError(f"[{self.name}] 黑板中缺少 subproblems，请先运行Agent2A")

        atomic_library_doc = kwargs.get("atomic_library_doc", "{}")

        # 获取 normalized_data 的结构描述，供 LLM 了解数据访问方式
        normalized_data = self.read_from_blackboard(blackboard, "normalized_data", {})
        is_multi_company = self.read_from_blackboard(blackboard, "is_multi_company", False)
        stcode_to_company = self._build_stcode_to_company(blackboard)
        normalized_data_keys = self._describe_data_schema(
            normalized_data, is_multi_company, stcode_to_company
        )

        # 组装完整的子命题信息（包含任务类型、原子命题映射等）
        task_type = self.read_from_blackboard(blackboard, "task_type", "未知")
        subproblems_full = {
            "任务类型": task_type,
            "子命题": subproblems,
        }
        # 如果有映射更新（来自2b1），合并进去
        mapping_updates = self.read_from_blackboard(blackboard, "atomic_mapping_updates")
        if mapping_updates:
            subproblems_full["原子命题映射"] = mapping_updates

        # 构建prompt
        subproblems_str = json.dumps(subproblems_full, ensure_ascii=False, indent=2)
        prompt_template = agent_2b2_power_prompt if pipeline == "power" else agent_2b2_prompt
        prompt = prompt_template.replace(
            "{subproblems}", subproblems_str
        ).replace(
            "{atomic_library_doc}", atomic_library_doc
        ).replace(
            "{normalized_data_keys}", normalized_data_keys
        ).replace(
            "{allowed_builtins_list}", _ALLOWED_BUILTINS_STR
        )

        # 调用LLM + 解析JSON（带重试 + LLM修复）
        print(f"[{self.name}] 正在生成可执行代码片段...")
        parsed = self.call_llm_and_parse(prompt)

        # 写入黑板
        self.write_to_blackboard(blackboard, "code_snippets", parsed.get("代码片段"))
        self.write_to_blackboard(blackboard, "execution_order", parsed.get("执行顺序"))
        self.write_to_blackboard(blackboard, "main_function", parsed.get("主函数"))
        self.write_to_blackboard(blackboard, "dependency_check", parsed.get("依赖检查"))
        print(f"[{self.name}] ✓ 代码生成完成，已写入 blackboard")

        return parsed

    def _run_2b2_whole(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        w/o Agent2A 消融模式：不做子命题分解，直接整题生成可执行代码。
        输出结构与常规 2b2 一致（dependency_check / code_snippets / execution_order / main_function）。
        """
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")
        atomic_library_doc = kwargs.get("atomic_library_doc", "{}")

        # 获取 normalized_data 的结构描述，供 LLM 了解数据访问方式
        normalized_data = self.read_from_blackboard(blackboard, "normalized_data", {})
        is_multi_company = self.read_from_blackboard(blackboard, "is_multi_company", False)
        stcode_to_company = self._build_stcode_to_company(blackboard)
        normalized_data_keys = self._describe_data_schema(
            normalized_data, is_multi_company, stcode_to_company
        )

        question = self.read_from_blackboard(blackboard, "question", "")
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result", {}) or {}
        field_plan = self.read_from_blackboard(blackboard, "field_plan", {}) or {}

        prompt_template = agent_2b2_power_whole_prompt if pipeline == "power" else agent_2b2_whole_prompt
        prompt = prompt_template.replace(
            "{question}", str(question)
        ).replace(
            "{analysis_result}", json.dumps(analysis_result, ensure_ascii=False, indent=2)
        ).replace(
            "{field_plan}", json.dumps(field_plan, ensure_ascii=False, indent=2)
        ).replace(
            "{atomic_library_doc}", atomic_library_doc
        ).replace(
            "{normalized_data_keys}", normalized_data_keys
        )

        prompt = prompt.replace("{allowed_builtins_list}", _ALLOWED_BUILTINS_STR)

        print(f"[{self.name}] 消融模式 w/o Agent2A：正在整题生成可执行代码...")
        parsed = self.call_llm_and_parse(prompt)

        # 兼容字段名：统一写回 pipeline 使用的 key
        # wo_agent2a 整题生成：不需要子命题片段与执行顺序，但 pipeline 下游仍会读取这些 key
        self.write_to_blackboard(blackboard, "code_snippets", {})
        self.write_to_blackboard(blackboard, "execution_order", [])
        self.write_to_blackboard(blackboard, "main_function", parsed.get("主函数") or {})
        # 不再要求 LLM 输出依赖检查；为避免 pipeline 下游 KeyError，这里写入空 dict
        self.write_to_blackboard(blackboard, "dependency_check", {})
        print(f"[{self.name}] ✓ 整题代码生成完成，已写入 blackboard")

        return parsed

    # ------------------------------------------------------------------
    # Agent2B-2 顺序模式：逐子命题顺序生成（每次传入已生成的代码）+ 组装主函数
    # ------------------------------------------------------------------
    def _run_2b2_parallel(self, blackboard: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """
        顺序模式的代码生成器：
          1. 按拓扑排序顺序，逐个为每个子命题调用 LLM 生成代码片段
          2. 每次调用时，将之前已生成的所有子命题代码一并传入
          3. 最后调用一次 LLM 生成主函数 + 依赖检查
        """
        pipeline = kwargs.get("pipeline") or self.read_from_blackboard(blackboard, "pipeline", "finance")
        subproblems = self.read_from_blackboard(blackboard, "subproblems")
        if not subproblems:
            raise ValueError(f"[{self.name}] 黑板中缺少 subproblems，请先运行Agent2A")

        atomic_library_doc = kwargs.get("atomic_library_doc", "{}")

        # 获取数据结构描述
        normalized_data = self.read_from_blackboard(blackboard, "normalized_data", {})
        is_multi_company = self.read_from_blackboard(blackboard, "is_multi_company", False)
        stcode_to_company = self._build_stcode_to_company(blackboard)
        normalized_data_keys = self._describe_data_schema(
            normalized_data, is_multi_company, stcode_to_company
        )

        task_type = self.read_from_blackboard(blackboard, "task_type", "未知")

        # 映射更新信息
        mapping_updates = self.read_from_blackboard(blackboard, "atomic_mapping_updates")

        # 当存在 关系.阈值单位 时，提示代码生成：数据已按该单位换算，比较时直接用 关系.阈值 的数值，勿再乘 1e8/1e4
        analysis_result = self.read_from_blackboard(blackboard, "analysis_result") or {}
        relation = analysis_result.get("关系") or {}
        threshold_unit_rule = ""
        if relation.get("阈值单位"):
            thresh_val = relation.get("阈值")
            unit = relation.get("阈值单位", "")
            threshold_unit_rule = (
                "当子命题为「与阈值比较」（等于/大于/小于）时：\n"
                "- 当前 关系 中存在 \"阈值单位\"（如 \"万\"、\"亿\"），流水线已将 data 中相关字段按该单位换算并四舍五入，与 关系.阈值 同单位；\n"
                f"- 比较时**直接使用 关系.阈值 的数值**：threshold = {repr(thresh_val)}（单位：{unit}），与前一子命题输出比较，即 calc.compare_equal(前序结果, threshold) 或 compare_greater_than/compare_less_than；\n"
                "- **禁止**将 threshold 乘以 1e4、1e8 等换算成「元」再比较，否则会得到错误结果。"
            )
        else:
            threshold_unit_rule = "（无阈值单位相关约束）"

        # ---- 1. 构建依赖上下文和拓扑排序 ----
        # sp_id -> subproblem dict
        sp_map: Dict[str, Dict] = {}
        for sp in subproblems:
            sp_map[sp.get("id", "")] = sp

        # 拓扑排序得到执行顺序
        exec_order = self._topological_sort(subproblems)
        last_sp_id = exec_order[-1] if exec_order else ""

        output_var_map: Dict[str, str] = {}
        for sp in subproblems:
            sp_id = sp.get("id", "")
            if sp_id == last_sp_id:
                output_var_map[sp_id] = "final_result"
            else:
                output_var_map[sp_id] = f"{sp_id}_result"

        # ---- 2. 按依赖顺序逐个生成（exec_order 为拓扑序，依赖项先于当前项） ----
        print(f"[{self.name}] 顺序模式: 共 {len(subproblems)} 个子命题，按依赖顺序生成")

        code_snippets: Dict[str, Dict] = {}  # sp_id -> snippet dict
        all_required_fields: List[str] = []
        all_required_funcs: List[str] = []
        # 若启用「每子命题用 Agent3 审查」，在黑板中保存各子命题的审查信息
        if kwargs.get("check_each_sp_with_agent3"):
            self.write_to_blackboard(blackboard, "snippet_review_results", {})

        for idx, sp_id in enumerate(exec_order):
            sp = sp_map.get(sp_id, {})
            if not sp:
                print(f"  [警告] 子命题 {sp_id} 不存在，跳过")
                continue

            print(f"\n  [{idx + 1}/{len(exec_order)}] 正在生成 {sp_id} 的代码片段...")

            # 构建依赖上下文
            deps = sp.get("依赖", [])
            dep_lines = []
            if not deps:
                dep_lines.append("该子命题无前序依赖，输入参数为 data（原始数据字典）。")
            else:
                for dep_id in deps:
                    dep_sp = sp_map.get(dep_id, {})
                    dep_desc = dep_sp.get("描述", "")
                    dep_output_type = dep_sp.get("输出类型") or (dep_sp.get("输出") or {}).get("格式", "unknown")
                    dep_var = output_var_map.get(dep_id, f"{dep_id}_result")
                    dep_lines.append(
                        f"- {dep_id} (输出变量: {dep_var}, 类型: {dep_output_type}): {dep_desc}"
                    )
            dependency_context = "\n".join(dep_lines) if dep_lines else "无前序依赖"

            # 构建「当前子命题所依赖的」已生成/已审查的代码（只传依赖的命题，不传全部前序）
            existing_snippets_parts = []
            for dep_id in deps:
                if dep_id in code_snippets:
                    prev_snippet = code_snippets[dep_id]
                    prev_sp = sp_map.get(dep_id, {})
                    existing_snippets_parts.append(f"# {dep_id}: {prev_sp.get('描述', '')}")
                    existing_snippets_parts.append(prev_snippet.get("代码", ""))
                    existing_snippets_parts.append(f"# 输出变量: {prev_snippet.get('输出变量', '')}")
                    existing_snippets_parts.append("")
            existing_snippets = "\n".join(existing_snippets_parts) if existing_snippets_parts else "（该子命题无前序依赖，或依赖尚未生成）"

            # 构建完整的子命题信息（包含映射）
            current_sp_info = dict(sp)
            if mapping_updates:
                current_sp_info["原子命题映射"] = mapping_updates
            current_sp_str = json.dumps(current_sp_info, ensure_ascii=False, indent=2)

            single_sp_template = agent_2b2_power_single_sp_prompt if pipeline == "power" else agent_2b2_single_sp_prompt
            prompt = single_sp_template \
                .replace("{current_sp}", current_sp_str) \
                .replace("{dependency_context}", dependency_context) \
                .replace("{existing_snippets}", existing_snippets) \
                .replace("{task_type}", task_type) \
                .replace("{atomic_library_doc}", atomic_library_doc) \
                .replace("{normalized_data_keys}", normalized_data_keys) \
                .replace("{threshold_unit_rule}", threshold_unit_rule) \
                .replace("{allowed_builtins_list}", _ALLOWED_BUILTINS_STR)

            # 调用 LLM 生成当前子命题的代码
            parsed = self.call_llm_and_parse(prompt)

            # 确保输出变量名一致
            expected_var = output_var_map.get(sp_id, f"{sp_id}_result")
            if "输出变量" not in parsed or not parsed["输出变量"]:
                parsed["输出变量"] = expected_var

            # 保存代码片段
            snippet_code = (parsed.get("代码") or "").strip()
            code_snippets[sp_id] = {
                "代码": snippet_code,
                "输入": parsed.get("输入", []),
                "输出变量": parsed.get("输出变量", expected_var),
            }

            # 可选：每生成一条子命题后用 Agent3 静态审查（变量名、是否实现 Agent2A 需求等）
            check_each_sp = kwargs.get("check_each_sp_with_agent3", False)
            agent_kwargs_for_3 = kwargs.get("agent_kwargs", {})
            if check_each_sp and agent_kwargs_for_3 and snippet_code:
                try:
                    # 只将当前子命题所依赖的、已写好/已审查修改好的代码拼成一段，供 Agent3 统一参数与变量名
                    existing_parts = []
                    for dep_id in deps:
                        if dep_id in code_snippets:
                            sn = code_snippets[dep_id]
                            existing_parts.append(
                                f"# ----- {dep_id} -----\n{sn.get('代码', '')}\n# 输出变量: {sn.get('输出变量', '')}"
                            )
                    existing_snippets_text = "\n\n".join(existing_parts) if existing_parts else ""
                    agent3_review = Agent3(**agent_kwargs_for_3)
                    review_result = agent3_review.run_snippet_review(
                        blackboard,
                        sp_id=sp_id,
                        current_sp_info=current_sp_info,
                        snippet_code=snippet_code,
                        existing_snippets=existing_snippets_text,
                    )
                    # 保存审查信息到黑板（供后续查看/持久化）
                    review_record: Dict[str, Any] = {
                        "通过": review_result.get("通过", False),
                        "问题列表": review_result.get("问题列表", []),
                        "修复后代码": review_result.get("修复后代码", ""),
                        "是否已用修复后代码替换": False,
                    }
                    if not review_result.get("通过") and review_result.get("修复后代码"):
                        code_snippets[sp_id]["代码"] = review_result["修复后代码"]
                        review_record["是否已用修复后代码替换"] = True
                    _reviews = blackboard.get("snippet_review_results") or {}
                    _reviews[sp_id] = review_record
                    blackboard["snippet_review_results"] = _reviews
                except Exception as e:
                    print(f"  [{sp_id}] Agent3 子命题审查异常，跳过: {e}")
                    _reviews = blackboard.get("snippet_review_results") or {}
                    _reviews[sp_id] = {
                        "通过": None,
                        "问题列表": [],
                        "修复后代码": "",
                        "是否已用修复后代码替换": False,
                        "审查异常": str(e),
                    }
                    blackboard["snippet_review_results"] = _reviews

            # 收集依赖信息
            all_required_fields.extend(parsed.get("所需字段", []))
            all_required_funcs.extend(parsed.get("所需原子函数", []))

            print(f"  [{sp_id}] ✓ 代码片段生成完成")

        # 去重
        all_required_fields = list(dict.fromkeys(all_required_fields))
        all_required_funcs = list(dict.fromkeys(all_required_funcs))

        print(f"\n[{self.name}] 顺序生成完成, 共 {len(code_snippets)} 个代码片段")

        # ---- 3. 调用 LLM 生成主函数 + 依赖检查 ----
        print(f"[{self.name}] 正在生成主函数和执行顺序...")

        snippets_info_parts = []
        for sp_id in exec_order:
            sp = sp_map.get(sp_id, {})
            snippet = code_snippets.get(sp_id, {})
            deps = sp.get("依赖", [])
            _out = sp.get("输出") or {}
            _out_type = sp.get("输出类型") or _out.get("格式", "")
            snippets_info_parts.append(json.dumps({
                "id": sp_id,
                "描述": sp.get("描述", ""),
                "依赖": deps,
                "输出类型": _out_type,
                "代码": snippet.get("代码", ""),
                "输入": snippet.get("输入", []),
                "输出变量": snippet.get("输出变量", ""),
            }, ensure_ascii=False, indent=2))
        snippets_info = "\n\n".join(snippets_info_parts)

        dependency_info_parts = []
        for sp in subproblems:
            sp_id = sp.get("id", "?")
            deps = sp.get("依赖", [])
            dependency_info_parts.append(f"{sp_id}: 依赖 {deps if deps else '无'}")
        dependency_info = "\n".join(dependency_info_parts)

        assembly_template = agent_2b2_power_assembly_prompt if pipeline == "power" else agent_2b2_assembly_prompt
        assembly_prompt = assembly_template \
            .replace("{snippets_info}", snippets_info) \
            .replace("{dependency_info}", dependency_info) \
            .replace("{task_type}", task_type) \
            .replace("{normalized_data_keys}", normalized_data_keys)

        assembly_parsed = self.call_llm_and_parse(assembly_prompt)

        # ---- 4. 写入黑板 ----
        final_exec_order = assembly_parsed.get("执行顺序", exec_order)
        main_function = assembly_parsed.get("主函数", {})
        dep_check = assembly_parsed.get("依赖检查", {})

        # 合并顺序阶段发现的字段/函数需求到 dep_check
        if dep_check:
            dc_fields = dep_check.get("所需字段", [])
            dc_funcs = dep_check.get("所需原子函数", [])
            merged_fields = list(dict.fromkeys(all_required_fields + dc_fields))
            merged_funcs = list(dict.fromkeys(all_required_funcs + dc_funcs))
            dep_check["所需字段"] = merged_fields
            dep_check["所需原子函数"] = merged_funcs
        else:
            dep_check = {
                "所需字段": all_required_fields,
                "所需原子函数": all_required_funcs,
                "缺失": [],
            }

        self.write_to_blackboard(blackboard, "code_snippets", code_snippets)
        self.write_to_blackboard(blackboard, "execution_order", final_exec_order)
        self.write_to_blackboard(blackboard, "main_function", main_function)
        self.write_to_blackboard(blackboard, "dependency_check", dep_check)

        print(f"[{self.name}] ✓ 顺序代码生成完成，已写入 blackboard")

        return {
            "代码片段": code_snippets,
            "执行顺序": final_exec_order,
            "主函数": main_function,
            "依赖检查": dep_check,
        }

    # ------------------------------------------------------------------
    # 辅助方法
    # ------------------------------------------------------------------
    @staticmethod
    def _topological_sort(subproblems: List[Dict]) -> List[str]:
        """
        根据子命题的依赖关系进行拓扑排序，返回执行顺序。

        Args:
            subproblems: Agent2A 输出的子命题列表，每个包含 'id' 和 '依赖' 字段

        Returns:
            List[str]: 拓扑排序后的 sp_id 列表
        """
        sp_ids = [sp.get("id", f"sp{i}") for i, sp in enumerate(subproblems)]
        deps_map: Dict[str, List[str]] = {}
        for sp in subproblems:
            sp_id = sp.get("id", "")
            deps_map[sp_id] = sp.get("依赖", [])

        # 计算入度
        in_degree: Dict[str, int] = {sp_id: 0 for sp_id in sp_ids}
        for sp_id, deps in deps_map.items():
            for dep in deps:
                if dep in in_degree:
                    pass  # dep 是被依赖的节点，不增加 dep 的入度
            in_degree[sp_id] = len([d for d in deps if d in in_degree])

        # Kahn's algorithm
        queue = deque([sp_id for sp_id in sp_ids if in_degree[sp_id] == 0])
        result: List[str] = []

        while queue:
            node = queue.popleft()
            result.append(node)
            for sp_id in sp_ids:
                if node in deps_map.get(sp_id, []):
                    in_degree[sp_id] -= 1
                    if in_degree[sp_id] == 0:
                        queue.append(sp_id)

        # 如果有未排序的节点（循环依赖），追加到末尾
        for sp_id in sp_ids:
            if sp_id not in result:
                result.append(sp_id)

        return result

    @staticmethod
    def _describe_data_schema(
        normalized_data: Dict,
        is_multi_company: bool,
        stcode_to_company: Dict[str, str] = None,
    ) -> str:
        """
        生成 normalized_data 的结构描述，供 Agent2B-2 prompt 使用。
        让 LLM 知道应该如何访问数据。
        stcode_to_company: 可选，股票代码 -> 公司名称 的映射（多公司时用于告知模型每个代码对应哪家公司）
        """
        if not normalized_data:
            return "（数据为空）"

        lines = []
        if is_multi_company:
            lines.append("数据模式: 多公司")
            companies = [
                k for k in normalized_data.keys()
                if isinstance(normalized_data[k], dict)
            ]
            lines.append(f"公司代码列表: {companies}")
            # 多公司时告知模型每个股票代码对应的公司名称，便于正确匹配题目中的公司
            if stcode_to_company:
                mapping_parts = [
                    f"{code}: {name}" for code, name in stcode_to_company.items()
                    if code in companies
                ]
                if mapping_parts:
                    lines.append("公司代码与公司名称对应: " + ", ".join(mapping_parts))
            if companies:
                first_data = normalized_data[companies[0]]
                fields = list(first_data.keys())
                lines.append(f"每个公司包含字段: {fields}")
                lines.append(
                    f"数据访问方式: data['{companies[0]}']['字段名'] 返回值列表"
                )
                if "dates" in first_data:
                    lines.append(f"日期数量: {len(first_data['dates'])}")
        else:
            lines.append("数据模式: 单公司")
            fields = list(normalized_data.keys())
            lines.append(f"数据字段: {fields}")
            lines.append("数据访问方式: data['字段名'] 返回值列表")
            if "dates" in normalized_data:
                lines.append(f"日期数量: {len(normalized_data['dates'])}")

        return "\n".join(lines)

    def _build_stcode_to_company(self, blackboard: Dict) -> Dict[str, str]:
        """
        从 raw_query_result 构建 股票代码 -> 公司名称 的映射。
        多公司问题时，供 _describe_data_schema 告知模型每个代码对应哪家公司。
        """
        raw = blackboard.get("raw_query_result") or []
        stcode_to_company: Dict[str, str] = {}
        for row in raw:
            if not isinstance(row, dict):
                continue
            stcode = row.get("stcode")
            company_name = row.get("company_name")
            if stcode and company_name:
                stcode_to_company[str(stcode).strip()] = str(company_name).strip()
        return stcode_to_company
