"""
原始原子计算器函数注册表

记录 origin.py 中所有原子函数的：
  - 函数名称
  - 函数功能
  - 输入参数（各自的意义）
  - 返回值（类型与意义）
  - 调用方式

供 Agent2A / Agent2B prompt 动态填充使用。
"""

ORIGIN_FUNCTIONS = {
    # ============ 基础运算 ============
    "add": {
        "函数名": "add",
        "功能": "两个数值的加法运算",
        "输入参数": {
            "a": "第一个操作数（数值或可解析为数值的字符串）",
            "b": "第二个操作数（数值或可解析为数值的字符串）",
        },
        "返回值": {"类型": "float", "含义": "a + b 的结果"},
        "调用方式": "calc.add(a, b)",
    },
    "subtract": {
        "函数名": "subtract",
        "功能": "两个数值的减法运算",
        "输入参数": {
            "a": "被减数（数值）",
            "b": "减数（数值）",
        },
        "返回值": {"类型": "float", "含义": "a - b 的结果"},
        "调用方式": "calc.subtract(a, b)",
    },
    "multiply": {
        "函数名": "multiply",
        "功能": "两个数值的乘法运算",
        "输入参数": {
            "a": "第一个因数（数值）",
            "b": "第二个因数（数值）",
        },
        "返回值": {"类型": "float", "含义": "a * b 的结果"},
        "调用方式": "calc.multiply(a, b)",
    },
    "divide": {
        "函数名": "divide",
        "功能": "两个数值的除法运算（除数不能为零）",
        "输入参数": {
            "a": "被除数（数值）",
            "b": "除数（数值，不能为0）",
        },
        "返回值": {"类型": "float", "含义": "a / b 的结果"},
        "调用方式": "calc.divide(a, b)",
    },

    # ============ 统计计算 ============
    "mean": {
        "函数名": "mean",
        "功能": "计算数值列表的算术平均值",
        "输入参数": {
            "values": "数值列表（List[Any]，会自动清洗为浮点数）",
        },
        "返回值": {"类型": "float", "含义": "列表中有效数值的平均值"},
        "调用方式": "calc.mean(values)",
    },
    "max_value": {
        "函数名": "max_value",
        "功能": "找出数值列表中的最大值",
        "输入参数": {
            "values": "数值列表（List[Any]，会自动清洗）",
        },
        "返回值": {"类型": "float", "含义": "列表中的最大值"},
        "调用方式": "calc.max_value(values)",
    },
    "min_value": {
        "函数名": "min_value",
        "功能": "找出数值列表中的最小值",
        "输入参数": {
            "values": "数值列表（List[Any]，会自动清洗）",
        },
        "返回值": {"类型": "float", "含义": "列表中的最小值"},
        "调用方式": "calc.min_value(values)",
    },
    "sum_values": {
        "函数名": "sum_values",
        "功能": "计算数值列表的总和",
        "输入参数": {
            "values": "数值列表（List[Any]，会自动清洗）",
        },
        "返回值": {"类型": "float", "含义": "列表中有效数值的总和"},
        "调用方式": "calc.sum_values(values)",
    },

    # ============ 比较计算 ============
    "compare_greater_than": {
        "函数名": "compare_greater_than",
        "功能": "判断 a 是否大于 b",
        "输入参数": {
            "a": "被比较值（数值）",
            "b": "比较基准值（数值）",
        },
        "返回值": {"类型": "bool", "含义": "a > b 则为 True，否则为 False"},
        "调用方式": "calc.compare_greater_than(a, b)",
    },
    "compare_less_than": {
        "函数名": "compare_less_than",
        "功能": "判断 a 是否小于 b",
        "输入参数": {
            "a": "被比较值（数值）",
            "b": "比较基准值（数值）",
        },
        "返回值": {"类型": "bool", "含义": "a < b 则为 True，否则为 False"},
        "调用方式": "calc.compare_less_than(a, b)",
    },
    "compare_equal": {
        "函数名": "compare_equal",
        "功能": "判断两个值是否相等（考虑容差）",
        "输入参数": {
            "a": "值 a（数值）",
            "b": "值 b（数值）",
            "tolerance": "容差值（float，默认0.01）",
        },
        "返回值": {"类型": "bool", "含义": "|a - b| <= tolerance 则为 True"},
        "调用方式": "calc.compare_equal(a, b, tolerance=0.01)",
    },
    "and_op": {
        "函数名": "and_op",
        "功能": "布尔与逻辑（兼容布尔值/数值/字符串输入）",
        "输入参数": {
            "a": "第一个操作数（任意类型，会转换为布尔值）",
            "b": "第二个操作数（任意类型，会转换为布尔值）",
        },
        "返回值": {"类型": "bool", "含义": "a AND b 的结果"},
        "调用方式": "calc.and_op(a, b)",
    },
    "or_op": {
        "函数名": "or_op",
        "功能": "布尔或逻辑（兼容布尔值/数值/字符串输入）",
        "输入参数": {
            "a": "第一个操作数（任意类型，会转换为布尔值）",
            "b": "第二个操作数（任意类型，会转换为布尔值）",
        },
        "返回值": {"类型": "bool", "含义": "a OR b 的结果"},
        "调用方式": "calc.or_op(a, b)",
    },
    "within_range": {
        "函数名": "within_range",
        "功能": "判断值是否在指定范围 [min_val, max_val] 内",
        "输入参数": {
            "value": "要判断的值（数值）",
            "min_val": "范围最小值（数值）",
            "max_val": "范围最大值（数值）",
        },
        "返回值": {"类型": "bool", "含义": "min_val <= value <= max_val 则为 True"},
        "调用方式": "calc.within_range(value, min_val, max_val)",
    },

    # ============ 基础财务计算 ============
    "rate_of_change": {
        "函数名": "rate_of_change",
        "功能": "计算变化率 (current - previous) / previous",
        "输入参数": {
            "current": "当期值（数值）",
            "previous": "前期值（数值，不能为0）",
        },
        "返回值": {"类型": "float", "含义": "变化率，即 (current - previous) / previous"},
        "调用方式": "calc.rate_of_change(current, previous)",
    },
    "percentage_ratio": {
        "函数名": "percentage_ratio",
        "功能": "计算百分比率：分子 / 分母 * 100",
        "输入参数": {
            "numerator": "分子（数值）",
            "denominator": "分母（数值，不能为0）",
        },
        "返回值": {"类型": "float", "含义": "百分比值，即 numerator / denominator * 100"},
        "调用方式": "calc.percentage_ratio(numerator, denominator)",
    },
}


