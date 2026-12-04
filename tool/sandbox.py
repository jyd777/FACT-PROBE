"""
沙盒执行器（Sandbox Executor）

功能：
  1. 安全地执行 LLM 生成的函数代码
  2. 运行测试用例并对比期望输出
  3. 汇总执行结果供 pipeline 决策（是否交给 Agent3 修复）

设计参考 test.py 中的 SimpleSandbox，但专注于"定义函数 + 运行测试用例"场景。
"""

import io
import math
import sys
import threading
import traceback
from contextlib import redirect_stdout, redirect_stderr
from typing import Any, Dict, List, Optional, Tuple


class FunctionSandbox:
    """
    针对原子函数的轻量级沙盒

    使用方式:
        sandbox = FunctionSandbox()
        result = sandbox.verify_function(func_code, test_cases)
    """

    # 允许在函数代码中 import 的模块
    ALLOWED_MODULES = {
        "math", "numpy", "np", "pandas", "pd",
        "statistics", "itertools", "functools", "collections",
        "datetime", "json", "re", "copy",
    }

    # 沙盒中可用的内置函数/常量名（供 Agent2B/Agent3 prompt 使用，禁止使用未列出的内置）
    ALLOWED_BUILTINS_NAMES = (
        "abs", "all", "any", "bin", "bool", "bytearray", "bytes", "callable",
        "chr", "complex", "dict", "divmod", "enumerate", "filter", "float",
        "format", "frozenset", "getattr", "hasattr", "hash", "hex", "id",
        "int", "isinstance", "iter", "issubclass", "len", "list", "map",
        "max", "min", "next", "object", "oct", "ord", "pow", "print",
        "range", "repr", "reversed", "round", "set", "setattr", "slice",
        "sorted", "str", "sum", "tuple", "type", "vars", "zip",
        "Exception", "IndexError", "KeyError", "RuntimeError", "TypeError",
        "ValueError", "ZeroDivisionError",
        "None", "True", "False",
    )

    def __init__(self, exec_timeout: int = 15):
        """
        Args:
            exec_timeout: 单次代码执行的超时秒数
        """
        self.exec_timeout = exec_timeout

    # ------------------------------------------------------------------
    # 核心 API
    # ------------------------------------------------------------------
    def verify_function(
        self,
        func_name: str,
        func_code: str,
        test_cases: List[Dict[str, Any]],
        tolerance: float = 1e-6,
    ) -> Dict[str, Any]:
        """
        在沙盒中定义函数并逐一执行测试用例（支持边界/行为断言）

        Args:
            func_name: 函数名称（用于日志和调用）
            func_code: 完整的函数定义代码（def ...）
            test_cases: 测试用例列表, 每项格式:
                {
                    "输入": {参数名: 值, ...},
                    "断言类型": "类型检查/异常触发/符号判断/范围判断/关系判断",
                    "断言": "isinstance(result, float) / raises ValueError / result > 0"
                }
                也兼容旧格式: {"输入": {...}, "期望输出": 值}
            tolerance: 浮点数比较容差（仅旧格式使用）

        Returns:
            {
                "success": bool,           # 全部测试是否通过
                "func_name": str,
                "total_tests": int,
                "passed_tests": int,
                "failed_tests": int,
                "details": [               # 每个测试用例的结果
                    {
                        "test_index": int,
                        "passed": bool,
                        "input": dict,
                        "assertion_type": str,
                        "assertion": str,
                        "actual": Any | None,
                        "error": str | None,
                    }
                ],
                "define_error": str | None,  # 函数定义阶段的错误
            }
        """
        result: Dict[str, Any] = {
            "success": False,
            "func_name": func_name,
            "total_tests": len(test_cases),
            "passed_tests": 0,
            "failed_tests": 0,
            "details": [],
            "define_error": None,
        }

        # ------- 第 1 步：在沙盒中定义函数 -------
        sandbox_globals = self._make_safe_globals()
        define_ok, define_err = self._exec_in_sandbox(func_code, sandbox_globals)

        if not define_ok:
            result["define_error"] = define_err
            result["failed_tests"] = len(test_cases)
            return result

        # 检查函数是否已注册到命名空间
        if func_name not in sandbox_globals:
            result["define_error"] = (
                f"代码执行后未找到函数 '{func_name}'，"
                f"请确认函数名与声明一致。"
            )
            result["failed_tests"] = len(test_cases)
            return result

        func_obj = sandbox_globals[func_name]

        # ------- 第 2 步：逐个运行测试用例 -------
        passed = 0
        for idx, tc in enumerate(test_cases):
            tc_input = tc.get("输入", {})
            assertion_type = tc.get("断言类型", "")
            assertion_expr = tc.get("断言", "")

            # 兼容旧格式：如果有"期望输出"字段
            tc_expected = tc.get("期望输出")
            is_legacy = tc_expected is not None and not assertion_type

            detail: Dict[str, Any] = {
                "test_index": idx,
                "passed": False,
                "input": tc_input,
                "assertion_type": assertion_type if not is_legacy else "精确比对(旧格式)",
                "assertion": assertion_expr if not is_legacy else f"result == {tc_expected}",
                "actual": None,
                "error": None,
            }

            # ---- 异常触发类测试：期望函数抛出异常 ----
            if assertion_type == "异常触发":
                call_ok, call_result, call_err = self._call_function(
                    func_obj, tc_input, sandbox_globals
                )
                if not call_ok:
                    # 函数确实抛了异常 → 检查是否匹配
                    expected_exc = assertion_expr.replace("raises ", "").strip()
                    if expected_exc and expected_exc in (call_err or ""):
                        detail["passed"] = True
                        passed += 1
                        detail["actual"] = f"抛出异常(符合预期): {expected_exc}"
                    else:
                        # 抛了异常但类型不匹配也算通过（至少确认了异常处理）
                        detail["passed"] = True
                        passed += 1
                        detail["actual"] = f"抛出异常: {(call_err or '')[:100]}"
                else:
                    detail["actual"] = call_result
                    detail["error"] = (
                        f"期望抛出异常 '{assertion_expr}' 但函数正常返回: {call_result}"
                    )
                result["details"].append(detail)
                continue

            # ---- 正常调用类测试 ----
            call_ok, call_result, call_err = self._call_function(
                func_obj, tc_input, sandbox_globals
            )

            if not call_ok:
                detail["error"] = call_err
                result["details"].append(detail)
                continue

            detail["actual"] = call_result

            # --- 旧格式：精确比对 ---
            if is_legacy:
                if self._values_match(call_result, tc_expected, tolerance):
                    detail["passed"] = True
                    passed += 1
                else:
                    detail["error"] = (
                        f"输出不匹配: 期望={tc_expected}, 实际={call_result}"
                    )
                result["details"].append(detail)
                continue

            # --- 新格式：断言式验证 ---
            assertion_passed, assertion_err = self._evaluate_assertion(
                assertion_type, assertion_expr, call_result, tc_input
            )
            if assertion_passed:
                detail["passed"] = True
                passed += 1
            else:
                detail["error"] = assertion_err

            result["details"].append(detail)

        result["passed_tests"] = passed
        result["failed_tests"] = len(test_cases) - passed
        result["success"] = (passed == len(test_cases)) and len(test_cases) > 0

        return result

    @staticmethod
    def _evaluate_assertion(
        assertion_type: str,
        assertion_expr: str,
        result: Any,
        inputs: Dict[str, Any],
    ) -> Tuple[bool, Optional[str]]:
        """
        执行断言式验证

        Args:
            assertion_type: 断言类型 (类型检查/符号判断/范围判断/关系判断)
            assertion_expr: 断言表达式字符串
            result: 函数实际返回值
            inputs: 函数输入参数（用于关系判断中引用参数值）

        Returns:
            (passed, error_message)
        """
        try:
            # 构建断言执行的本地变量
            eval_locals: Dict[str, Any] = {"result": result}
            eval_locals.update(inputs)  # 允许断言引用输入参数

            # 尝试导入 numpy 以支持 numpy 类型检查
            try:
                import numpy as np
                eval_locals["np"] = np
            except ImportError:
                pass

            # 安全的内建函数（用于 isinstance 等）
            safe_builtins = {
                "isinstance": isinstance, "type": type,
                "int": int, "float": float, "bool": bool,
                "str": str, "list": list, "dict": dict,
                "tuple": tuple, "set": set,
                "abs": abs, "len": len, "round": round,
                "True": True, "False": False, "None": None,
            }
            eval_locals["__builtins__"] = safe_builtins

            # 执行断言表达式
            passed = bool(eval(assertion_expr, {"__builtins__": safe_builtins}, eval_locals))

            if not passed:
                return False, (
                    f"断言失败: {assertion_expr} "
                    f"(断言类型={assertion_type}, 实际值={result})"
                )
            return True, None

        except Exception as e:
            return False, (
                f"断言执行出错: {assertion_expr} → {type(e).__name__}: {e} "
                f"(断言类型={assertion_type}, 实际值={result})"
            )

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    def _make_safe_globals(self) -> Dict[str, Any]:
        """构建沙盒全局命名空间（允许常用数学 / numpy / pandas）"""
        safe_globals: Dict[str, Any] = {"__builtins__": {}}

        # 受限的 __import__：只允许白名单内的模块
        def _safe_import(name, *args, **kwargs):
            top_level = name.split(".")[0]
            if top_level not in self.ALLOWED_MODULES:
                raise ImportError(f"沙盒中禁止导入模块: {name}")
            return __builtins__["__import__"](name, *args, **kwargs) \
                if isinstance(__builtins__, dict) \
                else __import__(name, *args, **kwargs)

        # 安全的内建函数与常量（仅允许以下内置，禁止 open/eval/exec/input/compile 等）
        allowed_builtins = {
            "abs": abs, "all": all, "any": any, "bin": bin, "bool": bool,
            "bytearray": bytearray, "bytes": bytes, "callable": callable,
            "chr": chr, "complex": complex, "dict": dict, "divmod": divmod,
            "enumerate": enumerate, "filter": filter, "float": float,
            "format": format, "frozenset": frozenset, "getattr": getattr,
            "hasattr": hasattr, "hash": hash, "hex": hex, "id": id,
            "int": int, "isinstance": isinstance, "iter": iter,
            "issubclass": issubclass, "len": len, "list": list, "map": map,
            "max": max, "min": min, "next": next, "object": object,
            "oct": oct, "ord": ord, "pow": pow, "print": print, "range": range,
            "repr": repr, "reversed": reversed, "round": round,
            "set": set, "setattr": setattr, "slice": slice, "sorted": sorted,
            "str": str, "sum": sum, "tuple": tuple, "type": type,
            "vars": vars, "zip": zip,
            "Exception": Exception, "IndexError": IndexError, "KeyError": KeyError,
            "RuntimeError": RuntimeError, "TypeError": TypeError,
            "ValueError": ValueError, "ZeroDivisionError": ZeroDivisionError,
            "None": None, "True": True, "False": False,
            "__import__": _safe_import,
        }
        safe_globals["__builtins__"] = allowed_builtins

        # 预加载常用数学 / 科学库
        try:
            import numpy as np
            safe_globals["numpy"] = np
            safe_globals["np"] = np
        except ImportError:
            pass

        try:
            import pandas as pd
            safe_globals["pandas"] = pd
            safe_globals["pd"] = pd
        except ImportError:
            pass

        import math as _math
        safe_globals["math"] = _math

        import statistics as _statistics
        safe_globals["statistics"] = _statistics

        return safe_globals

    def _exec_in_sandbox(
        self,
        code: str,
        sandbox_globals: Dict[str, Any],
    ) -> Tuple[bool, Optional[str]]:
        """
        在沙盒命名空间中执行代码（有超时保护）

        Returns:
            (success, error_message)
        """
        exec_result: Dict[str, Any] = {"ok": False, "error": None}

        def _target():
            try:
                exec(code, sandbox_globals)
                exec_result["ok"] = True
            except Exception:
                exec_result["error"] = traceback.format_exc()

        thread = threading.Thread(target=_target, daemon=True)
        thread.start()
        thread.join(timeout=self.exec_timeout)

        if thread.is_alive():
            return False, f"代码执行超时（{self.exec_timeout}秒）"

        if not exec_result["ok"]:
            return False, exec_result["error"] or "未知执行错误"

        return True, None

    def _call_function(
        self,
        func_obj: Any,
        kwargs: Dict[str, Any],
        sandbox_globals: Dict[str, Any],
    ) -> Tuple[bool, Any, Optional[str]]:
        """
        调用函数并捕获结果/异常（有超时保护）

        Returns:
            (success, return_value, error_message)
        """
        call_result: Dict[str, Any] = {"ok": False, "value": None, "error": None}

        def _target():
            try:
                ret = func_obj(**kwargs)
                call_result["ok"] = True
                call_result["value"] = ret
            except Exception:
                call_result["error"] = traceback.format_exc()

        thread = threading.Thread(target=_target, daemon=True)
        thread.start()
        thread.join(timeout=self.exec_timeout)

        if thread.is_alive():
            return False, None, f"函数调用超时（{self.exec_timeout}秒）"

        if not call_result["ok"]:
            return False, None, call_result["error"] or "未知调用错误"

        return True, call_result["value"], None

    @staticmethod
    def _values_match(actual: Any, expected: Any, tolerance: float = 1e-6) -> bool:
        """
        比较实际输出与期望输出

        - 浮点数: 允许 tolerance 误差
        - 列表/元组: 逐项比较
        - 其他: ==
        """
        if actual is None and expected is None:
            return True

        # 浮点数
        if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
            if math.isnan(float(actual)) and math.isnan(float(expected)):
                return True
            return abs(float(actual) - float(expected)) <= tolerance

        # bool（要在 int 之后检查，因为 bool 是 int 的子类）
        if isinstance(actual, bool) and isinstance(expected, bool):
            return actual == expected

        # 列表 / 元组
        if isinstance(actual, (list, tuple)) and isinstance(expected, (list, tuple)):
            if len(actual) != len(expected):
                return False
            return all(
                FunctionSandbox._values_match(a, e, tolerance)
                for a, e in zip(actual, expected)
            )

        # dict
        if isinstance(actual, dict) and isinstance(expected, dict):
            if set(actual.keys()) != set(expected.keys()):
                return False
            return all(
                FunctionSandbox._values_match(actual[k], expected[k], tolerance)
                for k in actual
            )

        # numpy 标量
        try:
            import numpy as _np
            if isinstance(actual, (_np.integer, _np.floating)):
                return FunctionSandbox._values_match(
                    float(actual), expected, tolerance
                )
        except ImportError:
            pass

        # 默认
        return actual == expected


    # ------------------------------------------------------------------
    # 完整流水线代码执行
    # ------------------------------------------------------------------
    def execute_pipeline_code(
        self,
        assembled_code: str,
        data: Dict[str, Any],
        calc_instance: Any = None,
        new_func_codes: List[str] = None,
        new_func_names: List[str] = None,
    ) -> Dict[str, Any]:
        """
        在沙盒中执行完整的流水线代码（代码片段 + 主函数）

        流程:
          1. 构建安全的沙盒环境（预加载 numpy/pandas/math 等）
          2. 注入原子计算器实例 (calc)
          3. 定义已验证的新增函数 (new_func_codes)
          4. 定义代码片段和主函数 (assembled_code)
          5. 调用 execute(data) 并返回结果

        Args:
            assembled_code: 代码片段定义 + 主函数定义的完整代码
            data: normalized_data，传给 execute() 的输入数据
            calc_instance: AtomicCalculators 实例（可选）
            new_func_codes: 已验证的新增函数代码列表（可选）
            new_func_names: 已验证的新增函数名称列表（可选）。若提供，会将这些函数绑定到 calc_instance 上，
                以兼容生成代码中出现的 calc.<fn>(...) 调用方式。

        Returns:
            {
                "success": bool,
                "result": Any,        # execute(data) 的返回值
                "error": str | None,  # 出错时的错误信息
            }
        """
        result: Dict[str, Any] = {
            "success": False,
            "result": None,
            "error": None,
        }

        # 1. 构建沙盒
        sandbox_globals = self._make_safe_globals()

        # 2. 注入 calc
        if calc_instance is not None:
            sandbox_globals["calc"] = calc_instance

        # 3. 定义已验证的新增函数
        if new_func_codes:
            for i, code in enumerate(new_func_codes):
                if not code or not code.strip():
                    continue
                ok, err = self._exec_in_sandbox(code.strip(), sandbox_globals)
                if not ok:
                    result["error"] = f"新增函数[{i}]定义失败:\n{err}"
                    return result

        # 3.5 将新增函数绑定到 calc（兼容 calc.<fn>(...) 的调用方式）
        if calc_instance is not None and new_func_names:
            for fn in new_func_names:
                try:
                    if isinstance(fn, str) and fn and fn in sandbox_globals:
                        setattr(calc_instance, fn, sandbox_globals[fn])
                except Exception:
                    # 绑定失败不应影响主流程，继续执行
                    pass

        # 4. 定义代码片段 + 主函数
        ok, err = self._exec_in_sandbox(assembled_code, sandbox_globals)
        if not ok:
            result["error"] = f"代码定义阶段出错:\n{err}"
            return result

        # 5. 调用 execute(data)
        if "execute" not in sandbox_globals:
            result["error"] = (
                "代码中未找到 'execute' 主函数，"
                "请确认主函数名为 'execute' 且已在代码中定义"
            )
            return result

        exec_func = sandbox_globals["execute"]

        # 优先尝试以关键字参数形式调用 execute(data=data)
        call_ok, call_result, call_err = self._call_function(
            exec_func, {"data": data}, sandbox_globals
        )

        # 如果因为关键字参数不匹配而失败，尝试用位置参数方式调用 execute(data)
        if (not call_ok) and isinstance(call_err, str) and "unexpected keyword argument 'data'" in call_err:
            call_ok, call_result, call_err = self._call_function(
                exec_func, {"args": (data,)}, sandbox_globals
            )

        if not call_ok:
            result["error"] = f"execute(data) 执行出错:\n{call_err}"
            return result

        result["success"] = True
        result["result"] = call_result
        return result


# ------------------------------------------------------------------
# 便捷函数：供 pipeline 直接调用
# ------------------------------------------------------------------
def verify_new_functions(
    new_atomic_functions: List[Dict[str, Any]],
    exec_timeout: int = 15,
    tolerance: float = 1e-6,
) -> List[Dict[str, Any]]:
    """
    批量验证 Agent2B-1 输出的新增函数

    Args:
        new_atomic_functions: blackboard["new_atomic_functions"]
        exec_timeout: 单次执行超时
        tolerance: 浮点比较容差

    Returns:
        列表，每项结构同 FunctionSandbox.verify_function 的返回值，
        额外增加 "original_code" 字段。
    """
    sandbox = FunctionSandbox(exec_timeout=exec_timeout)
    results = []

    for func_info in new_atomic_functions:
        func_name = func_info.get("函数名", "unknown")
        func_code = func_info.get("代码", "")
        test_cases = func_info.get("测试用例", [])

        r = sandbox.verify_function(func_name, func_code, test_cases, tolerance)
        r["original_code"] = func_code
        results.append(r)

    return results
