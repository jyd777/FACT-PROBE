"""
Pipeline 测试脚本（并发版）

从 dataset/ 目录中每个 JSON 文件读取 QA，
并发执行 pipeline，并保存：
  1. 完整的黑板（blackboard）     → output_v2/<qa_id>_blackboard.json
  2. 单条测试结果（指标/token/耗时） → output_v2/<qa_id>_test_result.json
  3. 汇总文件                      → output_v2/_test_summary.json
"""

from pathlib import Path
from uuid import uuid4
from tool.atomic_io import atomic_replace
from tool.evaluation_run import SETTINGS, evaluation_run, resume_settings
import argparse
import os
import sys
import json
import time
import traceback
import io
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Set, Union

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT_DIR)

from pipeline import run_pipeline as run_pipeline_full
from tool.database_manage import DatabaseManager


# ======================================================================
# 配置
# ======================================================================
DATASET_FINANCE_DIR = os.path.join(ROOT_DIR, "dataset", "finance")
DATASET_POWER_DIR = os.path.join(ROOT_DIR, "dataset", "power")
DATASET_DIR = DATASET_FINANCE_DIR
OUTPUT_BASE = "output"
OUTPUT_DIR = os.path.join(ROOT_DIR, OUTPUT_BASE)


# 数据库配置
DB_CONFIG = dict(
    host="localhost",
    port=3306,
    user="root",
    password=os.environ.get("FACT_PROBE_MYSQL_PASSWORD", ""),
    database="finance",
)

# 并发数：单个 JSON 文件内部每次并行处理多少个 QA
MAX_WORKERS_PER_DATASET = 4


# ======================================================================
# 辅助函数
# ======================================================================
def extract_stcode_from_qa(
    qa: dict, db_manager: Optional[DatabaseManager] = None
) -> Union[str, List[str], str]:
    """从 QA 数据中提取股票代码（stcode）"""
    stcode = qa.get("stcode")
    if stcode and stcode != "N/A":
        return stcode

    company_group = qa.get("company_group")
    if company_group and isinstance(company_group, list) and len(company_group) > 0:
        codes = [c.get("stock_code", "") for c in company_group if c.get("stock_code")]
        if len(codes) == 1:
            return codes[0]
        elif len(codes) > 1:
            return codes

    data_ids = qa.get("data_ids", [])
    if data_ids and db_manager and db_manager.is_connected:
        try:
            first_id = data_ids[0]
            df = db_manager.execute_sql_query(
                "SELECT stcode FROM stock_jbm_factors WHERE id = %s LIMIT 1",
                [first_id],
            )
            if not df.empty:
                return str(df.iloc[0]["stcode"])
        except Exception as e:
            print(f"  [WARN] 从 data_id={first_id} 反查 stcode 失败: {e}")

    return ""


def get_blackboard_path(qa_id: str, filename: str, output_dir: str, test_mode: str) -> str:
    """获取某 QA 的 blackboard 保存路径"""
    dataset_name = os.path.splitext(filename)[0]
    if test_mode == "all":
        return os.path.join(output_dir, dataset_name, f"{qa_id}_blackboard.json")
    return os.path.join(output_dir, f"{qa_id}_blackboard.json")


def _as_retry_check_text(val: Any) -> str:
    """将 blackboard 中各类 error 字段转为可匹配的字符串（支持 str / dict）。"""
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        parts: List[str] = []
        for k in ("message", "error", "detail", "body", "raw", "错误", "失败原因", "error_message"):
            v = val.get(k)
            if v is not None and str(v).strip():
                parts.append(str(v))
        if not parts:
            try:
                parts.append(json.dumps(val, ensure_ascii=False))
            except Exception:
                parts.append(str(val))
        return "\n".join(parts)
    return str(val)


def _is_connection_error_text(text: Any) -> bool:
    """
    判断是否为“连接/网络类错误”（需要在续跑时重新跑）。
    覆盖 LLM API 连接失败、超时、DNS/SSL、网关 5xx（含 502）等典型信息。
    """
    if not text:
        return False
    s = str(text).lower()
    keywords = [
        "apiconnectionerror",
        "connection error",
        "connecttimeout",
        "readtimeout",
        "timeout",
        "timed out",
        "max retries exceeded",
        "temporary failure",
        "name or service not known",
        "getaddrinfo",
        "ssl",
        "certificate",
        "proxyerror",
        "remote disconnected",
        "connection reset",
        "connection aborted",
        "bad gateway",
        "gateway timeout",
        "service unavailable",
        "internal server error",
        "internalservererror",
        "error code:",
        "error code: 500",
        "error code: 502",
        "error code: 503",
        "error code: 504",
        "status code 500",
        "status code 502",
        "status code 503",
        "status code 504",
        "http 502",
        "http 503",
        "http 504",
        "502",
        "503",
        "504",
    ]
    return any(k in s for k in keywords)


def _load_qa_list_from_dataset(raw: Any, filename: str) -> List[Dict[str, Any]]:
    """
    将 dataset JSON 根解析为 QA 字典列表。
    - 根为 list：保留其中 dict 元素（其它类型打印警告后跳过）
    - 根为 dict：尝试 qa / qa_list / data / questions / items / records 中的 list
    - 例如 table_device.json（设备名映射表）无上述字段，返回 [] 并提示勿与 L*_qa.json 混跑
    """
    if isinstance(raw, list):
        items: List[Any] = list(raw)
    elif isinstance(raw, dict):
        nested: Optional[List[Any]] = None
        for key in ("qa", "qa_list", "data", "questions", "items", "records"):
            v = raw.get(key)
            if isinstance(v, list):
                nested = v
                break
        if nested is None:
            print(
                f"  [{filename}] 跳过：JSON 根为对象，且未找到 qa/qa_list/data/questions 等列表字段；"
                f"若为 table_device 等映射表，请从待处理文件列表中排除。"
            )
            return []
        items = nested
    else:
        print(f"  [{filename}] 跳过：不支持的 JSON 根类型 {type(raw).__name__}")
        return []

    out: List[Dict[str, Any]] = []
    for i, qa in enumerate(items):
        if isinstance(qa, dict):
            out.append(qa)
        else:
            print(
                f"  [{filename}] 警告：第 {i} 条元素类型为 {type(qa).__name__}（期望对象），已跳过"
            )
    return out


