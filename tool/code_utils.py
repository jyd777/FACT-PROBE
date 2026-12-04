"""
代码操作工具：替换指定函数等。
"""

import re
from typing import List


def replace_functions_in_code(
    original_code: str,
    patched_functions_code: str,
    modified_func_names: List[str],
) -> str:
    """
    在 original_code 中，仅替换 modified_func_names 列出的函数为 patched_functions_code 中的新版本。
    patched_functions_code 应包含这些函数的完整定义（def 函数名(...): ...），多个函数用空行分隔。

    Args:
        original_code: 原始完整代码
        patched_functions_code: 仅包含被修改函数的代码（可含多个 def）
        modified_func_names: 被修改的函数名列表

    Returns:
        替换后的完整代码。若 modified_func_names 为空或解析失败，返回 original_code。
    """
    if not modified_func_names or not patched_functions_code or not original_code:
        return original_code

    # 从 patched_functions_code 中解析出每个函数的完整定义
    # 按 "def func_name(" 分割，保留每个 def
    func_defs: dict = {}
    # 匹配: def name( 开头，到下一个 def 或结尾
    parts = re.split(r'\n(?=def\s+\w+\s*\()', patched_functions_code.strip())
    for part in parts:
        part = part.strip()
        if not part.startswith("def "):
            continue
        m = re.match(r'def\s+(\w+)\s*\(', part)
        if m:
            func_defs[m.group(1)] = part

    if not func_defs:
        return original_code

    result = original_code
    for name in modified_func_names:
        if name not in func_defs:
            continue
        new_def = func_defs[name]
        # 在 original 中匹配该函数：def name( ... 直到下一个顶层 def 或 class 或结尾
        # 顶层 def 通常无前导空格，或前导空格一致
        # 匹配从 def name( 到下一个顶层 def 或结尾（顶层 def 前有换行）
        pat = (
            r'(def\s+'
            + re.escape(name)
            + r'\s*\([^)]*\)[^:]*:.*?)(?=\n\ndef\s|\nclass\s|\Z)'
        )
        result = re.sub(pat, new_def + "\n\n", result, flags=re.DOTALL)
        # 去掉可能多余的空行
        result = re.sub(r'\n{3,}', '\n\n', result)

    return result.strip()
