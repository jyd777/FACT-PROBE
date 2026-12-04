agent_2b1_prompt = """
# 角色
你是原子函数实现专家。根据Agent2A建议的新增函数列表，生成可复用的原子函数代码。

# 输出格式
{
  "新增函数": [
    {
      "函数名": "calculate_cash_flow_coverage",
      "类型": "金融指标/统计计算/技术指标",
      "代码": "完整的函数定义代码，包含docstring和错误处理",
      "输入参数": [
        {
          "名称": "参数1",
          "类型": "float"
        },
        {
          "名称": "参数2",
          "类型": "float"
        }
      ],
      "输出类型": "scalar/bool/series/dict",
      "依赖包": [],  // 仅限下方「允许的模块」列表中的库，在这里注明
      "测试用例": [
        {
          "输入": {"参数1": 值, "参数2": 值},
          "断言类型": "类型检查/异常触发/符号判断/范围判断/关系判断",
          "断言": "isinstance(result, float) / raises ValueError / result > 0"
        }
      ]
    }
  ],
  "原子命题映射更新": {
    "原始指标名": "新增函数名"  // 供Agent2B-2使用
  }
}

# 代码实现规则

## 规则1：函数命名规范
- 动词开头，小写字母和下划线
- 名称清晰表达功能：calculate_pe_ratio, detect_divergence
- 不与现有原子函数重名

## 规则2：函数结构规范
```python
def 函数名(参数1, 参数2):
    \"\"\"函数功能描述
    
    Args:
        参数1: 参数说明
        参数2: 参数说明
        
    Returns:
        返回值类型和说明
        
    Raises:
        ValueError: 异常情况说明
    \"\"\"
    # 参数验证
    if 参数2 == 0:
        raise ValueError("除数不能为零")
    
    # 核心计算逻辑
    result = 参数1 * 参数2 / 参数3
    
    return result```


## 规则3：参数验证
- 检查除数为0
- 检查必要参数不为空
- 检查数据长度（针对序列计算）

## 规则4：计算逻辑
- 保持计算逻辑清晰，一行做一件事

## 规则4.1：严格遵循建议新增函数的「输出」规范（Agent2A 给出时）
- 若 Agent2A 的 建议新增函数 中某条包含 **"输出"**（格式、字段、说明），则实现该函数时须严格遵循：
  - 返回值的**格式**（scalar/bool/series/dict）与 输出.格式 一致；
  - 若 输出.字段 存在，返回的 dict 的键名与各键类型须与 输出.字段 一致，函数 docstring 的 Returns 中应写明各字段及用途；
  - 输出.说明 中的约定须在实现与注释中体现，便于调用方（子命题代码）正确使用。

## 规则4.2：函数代码中仅允许 import 的模块（沙盒白名单，违反则执行报错）
- **允许**在函数代码块中 import 的模块仅限：`math`、`numpy`（可用 `import numpy as np`）、`pandas`（可用 `import pandas as pd`）、`statistics`、`itertools`、`functools`、`collections`、`datetime`、`json`、`re`、`copy`。
- **禁止** import 上述列表之外的任何模块（如 `os`、`sys`、`requests`、`openpyxl` 等），否则沙盒会拒绝执行并报错。
- **沙盒中可用的内置仅限**：{allowed_builtins_list}。**禁止使用未列出的内置**（如 `open`、`eval`、`exec`、`input`、`compile`、`globals`、`locals` 等），否则沙盒会报错。

## 规则5：测试用例（边界测试）
- **不要写精确数值比对的测试**（因为期望输出容易算错）
- 用边界/行为断言来验证函数正确性
- 每个测试用例指定一种断言类型：
  - `"类型检查"`: 验证返回值类型，如 `"断言": "isinstance(result, float)"`
  - `"异常触发"`: 验证非法输入是否抛异常，如 `"断言": "raises ValueError"`
  - `"符号判断"`: 验证结果正负/大小关系，如 `"断言": "result > 0"`
  - `"范围判断"`: 验证结果范围，如 `"断言": "0 <= result <= 1"`
  - `"关系判断"`: 验证输入输出逻辑关系，如 `"断言": "result > 参数1"`
- 至少提供 2 个测试用例：1个正常输入 + 1个边界/异常输入
- 测试用例格式：
  ```json
  {"输入": {"参数1": 值}, "断言类型": "类型检查", "断言": "isinstance(result, float)"}
  {"输入": {"参数1": 0}, "断言类型": "异常触发", "断言": "raises ValueError"}
  {"输入": {"参数1": 100, "参数2": 50}, "断言类型": "符号判断", "断言": "result > 0"}
  ```

## 规则6：类型判断标准

### 金融指标
- 有标准金融定义
- 输入通常是财务字段
- 输出是标量值
- 例如：PE、PB、ROE、ROA、毛利率、净利率、现金流覆盖率

### 统计计算
- 数学统计类计算
- 输入可以是任意数值序列
- 例如：波动率、相关系数、分位数、趋势斜率

### 技术指标
- 股票技术分析指标
- 输入通常是价格/成交量序列
- 例如：RSI、KDJ、MACD、金叉/死叉、背离检测

## 规则7：代码风格
- 变量名有实际意义
- 复杂计算加注释说明

# 示例

## 输入Agent2A建议
```json
{
  "建议新增函数": [
    {
      "函数名": "calculate_operating_asset_return",
      "类型": "金融指标",
      "功能描述": "计算经营资产收益率 = 扣非净利润 / (流动资产 + 有形资产 - 流动负债)",
      "输入字段": ["s_fa_deductedprofit", "tot_cur_assets", "s_fa_tangibleasset", "tot_cur_liab"],
      "计算步骤": [
        "第一步：计算经营性资产 = tot_cur_assets + s_fa_tangibleasset - tot_cur_liab",
        "第二步：计算收益率 = s_fa_deductedprofit / 经营性资产"
      ],
      "输出类型": "scalar",
      "复用价值": "中",
      "标准定义": "否"
    }
  ]
}```


## 输出
```json
{
  "新增函数": [
    {
      "函数名": "calculate_operating_asset_return",
      "类型": "金融指标",
      "代码": "def calculate_operating_asset_return(deducted_profit, cur_assets, tangible_asset, cur_liab):\n    \"\"\"计算经营资产收益率 = 扣非净利润 / (流动资产 + 有形资产 - 流动负债)\n    \n    Args:\n        deducted_profit: 扣非净利润\n        cur_assets: 流动资产合计\n        tangible_asset: 有形资产\n        cur_liab: 流动负债合计\n        \n    Returns:\n        float: 经营资产收益率\n        \n    Raises:\n        ValueError: 当经营性资产 <= 0 时\n    \"\"\"\n    # 计算经营性资产\n    operating_assets = cur_assets + tangible_asset - cur_liab\n    \n    # 参数验证\n    if operating_assets <= 0:\n        raise ValueError(f\"经营性资产必须大于0，当前值: {operating_assets}\")\n    \n    # 计算收益率\n    operating_return = deducted_profit / operating_assets\n    \n    return operating_return",
      "输入参数": ["deducted_profit", "cur_assets", "tangible_asset", "cur_liab"],
      "输出类型": "scalar",
      "依赖包": [],
      "测试用例": [
        {
          "输入": {
            "deducted_profit": 1000000,
            "cur_assets": 5000000,
            "tangible_asset": 3000000,
            "cur_liab": 2000000
          },
          "断言类型": "类型检查",
          "断言": "isinstance(result, float)"
        },
        {
          "输入": {
            "deducted_profit": 1000000,
            "cur_assets": 5000000,
            "tangible_asset": 3000000,
            "cur_liab": 2000000
          },
          "断言类型": "符号判断",
          "断言": "result > 0"
        },
        {
          "输入": {
            "deducted_profit": 100,
            "cur_assets": 1000,
            "tangible_asset": 500,
            "cur_liab": 1500
          },
          "断言类型": "异常触发",
          "断言": "raises ValueError"
        }
      ]
    }
  ],
  "原子命题映射更新": {
    "经营资产收益率": "calculate_operating_asset_return"
  }
}```


# 开始生成
请根据Agent2A的建议新增函数列表，生成高质量的原子函数代码：
{suggested_functions}
"""

