MODEL_FOLDER = "0002_±800kV 高端换流变"
MYSQL_TABLE = "converter_transformer_800kv_high_end"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bushing_pressure": "本体及附件压力/密度-套管压力KPa",
    "c2h2_oltc": "有载分接开关油室油色谱μL/L",
    "conservator_pressure": "本体及附件压力/密度-储油柜压力KPa",
    "cooling_system_status": "冷却系统运行状态",
    "cooling_water_flow": "冷却水系统参数-流量m³/h",
    "cooling_water_pressure": "冷却水系统参数-水压MPa",
    "cooling_water_temp": "冷却水系统参数-水温℃",
    "core_ground_current": "铁芯接地电流mA",
    "oil_dga_c2h2": "油色谱分析-乙炔(C2H2)μL/L",
    "oil_dga_c2h4": "油色谱分析-乙烯(C2H4)μL/L",
    "oil_dga_c2h6": "油色谱分析-乙烷(C2H6)μL/L",
    "oil_dga_ch4": "油色谱分析-甲烷(CH4)μL/L",
    "oil_dga_co": "油色谱分析-一氧化碳(CO)μL/L",
    "oil_dga_co2": "油色谱分析-二氧化碳(CO2)μL/L",
    "oil_dga_h2": "油色谱分析-氢气(H2)μL/L",
    "oil_dga_total_hydrocarbon": "油色谱分析-总烃μL/L",
    "oil_level": "油位mm",
    "oltc_motor_status": "有载分接开关（OLTC）运行状态-电机运行状态",
    "oltc_operation_count": "有载分接开关（OLTC）运行状态-操作次数次",
    "oltc_overall_status": "有载分接开关（OLTC）运行状态-整体状态",
    "oltc_tap_position": "有载分接开关（OLTC）运行状态-档位",
    "pd_change_rate": "局部放电量pC",
    "rel_change_tan": "套管介损及电容量tanδ（无量纲），电容量（pF）",
    "sf6_gas_pressure_density": "SF6气体压力/密度MPa",
    "top_oil_temp": "顶层油温℃",
    "transformer_body_pressure": "本体及附件压力/密度-本体压力KPa",
    "winding_hotspot_temp": "绕组热点温度℃"
}
