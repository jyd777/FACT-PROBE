"""
数据查询模块（Data Query Module）

本模块是多智能体系统中的"系统组件"，不属于任何Agent，负责：
  1. 数据库连接管理
  2. 根据 Agent1 的 field_plan 构建 SQL 并执行查询

"""

import importlib
import json
import os
import re
import traceback
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd

try:
    import pymysql
    MYSQL_DRIVER = "pymysql"
except ImportError:
    try:
        import mysql.connector
        MYSQL_DRIVER = "mysql-connector"
    except ImportError:
        MYSQL_DRIVER = None


# ======================================================================
# 电力物理表：metric_label_maps 字段说明（供 Agent1 / SQL 使用）
# ======================================================================
# 连接默认库多为 finance；电力表在独立 schema，SQL 必须带库前缀，否则会变成 finance.<表名> 报错 1146
POWER_MYSQL_SCHEMA = (os.environ.get("POWER_MYSQL_SCHEMA") or "power_models").strip() or "power_models"

_POWER_METRIC_SPEC_CACHE: Dict[str, Dict[str, str]] = {}

COMMON_POWER_COLUMN_LABELS: Dict[str, str] = {
    "data_id": "数据行唯一标识",
    "timestamp": "采样时间",
    "device_name": "设备/站点资产名称"
}


def _load_power_metric_spec_table(table: str) -> Dict[str, str]:
    t = (table or "").strip().lower()
    if not t or not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", t):
        return {}
    if t in _POWER_METRIC_SPEC_CACHE:
        return _POWER_METRIC_SPEC_CACHE[t]
    spec: Dict[str, str] = {}
    try:
        mod = importlib.import_module(f"metric_label_maps.{t}")
        raw = getattr(mod, "METRIC_LABEL_BY_FIELD", None)
        if isinstance(raw, dict):
            spec = {str(k): str(v) for k, v in raw.items()}
    except Exception:
        spec = {}
    _POWER_METRIC_SPEC_CACHE[t] = spec
    return spec


def load_power_table_metric_meanings(table: str) -> Dict[str, str]:
    spec = _load_power_metric_spec_table(table)
    return {**COMMON_POWER_COLUMN_LABELS, **spec}


def build_power_schema_text_for_agent(table: str) -> str:
    meanings = load_power_table_metric_meanings(table)
    # 延迟导入，避免循环依赖
    try:
        from tool.power_pipeline_context import device_names_for_table
        devices = device_names_for_table(table)
    except Exception:
        devices = []
    lines = [
        "（MySQL 库 power_models）下列为当前物理表可用信息。",
        "规划字段时只能从列名清单中选择；规划设备时需优先沿用 Agent0，若 Agent0 设备不在本表装置清单中则改为清单中的对应全称。",
        "",
        f"### 物理表 `{table or '(未知)'}`",
        "",
        "### 本表装置清单（device_name 合法值）",
    ]
    if devices:
        for d in devices:
            lines.append(f"- `{d}`")
    else:
        lines.append("- （未配置装置清单）")
    lines.extend(["", "### 本表列名清单（英文列名 -> 中文含义）"])
    for k in sorted(meanings.keys()):
        lines.append(f"- `{k}`: {meanings[k]}")
    return "\n".join(lines)


