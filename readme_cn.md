# FACT-PROBE

[English](README.md) | **简体中文**

基于大语言模型（LLM）的多智能体流水线，面向**金融**与**电力**两类结构化数据库，将自然语言问题自动转化为：需求分析 → 字段规划 → SQL 取数 → 逻辑分解 → 代码生成 → 沙盒验证 → 执行求值 → 最终答案。

![金融核查示例、现有方法的局限与 FACT-PROBE 的设计](assets/figures/fig-intro.png)

---

## 项目简介

各智能体 与系统组件读写同一块共享状态，逐步完成从问题理解到数值计算的完整链路。当代码执行失败时，`回退推理器` 会基于已查询的数据进行兜底推理。

### 核心流程

![需求解析、数据库查询、程序执行、函数复用和回退推理的工作流程](assets/figures/fig-frame.png)

```
用户问题 (question)
  ↓
Step 1  需求分析器        → analysis_result
  ↓
Step 2  字段规划器   → field_plan
  ↓
Step 3  数据查询模块              → 执行 SQL，获取原始 DataFrame
  ↓
Step 4  数据序列化器              → normalized_data
  ↓
Step 5  子任务规划器        → subproblems, suggested_new_functions
  ↓
Step 6  函数实现器  → new_atomic_functions
  ↓
Step 7  沙盒验证 + 代码验证器  → verified_functions, sandbox_results
  ↓
Step 8  代码生成器      → code_snippets, main_function
  ↓
Step 9  执行器 + 代码修复器      → execution_result
  ↓
Step 10 最终答案生成              → final_answer
        （需要回退时由回退推理器作答）
```

### 支持领域

| 分支 | `--pipeline` | 默认数据集目录 | 默认 MySQL 库 |
|------|--------------|----------------|---------------|
| 金融 | `finance` | `dataset/finance/` | `finance` |
| 电力 | `power` | `dataset/power/` | `power_models` |

---

## 目录结构

```
.
├── pipeline.py              # 主流水线入口（run_pipeline）
├── test_pipeline.py         # 批量测试脚本（并发跑数据集）
├── database_info.py         # 金融字段中文含义与单位映射
├── agent/                   # 各智能体 实现
├── prompt/                  # 各智能体 的 Prompt 模板（含 finance / power 分支）
├── tool/                    # 系统组件
│   ├── database_manage.py   # MySQL 连接与 SQL 构建
│   ├── data_serialize.py    # DataFrame → normalized_data
│   ├── sandbox.py           # 安全执行 LLM 生成代码
│   ├── atomatic_calculator/ # 预置原子计算函数库
│   └── power_pipeline_context.py
├── metric_label_maps/       # 电力设备指标字段说明
├── dataset/                 # 测试数据集（JSON，随代码提供）
│   ├── finance/
│   └── power/
└── output/                  # 测试输出目录（运行后自动生成）
```

---

安装 Python 依赖：`python -m pip install -r requirements.txt`。

### MySQL 数据库

- 金融：需导入 `finance` 库（含 `stock_jbm_factors` 等表）。
- 电力：需导入 `power_models` 库（各设备物理量表，字段说明见 `metric_label_maps/`）。

默认连接配置在 `test_pipeline.py` 顶部：

```python
DB_CONFIG = dict(
    host="localhost",
    port=3306,
    user="root",
    password=os.environ.get("FACT_PROBE_MYSQL_PASSWORD", ""),
    database="finance",
)
```

运行前请将 MySQL 密码设为环境变量 `FACT_PROBE_MYSQL_PASSWORD`。请按本地环境修改 `host` / `user` / `password`，或通过 `--mysql-database` 覆盖库名。

### LLM API

通过命令行传入，或在 `agent/base_agent.py` 中配置默认值：

```bash
python test_pipeline.py \
  --model deepseek-v3-huawei-910b \
  --api-key YOUR_API_KEY \
  --base-url https://your-api-endpoint/v1
```

