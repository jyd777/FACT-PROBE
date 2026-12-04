"""
数据序列化器（Data Serializer）

本模块是多智能体系统中的"系统组件"，不属于任何Agent，负责：
  1. 将 SQL 查询返回的 DataFrame 转换为标准化的 normalized_data 格式
"""
import json
import traceback
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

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
# 数据序列化器（Data Serializer）
# ======================================================================
class DataSerializer:
    """
    数据序列化器：将 SQL 查询返回的 DataFrame 转换为标准化的 normalized_data 格式

    单公司输出格式（扁平列式结构）：
      {
        "dates": ["2024-03-31", "2024-06-30"],
        "field_a": [val1, val2],
        "field_b": [val3, val4],
        ...
      }

    多公司输出格式（按 stcode 分组）：
      {
        "600052.SH": {
          "dates": ["2024-03-31", "2024-06-30"],
          "field_a": [val1, val2]
        },
        "300081.SZ": {
          "dates": ["2024-03-31", "2024-06-30"],
          "field_a": [val3, val4]
        }
      }
    """

    @staticmethod
    def serialize(
        df: pd.DataFrame,
        indicator_fields: List[str] = None,
    ) -> Dict[str, Any]:
        """
        将 DataFrame 序列化为 normalized_data

        自动检测 DataFrame 中是否包含多个 stcode：
          - 单公司 → 扁平列式结构
          - 多公司 → 按 stcode 分组的嵌套结构

        Args:
            df: SQL 查询返回的 DataFrame（必须包含 'dt' 列）
            indicator_fields: 需要序列化的指标字段列表。
                如果为 None，则自动取除 id/stcode/dt 之外的所有列。

        Returns:
            Dict: normalized_data 字典
        """
        if df.empty:
            return {}

        # 元数据列（不参与序列化）
        # 保留 stcode/dt 作为纯索引类字段不进入 normalized_data，
        # 但将 company_name / stock_name 等公司信息作为普通字段序列化，
        # 方便在多公司场景下让 LLM 直接拿到「代码 ↔ 公司名」映射。
        meta_cols = {"id", "stcode", "dt"}

        # 确定要处理的字段
        if indicator_fields is None:
            indicator_fields = [c for c in df.columns if c not in meta_cols]

        # 检测是否多公司
        unique_stcodes = []
        if "stcode" in df.columns:
            unique_stcodes = df["stcode"].dropna().unique().tolist()

        if len(unique_stcodes) > 1:
            # ---------- 多公司：按 stcode 分组 ----------
            return DataSerializer._serialize_multi(df, indicator_fields, unique_stcodes)
        else:
            # ---------- 单公司：扁平结构 ----------
            return DataSerializer._serialize_single(df, indicator_fields)

    @staticmethod
    def _serialize_single(
        df: pd.DataFrame,
        indicator_fields: List[str],
    ) -> Dict[str, Any]:
        """单公司序列化（扁平列式结构）"""
        # 确保按日期排序
        if "dt" in df.columns:
            df = df.sort_values("dt").reset_index(drop=True)

        normalized: Dict[str, Any] = {}

        # 共享日期轴
        if "dt" in df.columns:
            normalized["dates"] = df["dt"].astype(str).tolist()

        # 每个指标字段直接输出为值数组（与 dates 对齐）
        for field in indicator_fields:
            if field not in df.columns:
                continue
            normalized[field] = [
                DataSerializer._convert_value(v) for v in df[field].tolist()
            ]

        return normalized

    @staticmethod
    def _serialize_multi(
        df: pd.DataFrame,
        indicator_fields: List[str],
        stcodes: list,
    ) -> Dict[str, Any]:
        """多公司序列化（按 stcode 分组）"""
        result: Dict[str, Any] = {}

        for code in stcodes:
            code_str = str(code)
            sub_df = df[df["stcode"] == code].copy()
            if sub_df.empty:
                continue
            # 对每个公司子集使用单公司序列化
            result[code_str] = DataSerializer._serialize_single(sub_df, indicator_fields)

        return result

    @staticmethod
    def _convert_value(val: Any) -> Any:
        """将 pandas/numpy 数值转为 Python 原生类型"""
        if pd.isna(val):
            return None
        try:
            # numpy int/float → Python int/float
            import numpy as np
            if isinstance(val, (np.integer,)):
                return int(val)
            if isinstance(val, (np.floating,)):
                return float(val)
        except ImportError:
            pass
        return val