# ======================================================================
# 数据库连接管理
# ======================================================================
class DatabaseManager:
    """
    MySQL 数据库连接管理器

    与 test_qa_with_llm_official.py 中 MySQLConnection 的使用方式兼容，
    同时也可独立使用（直接通过 pymysql / mysql-connector 连接）。
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 3306,
        user: str = "root",
        password: str = None,
        database: str = "finance",
        charset: str = "utf8mb4",
    ):
        self.host = host
        self.port = port
        self.user = user
        self.password = os.environ.get("FACT_PROBE_MYSQL_PASSWORD", "") if password is None else password
        self.database = database
        self.charset = charset
        self.connection = None
        self._connected = False

    # ------------------------------------------------------------------
    # 连接 / 断开
    # ------------------------------------------------------------------
    def connect(self) -> bool:
        """建立数据库连接，返回是否成功"""
        try:
            if MYSQL_DRIVER == "pymysql":
                self.connection = pymysql.connect(
                    host=self.host,
                    port=self.port,
                    user=self.user,
                    password=self.password,
                    database=self.database,
                    charset=self.charset,
                    cursorclass=pymysql.cursors.Cursor,
                )
            elif MYSQL_DRIVER == "mysql-connector":
                self.connection = mysql.connector.connect(
                    host=self.host,
                    port=self.port,
                    user=self.user,
                    password=self.password,
                    database=self.database,
                    charset=self.charset,
                )
            else:
                raise ImportError(
                    "未找到可用的 MySQL 驱动，请安装: pip install pymysql 或 pip install mysql-connector-python"
                )
            self._connected = True
            print(f"[DatabaseManager] ✓ 数据库连接成功 ({self.host}:{self.port}/{self.database})")
            return True
        except Exception as e:
            print(f"[DatabaseManager] ✗ 数据库连接失败: {e}")
            self._connected = False
            return False

    def disconnect(self):
        """关闭数据库连接"""
        if self.connection:
            try:
                self.connection.close()
                print("[DatabaseManager] ✓ 数据库连接已关闭")
            except Exception as e:
                print(f"[DatabaseManager] 关闭连接时出错: {e}")
            finally:
                self.connection = None
                self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected and self.connection is not None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()

    # ------------------------------------------------------------------
    # SQL 构建（复用 test_qa_with_llm_official.py 的 build_sql_query）
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_stcodes(stcode: Union[str, List[str]]) -> List[str]:
        """
        将 stcode 参数统一为列表格式

        支持:
          - 单个字符串: "300750"  或 "600052.SH"
          - 逗号分隔:  "600052, 300081"
          - 列表:      ["600052", "300081"]

        返回去重保序的字符串列表（去除前后空白）。
        """
        if isinstance(stcode, str):
            parts = [s.strip() for s in stcode.split(",") if s.strip()]
        elif isinstance(stcode, list):
            parts = [str(s).strip() for s in stcode if str(s).strip()]
        else:
            parts = [str(stcode)]
        # 去重保序
        seen: set = set()
        result: List[str] = []
        for p in parts:
            if p not in seen:
                seen.add(p)
                result.append(p)
        return result

    @staticmethod
    def build_sql_query(
        stcode: Union[str, List[str]],
        fields: List[str],
        date_range: Dict[str, Any] = None,
    ) -> Tuple[str, List[Any]]:
        """
        根据字段列表和日期信息构建 SQL 查询语句

        Args:
            stcode: 股票代码，支持多种格式：
                - 单个: "300750"  或 "600052.SH"
                - 逗号分隔: "600052, 300081"
                - 列表: ["600052", "300081"]
            fields: 要查询的字段列表
            date_range: 日期信息字典，支持以下格式：
                - {"开始日期": "YYYY-MM-DD", "结束日期": "YYYY-MM-DD"}  （Agent1输出格式）
                - {"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD"}  （旧格式兼容）
                - {"specific_dates": ["YYYY-MM-DD", ...]}

        Returns:
            (sql_query, params): SQL 语句和参数列表
        """
        stcode_list = DatabaseManager._normalize_stcodes(stcode)

        # 必需的元数据字段（始终从因子表获取）
        required_fields = ["id", "stcode", "dt"]
        select_fields: List[str] = []
        processed = set()

        # 先加必需字段
        for f in required_fields:
            select_fields.append(f"f.{f}")
            processed.add(f)

        # 加指标字段
        stock_info_fields = {"stock_name", "company_name", "gics", "industry"}
        for f in fields:
            if f in processed:
                continue
            if f in stock_info_fields:
                select_fields.append(f"s.{f}")
            else:
                select_fields.append(f"f.{f}")
            processed.add(f)

        # 为了在 normalized_data 中保留「代码 ↔ 公司名」映射，
        # 额外总是从 stock_data 表查询 company_name / stock_name，
        # 即便 Agent1 没有显式请求这些字段。
        for extra_f in ("company_name", "stock_name"):
            if extra_f not in processed:
                select_fields.append(f"s.{extra_f}")
                processed.add(extra_f)

        select_clause = ", ".join(select_fields)

        # WHERE —— 支持单个或多个 stcode
        params: List[Any] = []
        if len(stcode_list) == 1:
            where_conditions = ["CAST(f.stcode AS UNSIGNED) = CAST(%s AS UNSIGNED)"]
            params.append(stcode_list[0])
        else:
            placeholders = ",".join(["CAST(%s AS UNSIGNED)"] * len(stcode_list))
            where_conditions = [f"CAST(f.stcode AS UNSIGNED) IN ({placeholders})"]
            params.extend(stcode_list)

        if date_range:
            # 兼容两种日期字段名风格
            start_date = date_range.get("开始日期") or date_range.get("start_date")
            end_date = date_range.get("结束日期") or date_range.get("end_date")
            specific_dates = date_range.get("specific_dates")

            if specific_dates and isinstance(specific_dates, list):
                specific_dates = [d for d in specific_dates if d is not None]
                if specific_dates:
                    date_placeholders = ",".join(["%s"] * len(specific_dates))
                    where_conditions.append(f"f.dt IN ({date_placeholders})")
                    params.extend(specific_dates)
            elif start_date and end_date:
                where_conditions.append("f.dt >= %s AND f.dt <= %s")
                params.extend([start_date, end_date])
            elif start_date:
                where_conditions.append("f.dt >= %s")
                params.append(start_date)
            elif end_date:
                where_conditions.append("f.dt <= %s")
                params.append(end_date)

        where_clause = " AND ".join(where_conditions)

        # 拼接是否需要 JOIN stock_data 表：
        # 1) 如果查询字段中包含任何 stock_info_fields
        # 2) 或者我们额外选择了 s.company_name / s.stock_name
        need_join = any(f in stock_info_fields for f in fields) or any(
            col.startswith("s.") for col in select_fields
        )
        if need_join:
            sql_query = (
                f"SELECT {select_clause} "
                f"FROM stock_jbm_factors f "
                f"LEFT JOIN stock_data s ON s.stock_code = f.stcode "
                f"WHERE {where_clause} "
                f"ORDER BY f.stcode, f.dt"
            )
        else:
            sql_query = (
                f"SELECT {select_clause} "
                f"FROM stock_jbm_factors f "
                f"WHERE {where_clause} "
                f"ORDER BY f.stcode, f.dt"
            )

        return sql_query, params

    # ------------------------------------------------------------------
    # 安全 SQL 执行（复用 test_qa_with_llm_official.py 的 execute_sql_query）
    # ------------------------------------------------------------------
    def execute_sql_query(self, sql_query: str, params: List[Any] = None) -> pd.DataFrame:
        """
        安全执行 SQL 查询（仅允许 SELECT）

        Args:
            sql_query: SQL 查询语句
            params: 参数列表

        Returns:
            pd.DataFrame: 查询结果

        Raises:
            ValueError: SQL 包含非法关键字
            RuntimeError: 数据库未连接或执行失败
        """
        if not self.is_connected:
            raise RuntimeError("[DatabaseManager] 数据库未连接，请先调用 connect()")

        # 安全检查
        sql_upper = sql_query.strip().upper()
        if not sql_upper.startswith("SELECT"):
            raise ValueError("只允许执行 SELECT 查询")

        dangerous_keywords = [
            "DROP", "DELETE", "UPDATE", "INSERT",
            "ALTER", "CREATE", "TRUNCATE", "EXEC", "EXECUTE",
        ]
        for kw in dangerous_keywords:
            if kw in sql_upper:
                raise ValueError(f"SQL 查询包含不允许的关键字: {kw}")

        try:
            cursor = self.connection.cursor()
            # pymysql 的 cursor.execute 会对 query 做 `%` 格式化：
            # - 当 params 为空元组时，如果 SQL 里出现 LIKE '%xx%' 会触发
            #   TypeError: not enough arguments for format string
            # 因此：只有当 params 非空时才传入 params。
            if params:
                cursor.execute(sql_query, tuple(params))
            else:
                cursor.execute(sql_query)

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            if not rows:
                return pd.DataFrame(columns=columns)

            return pd.DataFrame(rows, columns=columns)

        except Exception as e:
            print(f"[DatabaseManager] 执行 SQL 查询失败: {e}")
            traceback.print_exc()
            raise

    # ------------------------------------------------------------------
    # 高级查询：根据 Agent1 的 field_plan 查询数据
    # ------------------------------------------------------------------
    def query_by_field_plan(
        self,
        field_plan: Dict[str, Any],
        stcode: Union[str, List[str]],
    ) -> pd.DataFrame:
        """
        根据 Agent1 输出的 field_plan 构建 SQL 并执行查询

        支持单公司和多公司查询。

        Args:
            field_plan: Agent1 写入黑板的字段规划结果，格式如：
                {
                    "字段需求": [
                        {"原始指标": "...", "所需字段": ["f1","f2"], "状态": "direct/calculable"},
                        ...
                    ],
                    "查询时间": {"开始日期": "YYYY-MM-DD", "结束日期": "YYYY-MM-DD"}
                }
            stcode: 股票代码，支持多种格式：
                - 单个: "300750"
                - 逗号分隔: "600052, 300081"
                - 列表: ["600052", "300081"]

        Returns:
            pd.DataFrame: 查询结果（多公司时按 stcode, dt 排序）
        """
        stcode_list = self._normalize_stcodes(stcode)

        # 收集所有需要查询的字段
        all_fields: List[str] = []
        field_requirements = field_plan.get("字段需求", [])
        for req in field_requirements:
            needed = req.get("所需字段", [])
            if isinstance(needed, list):
                all_fields.extend(needed)
            elif isinstance(needed, str):
                all_fields.append(needed)

        # 去重
        all_fields = list(dict.fromkeys(all_fields))

        if not all_fields:
            raise ValueError("[DatabaseManager] field_plan 中未指定任何字段")

        # 构建日期范围
        date_range = field_plan.get("查询时间", {})

        # 构建并执行 SQL（stcode_list 直接传入，build_sql_query 已支持多公司）
        sql_query, params = self.build_sql_query(stcode_list, all_fields, date_range)
        print(f"[DatabaseManager] 股票代码: {stcode_list}")
        print(f"[DatabaseManager] 构建 SQL: {sql_query[:200]}...")
        print(f"[DatabaseManager] 查询参数: {params}")

        df = self.execute_sql_query(sql_query, params)
        print(f"[DatabaseManager] ✓ 查询完成，返回 {len(df)} 行 × {len(df.columns)} 列")

        return df

    # ------------------------------------------------------------------
    # 电力（power_models）：按物理表 + device_name(s) + 时间窗口查询
    # ------------------------------------------------------------------
    _POWER_SQL_IDENT = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")

    @classmethod
    def _assert_power_sql_identifier(cls, name: str, label: str) -> str:
        s = (name or "").strip()
        if not s or not cls._POWER_SQL_IDENT.match(s):
            raise ValueError(f"[DatabaseManager] 非法的{label}标识: {name!r}（仅允许字母数字下划线）")
        return s

    @staticmethod
    def _power_physical_table_from_qa(qa: Dict[str, Any]) -> str:
        if not isinstance(qa, dict):
            return ""
        md = qa.get("mysql_data")
        if isinstance(md, dict) and md.get("table"):
            return str(md.get("table")).strip()
        if qa.get("table"):
            return str(qa.get("table")).strip()
        return ""

    @staticmethod
    def _power_device_names_from_qa(qa: Dict[str, Any]) -> List[str]:
        if not isinstance(qa, dict):
            return []
        out: List[str] = []
        md = qa.get("mysql_data") if isinstance(qa.get("mysql_data"), dict) else {}
        if md.get("device_name"):
            out.append(str(md.get("device_name")).strip())
        dns = md.get("device_names")
        if isinstance(dns, list):
            out.extend([str(x).strip() for x in dns if x is not None and str(x).strip()])
        if qa.get("device_name"):
            out.append(str(qa.get("device_name")).strip())
        dns2 = qa.get("device_names")
        if isinstance(dns2, list):
            out.extend([str(x).strip() for x in dns2 if x is not None and str(x).strip()])
        seen = set()
        uniq: List[str] = []
        for x in out:
            if x and x not in seen:
                seen.add(x)
                uniq.append(x)
        return uniq

    @staticmethod
    def _power_device_names_from_field_plan(field_plan: Dict[str, Any]) -> List[str]:
        if not isinstance(field_plan, dict):
            return []
        out: List[str] = []
        dns = field_plan.get("device_names")
        if isinstance(dns, list):
            out.extend([str(x).strip() for x in dns if x is not None and str(x).strip()])
        elif isinstance(dns, str) and dns.strip():
            out.append(dns.strip())
        dev_zh = field_plan.get("设备")
        if isinstance(dev_zh, str) and dev_zh.strip():
            out.append(dev_zh.strip())
        elif isinstance(dev_zh, list):
            out.extend([str(x).strip() for x in dev_zh if x is not None and str(x).strip()])
        seen = set()
        uniq: List[str] = []
        for x in out:
            if x and x not in seen:
                seen.add(x)
                uniq.append(x)
        return uniq

    @staticmethod
    def _power_datetime_bounds_from_field_plan(
        field_plan: Dict[str, Any],
    ) -> Tuple[Optional[str], Optional[str]]:
        """来自 Agent1 的小时级时间窗：(开始时间, 结束时间) 原样字符串，供 MySQL 比较。"""
        if not isinstance(field_plan, dict):
            return None, None
        qt = field_plan.get("查询时间") or {}
        if not isinstance(qt, dict):
            return None, None
        t0 = (
            qt.get("开始时间")
            or qt.get("start_datetime")
            or qt.get("开始时刻")
        )
        t1 = (
            qt.get("结束时间")
            or qt.get("end_datetime")
            or qt.get("结束时刻")
        )
        s0 = str(t0).strip() if t0 else ""
        s1 = str(t1).strip() if t1 else ""
        return (s0 or None, s1 or None)

    @staticmethod
    def _power_date_bounds_from_qa(qa: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """返回 (开始日期, 结束日期) YYYY-MM-DD，可能为 (None, None)。"""
        if not isinstance(qa, dict):
            return None, None
        if qa.get("date"):
            d = str(qa.get("date")).strip()[:10]
            return d, d
        if isinstance(qa.get("dates"), list) and qa.get("dates"):
            ds = [str(x).strip()[:10] for x in qa.get("dates") if x is not None and str(x).strip()]
            if ds:
                return min(ds), max(ds)
        tr = qa.get("time_range") or qa.get("date_range")
        if isinstance(tr, dict):
            sd = tr.get("开始日期") or tr.get("start_date") or tr.get("start")
            ed = tr.get("结束日期") or tr.get("end_date") or tr.get("end")
            if sd or ed:
                return (str(sd).strip()[:10] if sd else None, str(ed).strip()[:10] if ed else None)
        crs = qa.get("calculation_results") or []
        for cr in crs:
            if not isinstance(cr, dict):
                continue
            du = cr.get("data_used") or {}
            if not isinstance(du, dict):
                continue
            dlist = du.get("dates")
            if isinstance(dlist, list) and dlist:
                ds = [str(x).strip()[:10] for x in dlist if x is not None and str(x).strip()]
                if ds:
                    return min(ds), max(ds)
        md = qa.get("mysql_data") if isinstance(qa.get("mysql_data"), dict) else {}
        ts = md.get("timestamp")
        if ts:
            d = str(ts).strip()[:10]
            return d, d
        return None, None

    @staticmethod
    def _power_fields_from_plan_and_qa(field_plan: Dict[str, Any], qa: Dict[str, Any]) -> List[str]:
        all_fields: List[str] = []
        reqs = (field_plan or {}).get("字段需求", [])
        if isinstance(reqs, list):
            for req in reqs:
                if not isinstance(req, dict):
                    continue
                needed = req.get("所需字段", [])
                if isinstance(needed, list):
                    all_fields.extend(str(x).strip() for x in needed if x is not None and str(x).strip())
                elif isinstance(needed, str) and needed.strip():
                    all_fields.append(needed.strip())
        all_fields = list(dict.fromkeys(all_fields))
        if all_fields:
            return all_fields
        if isinstance(qa, dict):
            ri = qa.get("required_indicators")
            if isinstance(ri, list) and ri:
                return [str(x).strip() for x in ri if x is not None and str(x).strip()]
            indicator = qa.get("indicator")
            if isinstance(indicator, list):
                # Only direct lookups used annotated columns as a fallback.
                # Keep computed tasks dependent on the generated field plan.
                if isinstance(qa.get("mysql_data"), dict):
                    return [field.strip() for field in indicator if isinstance(field, str) and field.strip()]
            elif isinstance(indicator, str) and indicator.strip():
                return [indicator.strip()]
        return []

    @classmethod
    def build_power_sql_query(
        cls,
        table: str,
        fields: List[str],
        device_names: List[str],
        limit: int = 5000,
        date_start: Optional[str] = None,
        date_end: Optional[str] = None,
        datetime_start: Optional[str] = None,
        datetime_end: Optional[str] = None,
    ) -> Tuple[str, List[Any]]:
        """
        电力物理表查询：必须带表名与 device 条件。
        优先使用 datetime_start/datetime_end 对 `timestamp` 做闭区间（小时级）；
        否则退回 DATE(`timestamp`) 与 date_start/date_end 的按日闭区间。
        """
        t = cls._assert_power_sql_identifier(table, "表名")
        schema = cls._assert_power_sql_identifier(POWER_MYSQL_SCHEMA, "电力库名")
        if not device_names:
            raise ValueError("[DatabaseManager] power 查询需要至少一个 device_name / device_names")

        meta = ["data_id", "timestamp", "device_name"]
        select_parts: List[str] = []
        seen = set()
        for col in meta + (fields or []):
            if not col:
                continue
            c = cls._assert_power_sql_identifier(col, "列名")
            if c in seen:
                continue
            seen.add(c)
            select_parts.append(f"`{c}`")
        if not select_parts:
            raise ValueError("[DatabaseManager] power 查询未能组装 SELECT 列")

        where_parts: List[str] = []
        params: List[Any] = []

        ds = (datetime_start or "").strip()
        de = (datetime_end or "").strip()
        if ds and de:
            where_parts.append("`timestamp` >= %s AND `timestamp` <= %s")
            params.extend([ds, de])
        elif ds:
            where_parts.append("`timestamp` >= %s")
            params.append(ds)
        elif de:
            where_parts.append("`timestamp` <= %s")
            params.append(de)
        else:
            d0 = (date_start or "").strip()[:10] if date_start else ""
            d1 = (date_end or "").strip()[:10] if date_end else ""
            if d0 and d1:
                where_parts.append("DATE(`timestamp`) >= %s AND DATE(`timestamp`) <= %s")
                params.extend([d0, d1])
            elif d0:
                where_parts.append("DATE(`timestamp`) >= %s")
                params.append(d0)
            elif d1:
                where_parts.append("DATE(`timestamp`) <= %s")
                params.append(d1)

        if len(device_names) == 1:
            where_parts.append("`device_name` = %s")
            params.append(device_names[0])
        else:
            ph = ",".join(["%s"] * len(device_names))
            where_parts.append(f"`device_name` IN ({ph})")
            params.extend(device_names)

        where_sql = " AND ".join(where_parts) if where_parts else "1=1"
        lim = max(1, min(int(limit), 50000))
        sql = (
            f"SELECT {', '.join(select_parts)} FROM `{schema}`.`{t}` "
            f"WHERE {where_sql} ORDER BY `timestamp` ASC LIMIT {lim}"
        )
        return sql, params

    def query_power_for_qa(self, field_plan: Dict[str, Any], qa: Dict[str, Any], limit: int = 5000) -> pd.DataFrame:
        """
        根据 QA 与 field_plan 组装并执行电力查询：
        1) 物理表 table：仅来自 qa（题目给定），不信任 LLM 改表名
        2) 设备 device_names：优先 field_plan（Agent1 从问题解析），否则回退 qa 中的 device 字段
        3) 时间：优先 field_plan 查询时间中的 开始时间/结束时间（小时级），否则按日回退
        4) 指标列：来自 field_plan 字段需求，必要时回退 qa 的 indicator 等
        """
        if not isinstance(qa, dict):
            raise ValueError("[DatabaseManager] query_power_for_qa 需要 dict 类型的 qa")

        table = self._power_physical_table_from_qa(qa)
        if not table:
            raise ValueError("[DatabaseManager] power QA 缺少物理表：请在 mysql_data.table 或顶层 table 提供表名")

        devices = self._power_device_names_from_field_plan(field_plan or {})
        if not devices:
            devices = self._power_device_names_from_qa(qa)
        if not devices:
            raise ValueError(
                "[DatabaseManager] power 缺少设备名：请由 Agent1 在 field_plan.device_names 给出，"
                "或在 qa 中提供 device_name / device_names"
            )

        dt0, dt1 = self._power_datetime_bounds_from_field_plan(field_plan or {})
        qt = (field_plan or {}).get("查询时间") or {}
        d0 = qt.get("开始日期") or qt.get("start_date")
        d1 = qt.get("结束日期") or qt.get("end_date")
        if d0:
            d0 = str(d0).strip()[:10]
        if d1:
            d1 = str(d1).strip()[:10]
        if not dt0 and not dt1:
            if not d0 and not d1:
                d0, d1 = self._power_date_bounds_from_qa(qa)

        fields = self._power_fields_from_plan_and_qa(field_plan or {}, qa)
        sql, params = self.build_power_sql_query(
            table,
            fields,
            devices,
            limit=limit,
            date_start=d0,
            date_end=d1,
            datetime_start=dt0,
            datetime_end=dt1,
        )

        print(f"[DatabaseManager] [power] 物理表: {table!r}, 设备数: {len(devices)}")
        if dt0 or dt1:
            print(f"[DatabaseManager] [power] 时间窗(小时级): {dt0!r} ~ {dt1!r}")
        else:
            print(f"[DatabaseManager] [power] 时间窗(按日): {d0!r} ~ {d1!r}")
        print(f"[DatabaseManager] [power] 构建 SQL: {sql[:220]}...")
        print(f"[DatabaseManager] [power] 查询参数: {params}")

        df = self.execute_sql_query(sql, params)
        print(f"[DatabaseManager] [power] ✓ 查询完成，返回 {len(df)} 行 × {len(df.columns)} 列")
        return df