def _blackboard_has_transient_api_error(blackboard: Dict[str, Any]) -> bool:
    """pipeline_error / 执行错误 / 兜底错误等任一命中则视为应续跑重试。"""
    chunks: List[str] = []
    chunks.append(_as_retry_check_text(blackboard.get("pipeline_error")))
    chunks.append(_as_retry_check_text(blackboard.get("error")))
    exec_res = blackboard.get("execution_result")
    if isinstance(exec_res, dict):
        chunks.append(_as_retry_check_text(exec_res.get("error")))
    fb = blackboard.get("fallback_result")
    if isinstance(fb, dict):
        for k in ("错误", "error", "error_message", "失败原因", "推理失败"):
            chunks.append(_as_retry_check_text(fb.get(k)))
    return any(_is_connection_error_text(c) for c in chunks if c)


def is_qa_processed(qa_id: str, filename: str, output_dir: str, test_mode: str) -> bool:
    """
    判断某 QA 是否已处理（blackboard 文件存在且完整有效）
    
    检查条件：
    1. blackboard 文件存在
    2. 文件大小 > 0（不是空文件）
    3. JSON 格式有效
    4. 包含关键字段（如 final_answer 或 pipeline_error），表示处理已完成；
       若 pipeline_error / execution_result.error / fallback 等中为 502、超时等可续跑错误，则视为未完成。
    """
    path = get_blackboard_path(qa_id, filename, output_dir, test_mode)
    if not os.path.isfile(path):
        return False
    
    # 检查文件大小（空文件视为未完成）
    try:
        if os.path.getsize(path) == 0:
            return False
    except OSError:
        return False
    
    # 检查 JSON 是否有效，并验证是否包含关键字段
    try:
        with open(path, "r", encoding="utf-8") as f:
            blackboard = json.load(f)
        # 网关 502 / 超时 / 连接错误等：视为“未完成”，续跑时需重试
        if _blackboard_has_transient_api_error(blackboard):
            return False

        # 如果包含 final_answer 或 pipeline_error，说明处理已完成（无论成功还是失败）
        if "final_answer" in blackboard or "pipeline_error" in blackboard:
            return True
        # 如果没有关键字段，可能还在处理中，视为未完成
        return False
    except (json.JSONDecodeError, IOError, OSError):
        # JSON 解析失败或文件读取失败，视为未完成
        return False


