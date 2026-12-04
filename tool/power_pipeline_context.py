"""
电力管线：
- Agent0 注入当前物理表与字段清单（不注入装置清单，装置由问题解析）
- Agent1 通过 schema 文本获取字段清单与装置清单做校验
"""

import json
import os
from typing import Any, Dict, List, Optional

from tool.database_manage import DatabaseManager, load_power_table_metric_meanings

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TABLE_DEVICE_JSON = os.path.join(_ROOT, "dataset", "power", "table_device.json")

_table_device_map: Optional[Dict[str, List[str]]] = None


def load_table_device_map() -> Dict[str, List[str]]:
    """读取 dataset/power/table_device.json；key 为物理表名。"""
    global _table_device_map
    if _table_device_map is not None:
        return _table_device_map
    out: Dict[str, List[str]] = {}
    try:
        with open(TABLE_DEVICE_JSON, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k, v in raw.items():
                key = str(k).strip()
                if not key:
                    continue
                if isinstance(v, list):
                    out[key] = [str(x).strip() for x in v if x is not None and str(x).strip()]
                else:
                    out[key] = []
    except Exception:
        out = {}
    _table_device_map = out
    return _table_device_map


def device_names_for_table(table: str) -> List[str]:
    t = (table or "").strip()
    if not t:
        return []
    m = load_table_device_map()
    if t in m:
        return list(m[t])
    tl = t.lower()
    for k, v in m.items():
        if k.lower() == tl:
            return list(v)
    return []


def build_power_table_catalog_block_for_agent0(qa_context: Dict[str, Any]) -> str:
    if not isinstance(qa_context, dict):
        qa_context = {}
    table = DatabaseManager._power_physical_table_from_qa(qa_context)
    if not table:
        return "【物理表】未在 qa_context 中找到 `mysql_data.table` 或 `table`。\n\n"

    meanings = load_power_table_metric_meanings(table)

    lines: List[str] = [
        f"【本题物理表】`{table}`（库 `power_models`）",
        "",
        "装置名请仅根据用户问题解析，不要依赖数据库装置清单。",
        "",
        f"**本表可选字段**（`metric_label_maps/{table}.py`，列名 → 含义）：",
        "",
    ]
    for k in sorted(meanings.keys()):
        lines.append(f"- `{k}`: {meanings[k]}")
    lines.append("")
    return "\n".join(lines)