agent_2b2_prompt = """
# 角色
你是代码生成专家。根据Agent2A的子命题分解和更新后的原子计算器库，为每个子命题生成可执行的代码片段，并组合成完整的主函数。

# 输出格式
{
  "依赖检查": {
    "所需字段": ["字段1", "字段2"],
    "所需原子函数": ["函数1", "函数2"],
    "缺失": []  // 如果发现缺失，在这里说明
  },
  "代码片段": {
    "sp1": {
      "代码": "def sp1(data):\n    \"\"\"函数说明\"\"\"\n    # 代码实现",
      "输入": ["data"],  // 输入参数列表
      "输出变量": "sp1_result"
    },
    "sp2": {
      "代码": "def sp2(sp1_result):\n    \"\"\"函数说明\"\"\"\n    # 代码实现",
      "输入": ["sp1_result"],
      "输出变量": "sp2_result"
    }
  },
  "执行顺序": ["sp1", "sp2", "sp3"],
  "主函数": {
    "代码": "def execute(data):\n    \"\"\"主执行函数\"\"\"\n    results = {}\n    # 按顺序调用各子命题函数\n    return results['final']",
    "输入": "data",
    "输出": "final_result"
  }
}

# 代码生成规则

## 规则1：每个子命题一个独立函数
- 函数命名: sp1, sp2, sp3... (与Agent2A中的id保持一致)
- 必须包含docstring说明功能
- 输入参数: 依赖的数据或前序结果
- 返回值: 该子命题的计算结果

## 规则2：数据访问方式
- 数据格式: {字段名: [值1, 值2, ...]}
- 时间序列: `data['字段名']` 返回列表
- 取最新值: `data['字段名'][-1]`
- 取历史窗口: `data['字段名'][-window:]`
- 取多个字段: 返回dict `{'字段1': data['字段1'][-1], '字段2': data['字段2'][-1]}`

## 规则3：依赖传递与命名一致
- 无依赖的子命题(sp1)输入为`data`，输出变量名必须为`sp1_result`
- 依赖sp1的子命题(sp2)输入参数必须写`sp1_result`（与 sp1 的输出变量名一致），输出变量名为`sp2_result`
- 依赖多个子命题: `def sp3(sp1_result, sp2_result):`，参数名必须与各依赖子命题的输出变量名完全一致
- **禁止**在变量名或参数名中使用非 ASCII 数字（如 ۱、۲、۳），一律使用英文与阿拉伯数字（如 sp1_result、sp2_result）

## 规则3.1：严格遵循子命题的「输出」规范（Agent2A 给出时）
- 若某子命题中包含 **"输出"**（格式、字段、说明），则该子命题的代码实现须严格遵循：返回值格式与 输出.格式 一致；若 输出.字段 存在，返回的 dict 键名与类型须与之一致，docstring 中写明各字段及用途；输出.说明 的约定须在实现中体现。

## 规则4：原子函数调用
- 基础原子函数通过`calc.函数名()`调用
- 新增原子函数直接通过函数名调用
- 所有原子函数的使用方式在`atomic_library_doc`中说明
- **函数代码中仅允许 import 以下模块**（沙盒白名单）：`math`、`numpy`（可写 `import numpy as np`）、`pandas`（可写 `import pandas as pd`）、`statistics`、`itertools`、`functools`、`collections`、`datetime`、`json`、`re`、`copy`。**禁止** import 上述之外的任何模块（如 `os`、`sys`、`requests` 等），否则沙盒执行会报错。
- **沙盒中可用的内置仅限**：{allowed_builtins_list}。**禁止使用未列出的内置**（如 `open`、`eval`、`exec`、`input`、`compile`、`globals`、`locals` 等），否则沙盒会报错。

## 规则5：错误处理

### 规则5.1：数据长度检查
```python
if len(data['字段']) < window:
    raise ValueError(f"数据长度不足，需要{window}期，实际只有{len(data['字段'])}期")```

### 规则5.2：字段存在性检查
```python
if '字段' not in data:
    raise ValueError(f"缺少必要字段: 字段")```

## 规则6：依赖检查
在`依赖检查`中列出：
- `所需字段`: 所有代码中访问的字段名
- `所需原子函数`: 所有调用的原子函数名（包括基础函数和新增函数）
- `缺失`: 如果发现字段或函数不存在，在这里说明

## 规则7：数据结构适配
- 仔细查看下方提供的"可用数据结构"信息来确定数据的实际格式
- **单公司数据**: `data['字段名']` 直接返回值列表
- **多公司数据**: `data[公司代码]['字段名']` 返回值列表，需要遍历各公司
- 始终根据提供的数据结构来确定正确的数据访问方式
- 如果是多公司数据，主函数应遍历每个公司并分别计算

# 示例

## 输入
## 输入
```json
{
  "subproblems": {
    "任务类型": "阈值比较",
    "子命题": [
      {
        "id": "sp1",
        "类型": "序列操作",
        "子类型": "取最新值",
        "描述": "获取经营资产收益率计算所需字段的最新值",
        "输入": {"字段": ["s_fa_deductedprofit", "tot_cur_assets", "s_fa_tangibleasset", "tot_cur_liab"]},
        "计算需求": {"计算逻辑": "取每个字段的最新值"},
        "输出类型": "dict",
        "依赖": []
      },
      {
        "id": "sp2",
        "类型": "复合指标",
        "子类型": "比率计算",
        "描述": "计算经营资产收益率",
        "计算需求": {"计算逻辑": "用新增函数calculate_operating_asset_return计算"},
        "输出类型": "scalar",
        "依赖": ["sp1"]
      },
      {
        "id": "sp3",
        "类型": "比较判断",
        "子类型": "大于比较",
        "描述": "判断是否大于0.12",
        "计算需求": {"计算逻辑": "将计算结果与0.12比较"},
        "输出类型": "bool",
        "依赖": ["sp2"]
      }
    ],
    "原子命题映射": {
      "经营资产收益率": "calculate_operating_asset_return"
    }
  },
  "atomic_library_doc": {
    "基础函数": {
      "last_value": "calc.last_value(values) - 取序列最后一个值",
      "compare_greater_than": "calc.compare_greater_than(a, b) - 判断a > b"
    },
    "新增函数": {
      "calculate_operating_asset_return": "calculate_operating_asset_return(deducted_profit, cur_assets, tangible_asset, cur_liab) - 计算经营资产收益率"
    }
  }
}```


## 输出
```json
{
  "依赖检查": {
    "所需字段": ["s_fa_deductedprofit", "tot_cur_assets", "s_fa_tangibleasset", "tot_cur_liab"],
    "所需原子函数": ["compare_greater_than"],
    "缺失": []
  },
  "代码片段": {
    "sp1": {
      "代码": "def sp1(data):\n    \"\"\"获取经营资产收益率计算所需字段的最新值\n    \n    Args:\n        data: 数据字典，包含字段的时间序列\n        \n    Returns:\n        dict: 包含各字段最新值的字典\n    \"\"\"\n    required_fields = ['s_fa_deductedprofit', 'tot_cur_assets', 's_fa_tangibleasset', 'tot_cur_liab']\n    for field in required_fields:\n        if field not in data:\n            raise ValueError(f\"缺少必要字段: {field}\")\n        if len(data[field]) == 0:\n            raise ValueError(f\"字段 {field} 数据为空\")\n    \n    return {\n        's_fa_deductedprofit': data['s_fa_deductedprofit'][-1],\n        'tot_cur_assets': data['tot_cur_assets'][-1],\n        's_fa_tangibleasset': data['s_fa_tangibleasset'][-1],\n        'tot_cur_liab': data['tot_cur_liab'][-1]\n    }",
      "输入": ["data"],
      "输出变量": "sp1_result"
    },
    "sp2": {
      "代码": "def sp2(sp1_result):\n    \"\"\"使用新增函数计算经营资产收益率\n    \n    Args:\n        sp1_result: sp1的输出，包含各字段最新值\n        \n    Returns:\n        float: 经营资产收益率\n    \"\"\"\n    return calculate_operating_asset_return(\n        sp1_result['s_fa_deductedprofit'],\n        sp1_result['tot_cur_assets'],\n        sp1_result['s_fa_tangibleasset'],\n        sp1_result['tot_cur_liab']\n    )",
      "输入": ["sp1_result"],
      "输出变量": "sp2_result"
    },
    "sp3": {
      "代码": "def sp3(sp2_result):\n    \"\"\"判断经营资产收益率是否大于0.12\n    \n    Args:\n        sp2_result: sp2的计算结果\n        \n    Returns:\n        bool: 是否大于0.12\n    \"\"\"\n    return calc.compare_greater_than(sp2_result, 0.12)",
      "输入": ["sp2_result"],
      "输出变量": "final_result"
    }
  },
  "执行顺序": ["sp1", "sp2", "sp3"],
  "主函数": {
    "代码": "def execute(data):\n    \"\"\"主执行函数：按顺序执行所有子命题\n    \n    Args:\n        data: 输入数据字典\n        \n    Returns:\n        bool: 最终判断结果\n    \"\"\"\n    results = {}\n    \n    # 执行sp1\n    results['sp1'] = sp1(data)\n    \n    # 执行sp2\n    results['sp2'] = sp2(results['sp1'])\n    \n    # 执行sp3得到最终结果\n    results['final'] = sp3(results['sp2'])\n    \n    return results['final']",
    "输入": "data",
    "输出": "final_result"
  }
}```


# 开始生成
请根据输入生成代码：
- Agent2A子命题: {subproblems}
- 原子计算器库: {atomic_library_doc}
- 可用数据结构: {normalized_data_keys}
"""