def load_existing_results_for_dataset(
    filename: str,
    output_dir: str,
    test_mode: str,
    qa_ids_to_load: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """
    从输出目录加载已存在的结果。
    qa_ids_to_load: 若指定，仅加载这些 qa_id；否则加载该 dataset 下所有已存在结果。
    """
    existing: List[Dict[str, Any]] = []
    dataset_name = os.path.splitext(filename)[0]

    if test_mode == "all":
        result_path = os.path.join(output_dir, dataset_name, "_test_result.json")
        if os.path.isfile(result_path):
            try:
                with open(result_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                results = data.get("results", [])
                if qa_ids_to_load is not None:
                    existing = [r for r in results if r.get("qa_id") in qa_ids_to_load]
                else:
                    existing = results
            except Exception:
                pass
    else:
        # first 模式：每个 QA 有独立的 test_result 文件
        if qa_ids_to_load:
            for qa_id in qa_ids_to_load:
                tr_path = os.path.join(output_dir, f"{qa_id}_test_result.json")
                if os.path.isfile(tr_path):
                    try:
                        with open(tr_path, "r", encoding="utf-8") as f:
                            r = json.load(f)
                        # Older single-question reports store the ID in the filename.
                        if r.get("qa_id", qa_id) != qa_id or "answer_match" not in r:
                            continue
                        r["qa_id"] = qa_id
                        r["dataset"] = filename
                        r.setdefault("status", "success")
                        for key in ("total_tokens", "total_input_tokens", "total_output_tokens", "total_llm_latency_ms"):
                            r[key] = r["token_usage"][key]
                        r.setdefault("elapsed_seconds", round(r.get("timing", {}).get("total", 0), 1))
                        existing.append(r)
                    except Exception:
                        pass

    return existing


def save_json(data: dict, filepath: str):
    """安全保存 JSON"""
    def default_serializer(obj):
        if hasattr(obj, "isoformat"):
            return obj.isoformat()
        if hasattr(obj, "tolist"):
            return obj.tolist()
        if hasattr(obj, "__dict__"):
            return str(obj)
        return str(obj)

    temp = Path(filepath).with_name(Path(filepath).name + "." + uuid4().hex + ".tmp")
    try:
        with temp.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=default_serializer)
        atomic_replace(temp, filepath)
    finally:
        temp.unlink(missing_ok=True)


def normalize_answer(ans) -> str:
    """统一答案格式: True→是, False→否"""
    if isinstance(ans, bool):
        return "是" if ans else "否"
    s = str(ans).strip()
    if s.lower() in ("true",):
        return "是"
    if s.lower() in ("false",):
        return "否"
    return s


def judge_correctness(model_answer: str, ground_truth: str) -> bool:
    return normalize_answer(model_answer) == normalize_answer(ground_truth)


# ======================================================================
# 从 QA 数据中提取 ground-truth 的指标与 data_ids
# ======================================================================
def extract_expected_indicators(qa: dict) -> Set[str]:
    """读取发布版的指标列表，兼容旧题库的字段名与嵌套标注。"""
    canonical = qa.get("indicator")
    if isinstance(canonical, list) and "required_indicators" not in qa:
        return {str(field).strip() for field in canonical if field is not None and str(field).strip()}
    indicators: Set[str] = set()

    req = qa.get("required_indicators")
    if isinstance(req, list):
        indicators.update(str(x).strip() for x in req if str(x).strip())
    elif isinstance(req, str) and req.strip():
        indicators.add(req.strip())

    for cr in qa.get("calculation_results", []):
        du = cr.get("data_used", {})
        if not isinstance(du, dict):
            continue
        du_req = du.get("required_indicators")
        if isinstance(du_req, list):
            indicators.update(str(x).strip() for x in du_req if str(x).strip())
        elif isinstance(du_req, str) and du_req.strip():
            indicators.add(du_req.strip())

    if not indicators:
        if "indicator" in qa and qa["indicator"]:
            indicators.add(str(qa["indicator"]).strip())
        if "indicators" in qa and qa["indicators"]:
            lst = qa["indicators"]
            if isinstance(lst, list):
                indicators.update(str(x).strip() for x in lst if str(x).strip())
            elif isinstance(lst, str):
                s = lst.strip()
                if s:
                    indicators.add(s)
        if "indicators_used" in qa and qa["indicators_used"]:
            lst = qa["indicators_used"]
            if isinstance(lst, list):
                indicators.update(str(x).strip() for x in lst if str(x).strip())
            elif isinstance(lst, str):
                s = lst.strip()
                if s:
                    indicators.add(s)
        for cr in qa.get("calculation_results", []):
            du = cr.get("data_used", {})
            if isinstance(du, dict) and du.get("indicator"):
                s = str(du.get("indicator")).strip()
                if s:
                    indicators.add(s)

    return indicators


def extract_expected_data_ids(qa: dict) -> Set[str]:
    """从 QA 对象中提取期望的 data_ids（金融为数字 id，电力为字符串 id，统一为 str 比对）。"""
    ids = qa.get("data_ids", [])
    out: Set[str] = set()
    for x in ids:
        if x is None:
            continue
        s = str(x).strip()
        if s:
            out.add(s)
    return out


# ======================================================================
# 精确率 / 召回率计算
# ======================================================================
def _precision_recall(predicted: set, expected: set):
    if not predicted and not expected:
        return 1.0, 1.0
    if not predicted or not expected:
        return 0.0, 0.0
    inter = predicted & expected
    precision = len(inter) / len(predicted) if predicted else 0.0
    recall = len(inter) / len(expected) if expected else 0.0
    return precision, recall


# ======================================================================
# 构建单条测试结果（取代旧的 field_time）
# ======================================================================
def build_test_result(
    blackboard: dict,
    qa: dict,
) -> dict:
    """
    从黑板和 QA 数据中构建完整的测试结果，可计算 test_qa_with_llm_official 中全部指标。
    """
    question = qa.get("question", "")
    expected_answer = qa.get("answer", "")

    # ---- 模型最终答案 ----
    final_answer = blackboard.get("final_answer", "")
    final_answer_raw = blackboard.get("final_answer_raw", None)
    answer_source = blackboard.get("answer_source", "")

    normalized_model = normalize_answer(final_answer)
    normalized_gt = normalize_answer(expected_answer)
    answer_match = judge_correctness(final_answer, expected_answer) if expected_answer else None

    # ---- data_ids 比对 ----
    expected_data_ids = extract_expected_data_ids(qa)
    # pipeline 实际查询到的 data_ids（从 raw_query_result 中提取）
    queried_data_ids: Set[str] = set()
    for row in blackboard.get("raw_query_result", []):
        if not isinstance(row, dict):
            continue
        rid = row.get("id")
        if rid is None:
            rid = row.get("data_id")
        if rid is not None:
            s = str(rid).strip()
            if s:
                queried_data_ids.add(s)

    data_ids_match = (queried_data_ids == expected_data_ids) if expected_data_ids else None
    data_ids_precision, data_ids_recall = _precision_recall(queried_data_ids, expected_data_ids)

    # ---- fields / indicators 比对 ----
    expected_indicators = extract_expected_indicators(qa)
    # pipeline 实际规划的指标字段（Agent1 的 field_plan）
    field_plan = blackboard.get("field_plan", {})
    queried_fields: Set[str] = set()
    for req in field_plan.get("字段需求", []):
        needed = req.get("所需字段", [])
        if isinstance(needed, list):
            queried_fields.update(needed)
        elif isinstance(needed, str):
            queried_fields.add(needed)

    fields_match = (queried_fields == expected_indicators) if expected_indicators else None
    fields_precision, fields_recall = _precision_recall(queried_fields, expected_indicators)

    # ---- 时间范围 ----
    time_range = field_plan.get("查询时间", {})

    # ---- token 使用 ----
    token_usage = blackboard.get("token_usage", {})

    # ---- 耗时 ----
    pipeline_timing = blackboard.get("pipeline_timing", {})

    # ---- 查询行数 ----
    num_queried_rows = len(blackboard.get("raw_query_result", []))
    reused_new_function_counts = blackboard.get("reused_new_function_counts", {}) or {}
    reused_new_function_names = blackboard.get("reused_new_function_names", []) or []
    reused_new_function_total_calls = int(blackboard.get("reused_new_function_total_calls", 0) or 0)

    return {
        # 基本信息
        "question": question,
        "expected_answer": expected_answer,
        "llm_answer": final_answer,
        "answer_source": answer_source,

        # 答案比对
        "answer_match": answer_match,
        "llm_answer_normalized": normalized_model,
        "expected_answer_normalized": normalized_gt,
        "final_answer_raw": final_answer_raw,

        # data_ids 比对
        "expected_data_ids": sorted(list(expected_data_ids)),
        "queried_data_ids": sorted(list(queried_data_ids)),
        "data_ids_match": data_ids_match,
        "data_ids_precision": round(data_ids_precision, 4),
        "data_ids_recall": round(data_ids_recall, 4),

        # fields / indicators 比对
        "expected_fields": sorted(list(expected_indicators)),
        "queried_fields": sorted(list(queried_fields)),
        "fields_match": fields_match,
        "fields_precision": round(fields_precision, 4),
        "fields_recall": round(fields_recall, 4),

        # 时间范围
        "time_range": time_range,
        "field_plan_raw": field_plan,

        # 查询信息
        "num_queried_rows": num_queried_rows,
        "reused_new_function_names": reused_new_function_names,
        "reused_new_function_counts": reused_new_function_counts,
        "reused_new_function_total_calls": reused_new_function_total_calls,

        # Token 消耗
        "token_usage": {
            "total_input_tokens": token_usage.get("total_input_tokens", 0),
            "total_output_tokens": token_usage.get("total_output_tokens", 0),
            "total_tokens": token_usage.get("total_tokens", 0),
            "total_llm_latency_ms": token_usage.get("total_llm_latency_ms", 0),
            "per_agent": token_usage.get("per_agent", []),
        },

        # 耗时（秒）
        "timing": pipeline_timing,
    }


# ======================================================================
# 单个任务
# ======================================================================
def process_one_qa(
    task_idx: int,
    total: int,
    filename: str,
    qa: dict,
    agent2b2_mode: str = "batch",
    test_mode: str = "first",
    output_base_dir: str = None,
    model: str = "deepseek-v3-huawei-910b",
    api_key: str = None,
    base_url: str = None,
    check_each_sp_with_agent3: bool = False,
    enable_function_reuse: bool = False,
    new_registry_top_k: int = 5,
    new_registry_min_score: float = 1.0,
    pipeline: str = "finance",
) -> Dict[str, Any]:
    """
    在独立线程中处理单个 QA

    Args:
    """
    if output_base_dir is None:
        output_base_dir = OUTPUT_DIR

    tag = f"[{task_idx}/{total} {filename}]"
    qa_id = qa.get("qa_id", f"unknown_{task_idx}")
    question = qa.get("question", "")
    answer = qa.get("answer", "")

    print(f"\n{'#' * 70}")
    print(f"# {tag} qa_id={qa_id}")
    print(f"#   Q: {question[:80]}")
    print(f"{'#' * 70}")

    db = DatabaseManager(**DB_CONFIG)
    if not db.connect():
        return {
            "qa_id": qa_id,
            "dataset": filename,
            "question": question,
            "status": "error",
            "error": "数据库连接失败",
        }

    try:
        # 提取 fallback 的 stcode（从 qa 中，用于在 Agent1 确认完字段后作为兜底）
        # 注意：这里只是提取，不会查询 stock_data 表，直接使用 qa 中的代码信息
        fallback_stcode = ""
        if pipeline == "finance":
            fallback_stcode = extract_stcode_from_qa(qa, db)
        if fallback_stcode:
            print(f"  {tag} fallback stcode (从 qa 提取): {fallback_stcode}")
        else:
            print(f"  {tag} fallback stcode: (not found)")

        t0 = time.time()

        blackboard = run_pipeline_full(
            question=question,
            db_manager=db,
            model=model,
            api_key=api_key,
            base_url=base_url,
            stcode_override=fallback_stcode if fallback_stcode else None,
            agent2b2_mode=agent2b2_mode,
            check_each_sp_with_agent3=check_each_sp_with_agent3,
            enable_function_reuse=enable_function_reuse,
            new_registry_top_k=new_registry_top_k,
            new_registry_min_score=new_registry_min_score,
            pipeline=pipeline,
            qa_context=qa,
        )

        elapsed = time.time() - t0

        # ---------- 确定保存路径 ----------
        if test_mode == "all":
            # 为每个 dataset 创建子文件夹
            dataset_name = os.path.splitext(filename)[0]  # 去掉 .json 扩展名
            dataset_output_dir = os.path.join(output_base_dir, dataset_name)
            os.makedirs(dataset_output_dir, exist_ok=True)
            blackboard_path = os.path.join(dataset_output_dir, f"{qa_id}_blackboard.json")
        else:
            # "first" 模式：直接在 OUTPUT_DIR 保存
            blackboard_path = os.path.join(output_base_dir, f"{qa_id}_blackboard.json")

        # ---------- 保存完整黑板 ----------
        save_json(blackboard, blackboard_path)
        print(f"  {tag} [SAVE] blackboard -> {blackboard_path}")

        # ---------- 构建测试结果 ----------
        test_result = build_test_result(blackboard, qa)
        
        # 在 "first" 模式下，保存单个 QA 的 test_result
        if test_mode == "first":
            test_result_path = os.path.join(output_base_dir, f"{qa_id}_test_result.json")
            test_result.update(qa_id=qa_id, dataset=filename, status="success",
                               elapsed_seconds=round(elapsed, 1),
                               pipeline_error=blackboard.get("pipeline_error"),
                               pipeline_error_stage=blackboard.get("pipeline_error_stage"))
            save_json(test_result, test_result_path)
            print(f"  {tag} [SAVE] test_result -> {test_result_path}")

        # 汇总
        final_answer = blackboard.get("final_answer", "(未生成)")
        is_correct = test_result.get("answer_match")
        correctness_str = "CORRECT" if is_correct else ("WRONG" if is_correct is False else "N/A")
        answer_source = test_result.get("answer_source", "")
        pipeline_error = blackboard.get("pipeline_error", "")

        token_info = test_result.get("token_usage", {})
        total_tokens = token_info.get("total_tokens", 0)

        print(f"  {tag} 完成! 耗时 {elapsed:.1f}s | tokens={total_tokens}")
        print(f"  {tag}   模型答案: {final_answer} | GT: {answer} | {correctness_str}")
        if pipeline_error:
            print(f"  {tag}   [兜底] 原始错误: {pipeline_error[:120]}")

        return {
            "qa_id": qa_id,
            "dataset": filename,
            "question": question,
            "status": "success",
            # 答案
            "expected_answer": answer,
            "llm_answer": final_answer,
            "answer_source": answer_source,
            "answer_match": is_correct,
            # 兜底信息
            "pipeline_error": pipeline_error if pipeline_error else None,
            "pipeline_error_stage": blackboard.get("pipeline_error_stage"),
            # data_ids
            "data_ids_match": test_result["data_ids_match"],
            "data_ids_precision": test_result["data_ids_precision"],
            "data_ids_recall": test_result["data_ids_recall"],
            # fields
            "fields_match": test_result["fields_match"],
            "fields_precision": test_result["fields_precision"],
            "fields_recall": test_result["fields_recall"],
            "queried_fields": test_result["queried_fields"],
            # 查询
            "num_queried_rows": test_result["num_queried_rows"],
            "reused_new_function_names": test_result.get("reused_new_function_names", []),
            "reused_new_function_counts": test_result.get("reused_new_function_counts", {}),
            "reused_new_function_total_calls": test_result.get("reused_new_function_total_calls", 0),
            "time_range": test_result["time_range"],
            # token
            "total_input_tokens": token_info.get("total_input_tokens", 0),
            "total_output_tokens": token_info.get("total_output_tokens", 0),
            "total_tokens": total_tokens,
            "total_llm_latency_ms": token_info.get("total_llm_latency_ms", 0),
            # 耗时
            "elapsed_seconds": round(elapsed, 1),
            "timing": test_result.get("timing", {}),
        }

    except Exception as e:
        # 理论上不应该到这里（pipeline 已有全局兜底），
        # 但作为最后防线仍然保留
        print(f"\n  {tag} [ERROR] Pipeline 执行失败: {e}")
        traceback.print_exc()
        return {
            "qa_id": qa_id,
            "dataset": filename,
            "question": question,
            "status": "error",
            "error": str(e),
        }

    finally:
        db.disconnect()


# ======================================================================
# 处理单个数据集文件
# ======================================================================
def process_dataset_file(
    filename: str,
    agent2b2_mode: str,
    test_mode: str,
    max_workers: int,
    model: str,
    api_key: str,
    base_url: str,
    check_each_sp_with_agent3: bool = False,
    enable_function_reuse: bool = False,
    output_base_dir: str = None,
    no_resume: bool = False,
    new_registry_top_k: int = 5,
    new_registry_min_score: float = 1.0,
    pipeline: str = "finance",
) -> List[Dict[str, Any]]:
    """
    处理单个数据集文件的所有 QA（内部并行）
    
    Args:
        filename: 数据集文件名
        agent2b2_mode: 代码生成模式
        test_mode: 测试模式
        max_workers: 该文件内部并行处理的 QA 数量
    
    Returns:
        List[Dict]: 该文件所有 QA 的处理结果列表
    """
    filepath = os.path.join(DATASET_DIR, filename)

    with open(filepath, "r", encoding="utf-8") as fp:
        raw = json.load(fp)
    all_qa = _load_qa_list_from_dataset(raw, filename)

    if test_mode == "first":
        qa_list = [all_qa[0]] if all_qa else []
    else:
        qa_list = all_qa

    if not qa_list:
        print(f"  [{filename}] 无 QA 需要处理")
        return []

    out_dir = output_base_dir or OUTPUT_DIR

    # 增量模式：过滤已处理的 QA，仅处理未完成的（--no-resume 时禁用）
    pending_qa: List[Dict] = []
    existing_results: List[Dict[str, Any]] = []
    if no_resume:
        pending_qa = qa_list
    else:
        skipped_ids: Set[str] = set()
        for qa in qa_list:
            qa_id = qa.get("qa_id", "")
            if is_qa_processed(qa_id, filename, out_dir, test_mode):
                skipped_ids.add(qa_id)
            else:
                pending_qa.append(qa)
        if skipped_ids:
            existing_results = load_existing_results_for_dataset(
                filename, out_dir, test_mode, qa_ids_to_load=skipped_ids
            )
            saved = {r.get("qa_id") for r in existing_results}
            missing_results = skipped_ids - saved
            pending_qa.extend(q for q in qa_list if q.get("qa_id") in missing_results)
            print(f"  [{filename}] 已恢复 {len(saved)} 个结果；待处理 {len(pending_qa)} 个")
        if not pending_qa:
            print(f"  [{filename}] 全部已处理，共 {len(existing_results)} 个结果")
            return existing_results

    print(f"\n[{filename}] 开始处理 {len(pending_qa)} 个 QA (内部并发数={max_workers})...")

    file_results: List[Dict[str, Any]] = list(existing_results)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_qa = {
            executor.submit(
                process_one_qa,
                idx + 1,
                len(pending_qa),
                filename,
                qa,
                agent2b2_mode,
                test_mode,
                out_dir,
                model,
                api_key,
                base_url,
                check_each_sp_with_agent3,
                enable_function_reuse,
                new_registry_top_k,
                new_registry_min_score,
                pipeline,
            ): qa
            for idx, qa in enumerate(pending_qa)
        }

        for future in as_completed(future_to_qa):
            qa_info = future_to_qa[future]
            try:
                result = future.result()
                file_results.append(result)

                if test_mode == "all":
                    dataset_name = os.path.splitext(filename)[0]
                    dataset_output_dir = os.path.join(out_dir, dataset_name)
                    os.makedirs(dataset_output_dir, exist_ok=True)

                    # 针对当前已完成的 QA 计算该数据集的汇总信息
                    dataset_summary = build_dataset_summary(filename, file_results)
                    dataset_test_result_path = os.path.join(dataset_output_dir, "_test_result.json")
                    dataset_output_data = {
                        "summary": dataset_summary,
                        "results": file_results,
                    }
                    save_json(dataset_output_data, dataset_test_result_path)
                    print(f"  [{filename}] 增量保存 test_result -> {dataset_test_result_path}")
            except Exception as e:
                print(f"  [{filename}] QA 异常: {qa_info.get('qa_id', '?')} - {e}")
                file_results.append({
                    "qa_id": qa_info.get("qa_id", "?"),
                    "dataset": filename,
                    "question": qa_info.get("question", ""),
                    "status": "error",
                    "error": f"线程异常: {e}",
                })
    
    print(f"[{filename}] 完成处理，共 {len(file_results)} 个结果")
    return file_results


# ======================================================================
# 数据集级别汇总
# ======================================================================
def build_dataset_summary(dataset_filename: str, dataset_qa_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    计算单个数据集文件的汇总统计信息。
    """
    dataset_success = [r for r in dataset_qa_results if r["status"] == "success"]
    dataset_success_count = len(dataset_success)
    dataset_error_count = len(dataset_qa_results) - dataset_success_count

    dataset_answer_match_count = sum(1 for r in dataset_success if r.get("answer_match") is True)
    dataset_answer_match_rate = dataset_answer_match_count / dataset_success_count if dataset_success_count > 0 else 0.0

    dataset_data_ids_match_count = sum(1 for r in dataset_success if r.get("data_ids_match") is True)
    dataset_data_ids_match_rate = dataset_data_ids_match_count / dataset_success_count if dataset_success_count > 0 else 0.0
    dataset_avg_data_ids_precision = (
        sum(r.get("data_ids_precision", 0) for r in dataset_success) / dataset_success_count
        if dataset_success_count > 0 else 0.0
    )
    dataset_avg_data_ids_recall = (
        sum(r.get("data_ids_recall", 0) for r in dataset_success) / dataset_success_count
        if dataset_success_count > 0 else 0.0
    )

    dataset_fields_match_count = sum(1 for r in dataset_success if r.get("fields_match") is True)
    dataset_fields_match_rate = dataset_fields_match_count / dataset_success_count if dataset_success_count > 0 else 0.0
    dataset_avg_fields_precision = (
        sum(r.get("fields_precision", 0) for r in dataset_success) / dataset_success_count
        if dataset_success_count > 0 else 0.0
    )
    dataset_avg_fields_recall = (
        sum(r.get("fields_recall", 0) for r in dataset_success) / dataset_success_count
        if dataset_success_count > 0 else 0.0
    )

    dataset_total_tokens = sum(r.get("total_tokens", 0) for r in dataset_success)
    dataset_avg_tokens = dataset_total_tokens / dataset_success_count if dataset_success_count > 0 else 0
    dataset_avg_elapsed = (
        sum(r.get("elapsed_seconds", 0) for r in dataset_success) / dataset_success_count
        if dataset_success_count > 0 else 0.0
    )

    # answer_source 统计
    dataset_source_counts: Dict[str, int] = {}
    for r in dataset_success:
        src = r.get("answer_source", "unknown")
        dataset_source_counts[src] = dataset_source_counts.get(src, 0) + 1

    return {
        "dataset": dataset_filename,
        "total": len(dataset_qa_results),
        "success": dataset_success_count,
        "failed": dataset_error_count,
        # 答案匹配
        "answer_match": dataset_answer_match_count,
        "answer_match_rate": round(dataset_answer_match_rate, 4),
        # data_ids
        "data_ids_match": dataset_data_ids_match_count,
        "data_ids_match_rate": round(dataset_data_ids_match_rate, 4),
        "avg_data_ids_precision": round(dataset_avg_data_ids_precision, 4),
        "avg_data_ids_recall": round(dataset_avg_data_ids_recall, 4),
        # fields
        "fields_match": dataset_fields_match_count,
        "fields_match_rate": round(dataset_fields_match_rate, 4),
        "avg_fields_precision": round(dataset_avg_fields_precision, 4),
        "avg_fields_recall": round(dataset_avg_fields_recall, 4),
        # token
        "total_tokens": dataset_total_tokens,
        "avg_tokens_per_qa": round(dataset_avg_tokens, 0),
        "avg_elapsed_seconds_per_qa": round(dataset_avg_elapsed, 1),
        # 答案来源
        "answer_source_distribution": dataset_source_counts,
    }


# ======================================================================
# 主流程
# ======================================================================
def main():
    parser = argparse.ArgumentParser(description="Pipeline 并发测试脚本")
    parser.add_argument(
        "--pipeline",
        choices=["finance", "power"],
        default="finance",
        help="处理分支: finance(默认) / power",
    )
    parser.add_argument(
        "--dataset-dir",
        type=str,
        default=None,
        help="数据集目录；默认 finance=dataset/reuse_test, power=dataset/power",
    )
    parser.add_argument(
        "--mysql-database",
        type=str,
        default=None,
        help="覆盖数据库名；默认 finance 或 power_models",
    )
    parser.add_argument(
        "--code-generation-mode", "--agent2b2-mode", dest="agent2b2_mode",
        choices=["batch", "parallel"],
        default="batch",
        help="代码生成模式: batch(默认,一次处理所有子命题) / parallel(顺序逐子命题处理,每次传入已生成的代码)",
    )
    parser.add_argument(
        "--test-mode",
        choices=["first", "all"],
        default="first",
        help="测试模式: first(默认,每个JSON文件只测试第一个QA) / all(测试所有QA)",
    )
    parser.add_argument(
        "--output-base",
        type=str,
        default=OUTPUT_BASE,
        help=f"输出目录基础名，实际目录为 output_base (默认: {OUTPUT_BASE})",
    )
    parser.add_argument(
        "--max-workers-per-dataset",
        type=int,
        default=MAX_WORKERS_PER_DATASET,
        help=f"单个JSON文件内部并行处理的QA数量 (默认: {MAX_WORKERS_PER_DATASET})",
    )
    parser.add_argument(
        "--max-dataset-files",
        type=int,
        default=1,
        help="外层并发数：同时处理多少个JSON文件 (默认: min(文件数, 6))",
    )
    parser.add_argument(
        "--dataset-file",
        type=str,
        default=None,
        help="只处理指定的单个JSON文件（位于 dataset 目录下，例如 L1_简单对⻬与事实核查_600.json）; 默认处理所有JSON文件",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="model",
        help="用于测试的 LLM 模型名称（传给 run_pipeline 的 model 参数）",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="LLM 的 API Key（传给 run_pipeline 的 api_key 参数）",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="LLM 的 Base URL（传给 run_pipeline 的 base_url 参数）",
    )
    parser.add_argument(
        "--review-each-subtask", "--check-each-sp-with-agent3", dest="check_each_sp_with_agent3",
        action="store_true",
        default=False,
        help="代码生成器每生成一条子任务代码后由验证器审查（仅逐项生成模式生效）",
    )
    parser.add_argument(
        "--enable-function-reuse",
        action="store_true",
        default=False,
        help="启用保存通过验证的 py 文件 + 后续 QA 复用（沙盒验证通过的新增函数会持久化到 new/ 目录）",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        default=False,
        help="禁用增量续跑：即使输出目录已有 blackboard，也重新处理所有 QA",
    )
    parser.add_argument(
        "--new-registry-top-k",
        type=int,
        default=5,
        metavar="K",
        help="enable_function_reuse 时，BM25 从 new_registry 注入 Agent2A 的公式条数上限（默认 5）",
    )
    parser.add_argument(
        "--new-registry-min-score",
        type=float,
        default=1.0,
        help="同上 BM25 最低分阈值（默认 1.0）",
    )
    parser.add_argument("--resume-run", "--run-id", metavar="ID", help="Resume the run with this exact ID")
    args = parser.parse_args()
    base = (Path(ROOT_DIR) / args.output_base).resolve()
    try:
        if args.resume_run:
            if args.no_resume:
                parser.error("--no-resume cannot be combined with --resume-run")
            saved = resume_settings(base, args.resume_run)
            parser.set_defaults(**saved)
            args = parser.parse_args()
            if args.dataset_dir:
                args.dataset_dir = str(Path(args.dataset_dir).resolve())
            for key in SETTINGS:
                if getattr(args, key) != saved[key]:
                    parser.error(f"Resume settings differ for {key}")
        elif args.dataset_dir:
            args.dataset_dir = str(Path(args.dataset_dir).resolve())
        with evaluation_run(base, args) as folder:
            run_evaluation(args, str(folder))
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")


def run_evaluation(args, output_dir):
    agent2b2_mode = args.agent2b2_mode
    test_mode = args.test_mode
    output_base = args.output_base
    max_workers_per_dataset = args.max_workers_per_dataset
    max_dataset_files = args.max_dataset_files
    target_dataset_file = args.dataset_file
    model = args.model
    api_key = args.api_key
    base_url = args.base_url
    check_each_sp_with_agent3 = getattr(args, "check_each_sp_with_agent3", False)
    enable_function_reuse = getattr(args, "enable_function_reuse", False)
    no_resume = getattr(args, "no_resume", False)
    new_registry_top_k = max(0, int(getattr(args, "new_registry_top_k", 5)))
    new_registry_min_score = float(getattr(args, "new_registry_min_score", 1.0))
    pipeline = getattr(args, "pipeline", "finance")

    global DATASET_DIR
    if args.dataset_dir:
        DATASET_DIR = args.dataset_dir
    else:
        DATASET_DIR = DATASET_POWER_DIR if pipeline == "power" else DATASET_FINANCE_DIR

    DB_CONFIG["database"] = args.mysql_database or ("power_models" if pipeline == "power" else "finance")



    resume_note = "（按运行 ID 续跑）" if args.resume_run else ""
    print("=" * 70)
    print(f"Pipeline Test (两层并发) {resume_note}")
    print(f"  - 输出目录: {output_dir} (output_base={output_base})")
    print(f"  - pipeline={pipeline}, dataset_dir={DATASET_DIR}, mysql_db={DB_CONFIG['database']}")
    print(f"  - 外层: 多个JSON文件并行处理")
    print(f"  - 内层: 每个JSON文件内部并行处理 (max_workers_per_dataset={max_workers_per_dataset})")
    print(f"  - agent2b2_mode={agent2b2_mode}, test_mode={test_mode}")
    print(f"  - check_each_sp_with_agent3={check_each_sp_with_agent3}, enable_function_reuse={enable_function_reuse}")
    print(
        f"  - new_registry_top_k={new_registry_top_k}, new_registry_min_score={new_registry_min_score} "
        f"(仅在 enable_function_reuse 时生效)"
    )
    print("=" * 70)

    dataset_files = sorted([
        f for f in os.listdir(DATASET_DIR) if f.endswith(".json") and f != "table_device.json"
    ])

    # 如果指定了单个数据集文件，则只处理该文件
    if target_dataset_file:
        # 允许传入完整路径或仅文件名，统一取 basename
        target_name = os.path.basename(target_dataset_file)
        if target_name not in dataset_files:
            print(f"[FATAL] 未在 dataset 目录中找到指定文件: {target_name}")
            print(f"可用文件有:")
            for f in dataset_files:
                print(f"  - {f}")
            return
        dataset_files = [target_name]

    print(f"\n找到 {len(dataset_files)} 个数据集文件:")
    for f in dataset_files:
        print(f"  - {f}")

    # 计算总 QA 数量（用于显示进度）
    total_qa_count = 0
    if test_mode == "all":
        for filename in dataset_files:
            filepath = os.path.join(DATASET_DIR, filename)
            with open(filepath, "r", encoding="utf-8") as fp:
                all_qa = json.load(fp)
                total_qa_count += len(all_qa)
    else:
        total_qa_count = len(dataset_files)

    print(f"\n准备处理，总 QA 数: {total_qa_count}")
    
    if max_dataset_files is None:
        outer_max_workers = min(len(dataset_files), 6) 
    else:
        outer_max_workers = min(len(dataset_files), max_dataset_files)
    
    print(f"外层并发: 同时处理 {outer_max_workers} 个 JSON 文件 (共 {len(dataset_files)} 个文件)")
    print(f"内层并发: 每个文件最多 {max_workers_per_dataset} 个 QA 并行")
    t_start = time.time()

    results_summary: List[Dict[str, Any]] = []
    
    with ThreadPoolExecutor(max_workers=outer_max_workers) as outer_executor:
        future_to_file = {
            outer_executor.submit(
                process_dataset_file,
                filename,
                agent2b2_mode,
                test_mode,
                max_workers_per_dataset,
                model,
                api_key,
                base_url,
                check_each_sp_with_agent3,
                enable_function_reuse,
                output_dir,
                no_resume,
                new_registry_top_k,
                new_registry_min_score,
                pipeline,
            ): filename
            for filename in dataset_files
        }
        
        for future in as_completed(future_to_file):
            filename = future_to_file[future]
            try:
                file_results = future.result()
                results_summary.extend(file_results)
            except Exception as e:
                print(f"[FATAL] 文件处理异常: {filename} - {e}")
                traceback.print_exc()

    total_elapsed = time.time() - t_start

    # ==================== 汇总 ====================
    results_summary.sort(key=lambda r: r.get("dataset", ""))

    success_results = [r for r in results_summary if r["status"] == "success"]
    error_results = [r for r in results_summary if r["status"] == "error"]
    success_count = len(success_results)
    error_count = len(error_results)

    answer_match_count = sum(1 for r in success_results if r.get("answer_match") is True)
    answer_match_rate = answer_match_count / success_count if success_count > 0 else 0.0
    answer_wrong_count = sum(1 for r in success_results if r.get("answer_match") is False)

    data_ids_match_count = sum(1 for r in success_results if r.get("data_ids_match") is True)
    data_ids_match_rate = data_ids_match_count / success_count if success_count > 0 else 0.0
    avg_data_ids_precision = (
        sum(r.get("data_ids_precision", 0) for r in success_results) / success_count
        if success_count > 0 else 0.0
    )
    avg_data_ids_recall = (
        sum(r.get("data_ids_recall", 0) for r in success_results) / success_count
        if success_count > 0 else 0.0
    )

    fields_match_count = sum(1 for r in success_results if r.get("fields_match") is True)
    fields_match_rate = fields_match_count / success_count if success_count > 0 else 0.0
    avg_fields_precision = (
        sum(r.get("fields_precision", 0) for r in success_results) / success_count
        if success_count > 0 else 0.0
    )
    avg_fields_recall = (
        sum(r.get("fields_recall", 0) for r in success_results) / success_count
        if success_count > 0 else 0.0
    )

    total_input_tokens_all = sum(r.get("total_input_tokens", 0) for r in success_results)
    total_output_tokens_all = sum(r.get("total_output_tokens", 0) for r in success_results)
    total_tokens_all = sum(r.get("total_tokens", 0) for r in success_results)
    total_llm_latency_all = sum(r.get("total_llm_latency_ms", 0) for r in success_results)
    total_reused_new_function_calls = sum(
        int(r.get("reused_new_function_total_calls", 0) or 0) for r in success_results
    )
    reused_new_function_breakdown: Dict[str, int] = {}
    for r in success_results:
        cnts = r.get("reused_new_function_counts", {}) or {}
        if isinstance(cnts, dict):
            for fn, c in cnts.items():
                try:
                    reused_new_function_breakdown[fn] = reused_new_function_breakdown.get(fn, 0) + int(c)
                except Exception:
                    continue
    avg_tokens_per_qa = total_tokens_all / success_count if success_count > 0 else 0
    avg_elapsed_per_qa = (
        sum(r.get("elapsed_seconds", 0) for r in success_results) / success_count
        if success_count > 0 else 0.0
    )

    source_counts = {}
    for r in success_results:
        src = r.get("answer_source", "unknown")
        source_counts[src] = source_counts.get(src, 0) + 1

    summary = {
        "new_registry_top_k": new_registry_top_k,
        "new_registry_min_score": new_registry_min_score,
        "output_dir": output_dir,
        "run_id": Path(output_dir).name,
        "total": len(results_summary),
        "success": success_count,
        "failed": error_count,
        "answer_match": answer_match_count,
        "answer_wrong": answer_wrong_count,
        "answer_match_rate": round(answer_match_rate, 4),
        "data_ids_match": data_ids_match_count,
        "data_ids_match_rate": round(data_ids_match_rate, 4),
        "avg_data_ids_precision": round(avg_data_ids_precision, 4),
        "avg_data_ids_recall": round(avg_data_ids_recall, 4),
        "fields_match": fields_match_count,
        "fields_match_rate": round(fields_match_rate, 4),
        "avg_fields_precision": round(avg_fields_precision, 4),
        "avg_fields_recall": round(avg_fields_recall, 4),
        "total_input_tokens": total_input_tokens_all,
        "total_output_tokens": total_output_tokens_all,
        "total_tokens": total_tokens_all,
        "total_llm_latency_ms": round(total_llm_latency_all, 1),
        "avg_tokens_per_qa": round(avg_tokens_per_qa, 0),
        "avg_elapsed_seconds_per_qa": round(avg_elapsed_per_qa, 1),
        "total_reused_new_function_calls": total_reused_new_function_calls,
        "reused_new_function_breakdown": reused_new_function_breakdown,
        "answer_source_distribution": source_counts,
        "total_elapsed_seconds": round(total_elapsed, 1),
    }

    print(f"\n\n{'=' * 70}")
    print("Pipeline Test Summary")
    print(f"{'=' * 70}")

    print(f"\n  总计:        {summary['total']}")
    print(f"  成功:        {summary['success']}")
    print(f"  失败:        {summary['failed']}")
    print(f"  总耗时:      {summary['total_elapsed_seconds']}s")

    print(f"\n  答案比对:")
    print(f"    匹配:      {summary['answer_match']}/{success_count} "
          f"({summary['answer_match_rate']*100:.1f}%)")
    print(f"    不匹配:    {summary['answer_wrong']}")
    if source_counts:
        print(f"    来源分布:  {source_counts}")

    print(f"\n  数据ID比对:")
    print(f"    完全匹配:  {summary['data_ids_match']}/{success_count} "
          f"({summary['data_ids_match_rate']*100:.1f}%)")
    print(f"    平均精确率: {summary['avg_data_ids_precision']*100:.1f}%")
    print(f"    平均召回率: {summary['avg_data_ids_recall']*100:.1f}%")

    print(f"\n  字段比对:")
    print(f"    完全匹配:  {summary['fields_match']}/{success_count} "
          f"({summary['fields_match_rate']*100:.1f}%)")
    print(f"    平均精确率: {summary['avg_fields_precision']*100:.1f}%")
    print(f"    平均召回率: {summary['avg_fields_recall']*100:.1f}%")

    print(f"\n  Token 消耗:")
    print(f"    输入:      {summary['total_input_tokens']:,}")
    print(f"    输出:      {summary['total_output_tokens']:,}")
    print(f"    合计:      {summary['total_tokens']:,}")
    print(f"    LLM延迟:   {summary['total_llm_latency_ms']/1000:.1f}s")
    print(f"    平均/题:   {summary['avg_tokens_per_qa']:,.0f} tokens, "
          f"{summary['avg_elapsed_seconds_per_qa']:.1f}s")
    print(f"\n  新增原子函数复用:")
    print(f"    总调用次数: {summary['total_reused_new_function_calls']}")
    if summary["reused_new_function_breakdown"]:
        print(f"    按函数统计: {summary['reused_new_function_breakdown']}")

    # 逐条结果
    for r in results_summary:
        if r["status"] == "success":
            is_correct = r.get("answer_match")
            if is_correct is True:
                icon = "[CORRECT]"
            elif is_correct is False:
                icon = "[WRONG]"
            else:
                icon = "[OK]"
        else:
            icon = "[FAIL]"
        print(f"\n  {icon} {r['qa_id']} ({r['dataset']})")
        print(f"       Q: {r['question'][:80]}...")
        if r["status"] == "success":
            print(f"       模型: {r.get('llm_answer', '?')}  |  GT: {r.get('expected_answer', '?')}"
                  f"  |  来源: {r.get('answer_source', '?')}")
            print(f"       Fields: {r.get('queried_fields', [])}")
            print(f"       Data:   {r.get('num_queried_rows', '?')} rows")
            print(f"       data_ids P={r.get('data_ids_precision',0):.2f} "
                  f"R={r.get('data_ids_recall',0):.2f} | "
                  f"fields P={r.get('fields_precision',0):.2f} "
                  f"R={r.get('fields_recall',0):.2f}")
            print(f"       Tokens: {r.get('total_tokens',0):,} "
                  f"(in={r.get('total_input_tokens',0):,} "
                  f"out={r.get('total_output_tokens',0):,}) | "
                  f"耗时: {r.get('elapsed_seconds', '?')}s")
        else:
            print(f"       Error:  {r.get('error', '')[:100]}")

    # 按 dataset 分组计算每类 QA 的指标汇总
    from collections import defaultdict
    dataset_results = defaultdict(list)
    for r in results_summary:
        dataset_results[r["dataset"]].append(r)

    # 计算每类 QA 的汇总统计
    dataset_summaries = []
    for dataset_filename, dataset_qa_results in dataset_results.items():
        dataset_summary = build_dataset_summary(dataset_filename, dataset_qa_results)
        dataset_summaries.append(dataset_summary)
    
    if test_mode == "all":
        for dataset_filename, dataset_qa_results in dataset_results.items():
            dataset_name = os.path.splitext(dataset_filename)[0]
            dataset_output_dir = os.path.join(output_dir, dataset_name)
            os.makedirs(dataset_output_dir, exist_ok=True)
            
            dataset_summary = next((ds for ds in dataset_summaries if ds["dataset"] == dataset_filename), None)
            
            dataset_test_result_path = os.path.join(dataset_output_dir, "_test_result.json")
            dataset_output_data = {
                "summary": dataset_summary,
                "results": dataset_qa_results,
            }
            save_json(dataset_output_data, dataset_test_result_path)
            print(f"\n  Dataset {dataset_name} test_result saved to: {dataset_test_result_path}")
    
    output_data = {
        "summary": summary,
        "datasets": dataset_summaries,
    }
    summary_path = os.path.join(output_dir, "_test_summary.json")
    save_json(output_data, summary_path)
    print(f"\n  Global summary saved to: {summary_path}")
    print("\n[Done]")


if __name__ == "__main__":
    main()
