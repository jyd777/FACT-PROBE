MODEL_FOLDER = "0004_±800kV 晶闸管换流阀"
MYSQL_TABLE = "thyristor_converter_valve_800kv"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "cond_max": "冷却水水质电导率μS/cm",
    "cooling_water_temp": "冷却水温度°C",
    "d_sf6": "SF6气体密度kg/m³",
    "fan_operation_status": "风机运行状态",
    "fan_speed": "风机转速rpm",
    "flow_water": "冷却水流量L/min",
    "h2o_sf6": "SF6气体微水含量ppm",
    "i_valve": "阀电流A",
    "i_valve_a": "阀A电流A",
    "i_valve_b": "阀B电流A",
    "last_test_timestamp": "最近一次试验时间戳",
    "operation_status": "阀运行状态",
    "pressure_water": "冷却水压力MPa",
    "protection_status": "阀保护动作状态",
    "sf6_gas_pressure": "SF6气体压力MPa",
    "trigger_pulse_status": "触发脉冲状态",
    "u_valve": "阀电压kV",
    "u_valve_a": "阀A电压kV",
    "u_valve_b": "阀B电压kV",
    "valve_temperature": "阀温度°C",
    "valve_temperature_a": "阀A温度°C",
    "valve_temperature_b": "阀B温度°C"
}