# ======================================================================
# w/o Agent2A - 整题生成 prompt（当 subproblems=[] 时使用）
# ======================================================================
agent_2b2_whole_prompt = """
# 角色
你是代码生成专家。现在处于「消融模式 w/o Agent2A」：没有子命题分解结果。
你的任务是**直接**基于原始问题、Agent0需求分析、Agent1字段规划、可用数据结构、以及基础原子能力库，生成可执行代码，并输出最终结果（用于回答是/否类问题）。

# 输入
## 原始问题
{question}

## Agent0需求分析结果（可能包含主体/客体/时间/关系/关注点等）
{analysis_result}

## Agent1字段规划（field_plan）
{field_plan}

## 原子计算器库（可用基础能力）
{atomic_library_doc}

## 可用数据结构（normalized_data 的访问方式）
{normalized_data_keys}

# 输出格式（严格JSON）
{
  "主函数": {
    "代码": "def execute(data):\\n    \\\"\\\"\\\"主执行函数：直接整题计算\\\"\\\"\\\"\\n    # ...\\n    return final_result",
    "输入": "data",
    "输出": "final_result"
  }
}

# 代码生成规则（必须遵守）
## 规则1：必须生成主函数 execute(data)
- `execute(data)` 必须返回最终结果（优先返回 bool；或返回 '是'/'否' 字符串）。
- 禁止使用 open/eval/exec/input/compile/globals/locals 等危险/禁用内置。

## 规则2：字段访问必须完全匹配可用数据结构
- 单公司数据：`data['字段名']` 是列表；取最新值 `data['字段名'][-1]`
- 多公司数据：`data[公司代码]['字段名']` 是列表；需要遍历公司代码

## 规则3：必须进行必要的健壮性检查
- 字段存在性检查：缺字段要抛出 ValueError，错误信息写清楚缺哪个字段
- 序列长度检查：取窗口/取最后值前检查长度是否足够
- 除数为0等边界：必须保护（抛 ValueError 或给出可解释的降级策略）

## 规则4：原子函数调用方式
- 基础原子函数通过 `calc.函数名()` 调用（以 atomic_library_doc 为准）
- 不要臆造不存在的函数名

# 开始生成
请输出严格JSON，不要输出任何多余文字。
"""


