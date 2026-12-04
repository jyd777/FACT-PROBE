MODEL_FOLDER = "0005_±1100kV 柔直换流阀"
MYSQL_TABLE = "vsc_converter_valve_1100kv"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "control_status": "阀控系统状态",
    "cooling_water_temp": "冷却水温度°C",
    "fan_status": "冷却风扇状态",
    "flow_design": "冷却水流量L/min",
    "i_valve": "阀侧电流A",
    "insulation_status": "阀塔绝缘状态",
    "leak_alarm": "SF6气体泄漏告警",
    "sf6_gas_pressure": "SF6气体压力MPa",
    "sm_status": "子模块状态",
    "u_valve": "阀侧电压kV",
    "unbalance_degree": "子模块电容电压均衡度%",
    "v_cap": "子模块电容电压V",
    "valve_body_temp": "阀体温度°C"
}