# ======================================================================
# 格式化工具函数
# ======================================================================

def format_for_agent2a() -> str:
    """
    将原始函数注册表格式化为 Agent2A prompt 中的
    {available_atomic_capabilities} 文本。

    返回紧凑的函数列表描述，便于 LLM 了解可用能力。
    """
    lines = []
    for name, info in ORIGIN_FUNCTIONS.items():
        params = ", ".join(
            f"{p}: {desc}" for p, desc in info["输入参数"].items()
        )
        ret = info["返回值"]
        lines.append(
            f"- {info['调用方式']}  // {info['功能']}  "
            f"输入: ({params})  "
            f"返回: {ret['类型']}({ret['含义']})"
        )
    return "\n".join(lines)


def format_for_agent2b() -> str:
    """
    将原始函数注册表格式化为 Agent2B prompt 中的
    {atomic_library_doc} 文本。

    返回结构化的函数文档，便于 LLM 生成调用代码。
    """
    lines = ["## 已有原子函数库（origin）", ""]
    for name, info in ORIGIN_FUNCTIONS.items():
        lines.append(f"### {name}")
        lines.append(f"  功能: {info['功能']}")
        lines.append(f"  调用: {info['调用方式']}")
        lines.append(f"  输入参数:")
        for p, desc in info["输入参数"].items():
            lines.append(f"    - {p}: {desc}")
        ret = info["返回值"]
        lines.append(f"  返回值: {ret['类型']} — {ret['含义']}")
        lines.append("")
    return "\n".join(lines)