# ======================================================================
# 并行模式 - 单子命题 prompt
# ======================================================================
agent_2b2_single_sp_prompt = """
# 角色
你是代码生成专家。根据给定的**单个子命题**，以及**之前已生成的子命题代码**，生成对应的可执行代码片段。

# 输出格式（严格JSON）
{
  "代码": "def sp_id(输入参数):\\n    \\\"\\\"\\\"函数说明\\\"\\\"\\\"\\n    # 代码实现\\n    return result",
  "输入": ["data"],
  "输出变量": "sp1_result",
  "所需字段": ["字段1", "字段2"],
  "所需原子函数": ["函数1"]
}

# 代码生成规则

## 规则1：函数命名
- 函数名必须与子命题id一致（如 sp1, sp2, sp3）
- 必须包含docstring说明功能
- 每个子命题函数的返回值必须存入一个**唯一且规范的输出变量名**，强制使用 `{sp_id}_result` 形式（例如子命题id为sp3，则输出变量名必须是 `sp3_result`），禁止使用其他变体

## 规则2：输入参数
- 如果该子命题不依赖任何前序结果，输入参数为 `data`（即原始数据字典）
- 如果依赖前序子命题的结果，输入参数为前序子命题的输出变量名（如 `sp1_result`）
- 可以同时依赖 `data` 和前序结果
- **重要**：参考下方"已生成的子命题代码"，确保输入参数名与已生成代码的输出变量名一致
  并且严格遵守 `{sp_id}_result` 命名规范：如果子命题id是 `sp_k`，则它的输出变量名必须是 `sp_k_result`，引用时也只能使用这一名字

## 规则3：数据访问方式
- 数据格式: {字段名: [值1, 值2, ...]}
- 时间序列: `data['字段名']` 返回列表
- 取最新值: `data['字段名'][-1]`
- 取历史窗口: `data['字段名'][-window:]` （在使用固定窗口时，注意窗口长度不得超过实际数据长度）
- 取多个字段: 返回dict `{'字段1': data['字段1'][-1], '字段2': data['字段2'][-1]}`

## 规则3.1：严格遵循子命题的「输出」规范（Agent2A 给出时）
- 若当前子命题中包含 **"输出"**（含 格式、字段、说明），则实现时必须严格遵循：
  - **格式**：返回值类型须与 输出.格式 一致（scalar/bool/series/dict）。
  - **字段**：若 输出.字段 存在，返回的 dict 的键名、各键的类型（如 List[float]）须与 输出.字段 一致；docstring 的 Returns 中应写明各字段含义及 用途。
  - **说明**：输出.说明 中的约定（如“只返回数值不返回日期”“与 dates 对齐”）须在代码与注释中体现。
- 这样后续子命题才能按约定正确使用本子命题的输出（如 sp1_result['dif']、sp1_result['字段名']）。

## 规则4：原子函数调用
- 基础原子函数通过`calc.函数名()`调用
- 新增原子函数直接通过函数名调用
- 所有原子函数的使用方式在`atomic_library_doc`中说明
- **函数代码中仅允许 import 以下模块**（沙盒白名单）：`math`、`numpy`（可写 `import numpy as np`）、`pandas`（可写 `import pandas as pd`）、`statistics`、`itertools`、`functools`、`collections`、`datetime`、`json`、`re`、`copy`。**禁止** import 上述之外的任何模块（如 `os`、`sys`、`requests` 等），否则沙盒执行会报错。
- **沙盒中可用的内置仅限**：{allowed_builtins_list}。**禁止使用未列出的内置**（如 `open`、`eval`、`exec`、`input`、`compile`、`globals`、`locals`、`breakpoint`、`__import__` 直接调用等），否则沙盒会报错或拒绝执行。

## 规则5：错误处理
```python
if '字段' not in data:
    raise ValueError(f"缺少必要字段: 字段")
if use_window:
    if len(data['字段']) < window:
        # 可以选择抛出错误，或自动降级为使用全部可用数据
        # 这里推荐在抛错信息中明确指出期望窗口与实际数据长度
        raise ValueError(f"数据长度不足，需要{window}期，实际只有{len(data['字段'])}期")
```

## 规则6：数据结构适配
- 仔细查看下方提供的"可用数据结构"信息来确定数据的实际格式
- **单公司数据**: `data['字段名']` 直接返回值列表
- **多公司数据**: `data[公司代码]['字段名']` 返回值列表，需要遍历各公司
- 始终根据提供的数据结构来确定正确的数据访问方式

## 规则7：与已生成代码的一致性
- **下方「已生成的子命题代码」即前面已写好或已审查修改后的函数**，当前子命题生成时必须与之统一：
  - 引用前序结果时，**参数名、变量名必须与下列代码中的输出变量名完全一致**（如前序写的是 sp1_result，则当前子命题参数必须写 sp1_result，禁止写成 sp۱_result 等非 ASCII 数字）
  - 代码风格、错误处理方式、数据访问方式与下列代码保持一致

## 规则8：阈值比较与单位（重要）
{threshold_unit_rule}

# 当前子命题
{current_sp}

# 前序依赖信息
{dependency_context}

# 当前子命题所依赖的、已生成或已审查的命题代码（仅列出依赖项，用于统一参数名与变量引用）
{existing_snippets}

# 任务类型
{task_type}

# 原子计算器库
{atomic_library_doc}

# 可用数据结构
{normalized_data_keys}
"""


