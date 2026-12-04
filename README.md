# FACT-PROBE

**English** | [简体中文](readme_cn.md)

FACT-PROBE verifies natural-language claims against financial-market and power-grid databases. For a claim about a derived indicator, it identifies the underlying measurements, queries the relevant entities and time windows, and builds a Python program to check the claim against the retrieved records. The benchmark includes 750 financial and 500 power-grid questions covering simple alignment, numerical calculation, and rule judgment.

![A financial verification example showing the grounding and computation challenges addressed by FACT-PROBE](assets/figures/fig-intro.png)

## How verification works

![Architecture showing requirement parsing, database access, program generation and execution, the function library, and fallback reasoning](assets/figures/fig-frame.png)

| Stage | What happens |
| --- | --- |
| Requirement parsing | The requirement analyzer identifies the entity, indicator, time window, and decision criteria. The field planner maps these to database columns and query conditions. |
| Evidence retrieval | The database manager constructs and executes SQL. The serializer standardizes the returned records for the reasoning agents. |
| Program construction | The subtask planner decomposes the decision into computations. The function implementation agent supplies missing functions, and the code generator assembles the verification program. With reuse enabled, the planner can retrieve validated functions from earlier questions. |
| Execution and repair | The sandbox runs the functions and program. The verifier uses execution feedback to revise failing code. The agents share intermediate values and execution history through a common state. |
| Final verdict | The system returns the program result or invokes fallback reasoning when execution fails or the result still needs conversion into a verdict. |

## Repository layout

| Path | Contents |
| --- | --- |
| `pipeline.py` | Single-question entry point, `run_pipeline` |
| `test_pipeline.py` | Batch runner, checkpointing, and evaluation |
| `agent/`, `prompt/` | Agent implementations and domain-specific prompt templates |
| `tool/` | Database access, serialization, execution sandbox, and power-domain context |
| `tool/atomatic_calculator/` | Built-in functions and registry for reusable generated functions |
| `database_info.py`, `metric_label_maps/` | Financial field definitions and power equipment metric labels |
| `dataset/finance/`, `dataset/power/` | Benchmark questions and reference annotations |
| `output/` | Default directory for generated results |

## Setup

Install the dependencies from the project root:

```bash
python -m pip install -r requirements.txt
```

**Database.** Provide the MySQL observation tables separately. By default, finance uses the `finance` database, including `stock_jbm_factors`, and power uses `power_models`. Set the MySQL password through the `FACT_PROBE_MYSQL_PASSWORD` environment variable. Set the remaining connection details in `DB_CONFIG` in `test_pipeline.py`. Use `--mysql-database` to override the database name. For a different power schema, also set `POWER_MYSQL_SCHEMA`.

**Model.** Provide an OpenAI-compatible endpoint, model name, and API key through `--base-url`, `--model`, and `--api-key`. Optional environment variables include `FINBENCH_MAX_REQUESTS_PER_MINUTE` for rate limiting and `FINBENCH_MAX_TOKENS` for the token limit.

## Run the benchmark

Start with the first financial question in one file. Replace the model, endpoint, and key with your provider's values.

```bash
python test_pipeline.py --pipeline finance --dataset-file L1_简单对⻬与事实核查_600.json --test-mode first --model YOUR_MODEL --base-url https://your-endpoint/v1 --api-key YOUR_API_KEY
```

For the full financial or power benchmark, use the same API settings:

```bash
python test_pipeline.py --pipeline finance --test-mode all --max-workers-per-dataset 8 --max-dataset-files 6 --model YOUR_MODEL --base-url https://your-endpoint/v1 --api-key YOUR_API_KEY
python test_pipeline.py --pipeline power --test-mode all --model YOUR_MODEL --base-url https://your-endpoint/v1 --api-key YOUR_API_KEY
```

### Function library isolation and resuming a run

Each new run prints a unique Run ID and creates its own function library under `output/<RUN_ID>/`. Built-in functions and their signatures are copied to `original_functions/`. The initial registry and any functions it lists are copied to `functions/`. During the run, newly validated functions and their registry entries are saved in that run’s `functions/` directory.

With `--enable-function-reuse`, later questions can retrieve validated functions from the same run. To test finance and power concurrently, launch each in a separate process and keep both IDs. Each process reads and updates its own library, even when both use the same output base.

To resume, pass the original Run ID and supply the API credentials again. If you set `--output-base`, use the same directory. The runner reopens that run’s library, restores its domain, model, dataset and reuse settings from `run_manifest.json`, and skips questions with both a completed checkpoint and a saved result. Only one process can use a given Run ID at a time.

```bash
python test_pipeline.py --resume-run RUN_ID --base-url https://your-endpoint/v1 --api-key YOUR_API_KEY
```

| Option | Default | Purpose |
| --- | --- | --- |
| `--pipeline` | `finance` | Select `finance` or `power`. |
| `--dataset-dir` / `--dataset-file` | Domain directory / all QA files | Override the input directory or select one file. |
| `--mysql-database` | Domain database | Override the MySQL database name. |
| `--test-mode` | `first` | Process the first question per file or use `all`. |
| `--output-base` | `output` | Set the results directory. |
| `--max-workers-per-dataset` / `--max-dataset-files` | 4 / 1 | Set concurrency within and across files. |
| `--model` / `--api-key` / `--base-url` | Provider-specific | Configure the inference service. |
| `--code-generation-mode` | `batch` | Generate all subtasks together or use `parallel` for per-subtask generation. |
| `--review-each-subtask` | Off | Review each subtask during per-subtask generation. |
| `--enable-function-reuse` | Off | Persist and retrieve validated functions. |
| `--new-registry-top-k` / `--new-registry-min-score` | 5 / 1.0 | Set the number of BM25 candidates and minimum retrieval score. |
| `--resume-run ID` / `--run-id ID` | New run | Continue the specified test. |
| `--no-resume` | Off | Explicitly start fresh. Incompatible with `--resume-run`. |

## QA format

Each benchmark file contains a JSON array. The runner also accepts arrays wrapped under `qa`, `qa_list`, `data`, `questions`, `items`, or `records`. Questions and answers are provided in Chinese. The following excerpt illustrates the annotation fields:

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

`indicator` is always an array of database field names, including for single-indicator questions. `data_ids` identifies reference records. Where applicable, `qa_type` describes the task and `device_names` lists the power equipment. The runner skips `dataset/power/table_device.json`, which maps tables to devices.

## Results

The runner writes per-question shared-state snapshots (`<qa_id>_blackboard.json`), individual test results in first-question mode, per-dataset results in full mode, and an overall `_test_summary.json`. The outputs record answer matches, precision and recall for retrieved fields and record IDs, token usage, elapsed time, and answer source.

## Verify a single financial claim

```python
from pipeline import run_pipeline
from tool.database_manage import DatabaseManager

db = DatabaseManager(host="localhost", port=3306, user="YOUR_USER",
                     password="YOUR_PASSWORD", database="finance")
db.connect()
try:
    result = run_pipeline(
        question="某公司2024年Q1的ROE是否超过15%？",
        db_manager=db,
        model="YOUR_MODEL",
        api_key="YOUR_API_KEY",
        base_url="https://your-endpoint/v1",
        pipeline="finance",
    )
    print(result.get("final_answer"))
finally:
    db.disconnect()
```
