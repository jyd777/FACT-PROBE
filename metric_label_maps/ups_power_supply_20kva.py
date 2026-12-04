MODEL_FOLDER = "0096_20kVA UPS电源"
MYSQL_TABLE = "ups_power_supply_20kva"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "alarm_status": "告警状态",
    "battery_internal_resistance": "电池内阻mΩ",
    "battery_soh": "电池健康度（SOH）%",
    "battery_temp": "电池温度°C",
    "battery_voltage": "电池电压V",
    "f_out": "输出频率Hz",
    "inverter_temp": "逆变器温度°C",
    "load_ratio": "负载率%",
    "operation_mode": "运行状态",
    "v_bypass": "旁路电压V",
    "v_in": "输入电压V",
    "v_out": "输出电压V"
}