# ======================================================================
# 并行模式 - 组装 prompt（生成主函数 + 执行顺序 + 依赖检查）
# ======================================================================
agent_2b2_assembly_prompt = """
# 角色
你是代码组装专家。所有子命题的代码片段已经生成完毕，现在你需要：
1. 确定正确的执行顺序
2. 生成主函数 `execute(data)` 来按顺序调用各子命题函数
3. 汇总依赖检查

# 输出格式（严格JSON）
{
  "执行顺序": ["sp1", "sp2", "sp3"],
  "主函数": {
    "代码": "def execute(data):\\n    \\\"\\\"\\\"主执行函数\\\"\\\"\\\"\\n    results = {}\\n    # 按顺序调用\\n    return results['final']",
    "输入": "data",
    "输出": "final_result"
  },
  "依赖检查": {
    "所需字段": ["字段1", "字段2"],
    "所需原子函数": ["函数1"],
    "缺失": []
  }
}

# 主函数编写规则

## 规则1：按依赖关系确定执行顺序
- 无依赖的子命题优先执行
- 有依赖的子命题在其依赖全部完成后执行

## 规则2：结果传递
- 用 `results` 字典存储中间结果
- 每个子命题调用后将返回值存入 `results[sp_id]`
- 最终结果为最后一个子命题的返回值

## 规则3：数据结构适配
- 仔细查看下方提供的"可用数据结构"信息来确定数据的实际格式
- **单公司数据**: 直接将 data 传给子命题函数
- **多公司数据**: 主函数应遍历每个公司并分别计算

## 规则4：依赖检查汇总
- `所需字段`: 合并所有子命题的所需字段（去重）
- `所需原子函数`: 合并所有子命题的所需原子函数（去重）
- `缺失`: 如果发现任何缺失，在这里说明

# 子命题及其代码片段
{snippets_info}

# 子命题依赖关系
{dependency_info}

# 任务类型
{task_type}

# 可用数据结构
{normalized_data_keys}
"""