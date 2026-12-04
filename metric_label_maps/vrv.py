MODEL_FOLDER = "0092_VRV"
MYSQL_TABLE = "vrv"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "central_control_comm_status": "集中控制通信状态",
    "compressor_freq": "压缩机运行频率Hz",
    "electronic_expansion_valve_opening": "电子膨胀阀开度%",
    "fault_code": "故障代码",
    "filter_clog_alarm": "滤网堵塞报警",
    "high_pressure": "高压压力MPa",
    "indoor_fan_speed": "室内风机转速rpm",
    "indoor_return_air_temp": "室内回风温度°C",
    "indoor_supply_air_temp": "室内送风温度°C",
    "low_pressure": "低压压力MPa",
    "operating_mode": "制冷/制热模式",
    "outdoor_fan_speed": "室外风机转速rpm",
    "refrigerant_leak_alarm": "冷媒泄漏检测报警",
    "run_status": "运行状态",
    "set_temp": "设定温度°C",
    "total_current": "系统总电流A",
    "total_power": "系统总功率kW"
}