可选环境变量：

| 变量 | 说明 |
|------|------|
| `FINBENCH_MAX_REQUESTS_PER_MINUTE` | 全局 LLM 请求速率限制（次/分钟） |
| `FINBENCH_MAX_TOKENS` | 单次请求最大 token 数 |
| `POWER_MYSQL_SCHEMA` | 电力表所在 schema，默认 `power_models` |

---

## 数据集格式

`test_pipeline.py` 从 `dataset/` 下读取 `.json` 文件。每个 QA 条目通常包含：

```json
{
  "qa_id": "L1_001",
  "question": "某公司在2024年Q1的ROE是否超过15%？",
  "answer": "是",
  "indicator": ["roe"],
  "data_ids": [12345, 12346],
  "stcode": "600000.SH"
}
```

每道题的 `indicator` 都是数据库指标字段名的数组，单指标题也使用数组。
`data_ids` 存放参考记录 ID。`qa_type` 表示题目类型，电力题的 `device_names` 存放设备名称。计算明细中的公式输入角色、观测值和显示名称单独保留。

JSON 根结构支持：

- 直接为 **数组** `[{qa...}, ...]`
- 或为 **对象**，且内含 `qa` / `qa_list` / `data` / `questions` / `items` / `records` 之一

> 电力设备映射 `table_device.json` 会自动跳过；可用 `--dataset-file` 指定单个题目文件。

---

## 运行 test_pipeline.py

### 常用参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--pipeline` | `finance` | 处理分支：`finance` / `power` |
| `--dataset-dir` | 按 pipeline 自动选择 | 自定义数据集目录 |
| `--mysql-database` | `finance` 或 `power_models` | 覆盖 MySQL 库名 |
| `--test-mode` | `first` | `first`：每文件只测首条；`all`：测全部 QA |
| `--dataset-file` | 无（处理全部 JSON） | 指定单个数据集文件 |
| `--output-base` | `output` | 输出目录名 |
| `--max-workers-per-dataset` | `4` | 单个 JSON 文件内并行 QA 数 |
| `--max-dataset-files` | `1` | 外层并行处理的 JSON 文件数 |
| `--model` | `model` | LLM 模型名称 |
| `--api-key` | 无 | LLM API Key |
| `--base-url` | 无 | LLM API Base URL |
| `--code-generation-mode` | `batch` | `batch`：一次性生成所有子命题代码；`parallel`：逐子命题顺序生成 |
| `--review-each-subtask` | 关闭 | 在 `parallel` 模式下，每生成一条子命题代码后用 代码验证与修复器 审查 |
| `--enable-function-reuse` | 关闭 | 持久化沙盒验证通过的新函数，后续 QA 可 BM25 复用 |
| `--new-registry-top-k` | `5` | 函数复用时注入 子任务规划器 的公式条数上限 |
| `--new-registry-min-score` | `1.0` | BM25 最低分阈值 |
| `--resume-run ID` / `--run-id ID` | 新建测试 | 按 ID 恢复已有测试 |
| `--no-resume` | 关闭 | 显式新建测试，与续跑参数互斥 |

### 运行示例

**1. 快速冒烟测试（金融，单文件首条 QA）**

```bash
python test_pipeline.py \
  --dataset-file L1_简单对⻬与事实核查_600.json \
  --model deepseek-v3-huawei-910b \
  --api-key sk-xxx \
  --base-url https://api.example.com/v1
```

**2. 全量评测（金融，所有 QA，8 路并发）**

```bash
python test_pipeline.py \
  --test-mode all \
  --max-workers-per-dataset 8 \
  --max-dataset-files 6 \
  --model deepseek-v3-huawei-910b \
  --api-key sk-xxx \
  --base-url https://api.example.com/v1
```

**3. 电力设备问答**

```bash
python test_pipeline.py \
  --pipeline power \
  --test-mode all \
  --model deepseek-v3-huawei-910b \
  --api-key sk-xxx \
  --base-url https://api.example.com/v1
```

