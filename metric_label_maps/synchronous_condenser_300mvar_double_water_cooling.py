MODEL_FOLDER = "0015_300Mvar 双水内冷调相机"
MYSQL_TABLE = "synchronous_condenser_300mvar_double_water_cooling"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bearing_temp": "轴承温度℃",
    "c_cond_max": "冷却水电导率μS/cm",
    "cooling_water_leak_detection_status": "漏水检测状态",
    "cooling_water_pressure": "冷却水压力MPa",
    "cooling_water_pump_status": "冷却水泵运行状态",
    "excitation_system_status": "励磁系统状态",
    "f_rotor_min": "转子冷却水流量m³/h",
    "f_stator_min": "定子冷却水流量m³/h",
    "h2_pressure_max": "氢气压力MPa",
    "h2_purity_min": "氢气纯度%",
    "i_exc_max": "励磁电流A",
    "i_stator_rated": "定子电流A",
    "protection_status": "保护装置状态",
    "q_rated": "无功功率输出Mvar",
    "rotor_cooling_water_inlet_temp": "转子冷却水进水温度℃",
    "rotor_cooling_water_outlet_temp": "转子冷却水出水温度℃",
    "rotor_winding_temp": "转子绕组温度℃",
    "stator_cooling_water_inlet_temp": "定子冷却水进水温度℃",
    "stator_cooling_water_outlet_temp": "定子冷却水出水温度℃",
    "stator_winding_temp": "定子绕组温度℃",
    "v_exc_max": "励磁电压V",
    "v_stator_max": "定子电压kV",
    "v_vib_max": "振动幅值mm"
}
