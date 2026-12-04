MODEL_FOLDER = "0006_ODFPS-1000000_1000"
MYSQL_TABLE = "odfps_1000000_1000"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bushing_tan_delta": "套管介损",
    "cooling_status": "冷却系统运行状态",
    "cooling_water_flow": "冷却水压力/流量-冷却水流量m³/h",
    "cooling_water_pressure": "冷却水压力/流量-冷却水压力MPa",
    "cooling_water_temp": "冷却水温度℃",
    "core_ground_current": "铁芯接地电流mA",
    "neutral_current": "中性点接地电流A",
    "neutral_displacement_voltage": "中性点位移电压V",
    "oil_dga_c2h2": "油色谱分析-乙炔(C2H2)μL/L",
    "oil_dga_c2h4": "油色谱分析-乙烯(C2H4)μL/L",
    "oil_dga_c2h6": "油色谱分析-乙烷(C2H6)μL/L",
    "oil_dga_ch4": "油色谱分析-甲烷(CH4)μL/L",
    "oil_dga_co": "油色谱分析-一氧化碳(CO)μL/L",
    "oil_dga_co2": "油色谱分析-二氧化碳(CO2)μL/L",
    "oil_dga_h2": "油色谱分析-氢气(H2)μL/L",
    "oil_dga_total_hydrocarbons": "油色谱分析-总烃μL/L",
    "oil_level": "油位m",
    "on_load_tap_changer_operations": "有载分接开关动作次数次",
    "tap_oil_level": "有载分接开关油室油位m",
    "top_oil_temp": "顶层油温℃",
    "winding_hotspot_temp": "绕组热点温度℃"
}