**4. 启用函数复用（跨 QA 积累原子函数）**

```bash
python test_pipeline.py \
  --test-mode all \
  --enable-function-reuse \
  --new-registry-top-k 5
```

**5. 函数库隔离与按 Run ID 续跑**

每次新建测试都会打印唯一的 Run ID，并在 `output/<RUN_ID>/` 下创建独立函数库。内置函数及其接口定义复制到 `original_functions/`，初始注册表及其中已登记的函数复制到 `functions/`。运行中新通过验证的函数及其注册信息也保存在本次运行的 `functions/` 中。

启用 `--enable-function-reuse` 后，后续题目可以检索同一次运行中已验证的函数。并发测试金融和电力时，分别启动两个进程并记下各自的 ID。即使共用同一个输出根目录，两个进程也各自读写自己的函数库。

续跑时传入原 Run ID，并重新提供 API 凭据。如果首次指定了 `--output-base`，续跑时使用同一目录。程序会打开该 ID 对应的函数库，从 `run_manifest.json` 恢复领域、模型、数据集和复用设置，并跳过已有完整检查点和评分结果的题目。同一 Run ID 同时只允许一个进程使用。

```bash
python test_pipeline.py --resume-run RUN_ID --base-url https://your-endpoint/v1 --api-key YOUR_API_KEY
```

---

## 输出说明

运行结束后，结果写入 `--output-base` 指定目录（默认 `output/`）。


### 输出文件

| 文件 | 说明 |
|------|------|
| `<qa_id>_blackboard.json` | 完整黑板快照（各智能体 中间结果、代码、执行日志等） |
| `<qa_id>_test_result.json` | 单条 QA 评测指标（`test-mode=first` 时） |
| `_test_summary.json` | 全局汇总（准确率、token 消耗、耗时等） |
| `<dataset_name>/_test_result.json` | 某数据集分组汇总（`test-mode=all` 时） |

### 评测指标

脚本会自动对比模型输出与标注答案，统计：

- **答案匹配率**（`answer_match`）
- **数据 ID 精确率 / 召回率**（`data_ids_precision` / `data_ids_recall`）
- **查询字段精确率 / 召回率**（`fields_precision` / `fields_recall`）
- **Token 消耗**与**单题耗时**
- **答案来源**（代码执行 / Fallback 等）

---

## 单独调用流水线

若只需对单个问题运行 pipeline（不经过测试脚本）：

```python
from pipeline import run_pipeline
from tool.database_manage import DatabaseManager

db = DatabaseManager(host="localhost", port=3306, user="root", password=os.environ.get("FACT_PROBE_MYSQL_PASSWORD", ""), database="finance")
db.connect()

blackboard = run_pipeline(
    question="某公司2024年Q1的ROE是否超过15%？",
    db_manager=db,
    model="deepseek-v3-huawei-910b",
    api_key="YOUR_API_KEY",
    base_url="https://your-api-endpoint/v1",
    pipeline="finance",
)

print(blackboard.get("final_answer"))
db.disconnect()
```

---

## 主要模块说明

| 模块 | 职责 |
|------|------|
| `需求分析器` | 解析问题语义：主体、指标、时间、条件等 |
| `字段规划器` | 匹配数据库字段、规划时间范围、生成查询计划 |
| `子任务规划器` | 将问题分解为可计算子命题，识别需新增的原子函数 |
| `函数实现与代码生成器` | 实现新函数并生成主计算代码 |
| `代码验证与修复器` | 沙盒/执行错误分析与代码修复 |
| `回退推理器` | 执行失败时给出回退答案，必要时将执行结果转换成最终判定 |
| `DatabaseManager` | MySQL 连接、按 field_plan 构建并执行 SQL |
| `DataSerializer` | 查询结果标准化，供后续智能体 使用 |
| `FunctionSandbox` | 受限环境安全执行 LLM 生成的 Python 函数 |
