MODEL_FOLDER = "0022_SSZ11-50000_110"
MYSQL_TABLE = "ssz11_50000_110"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bushing_df_capacitance": "套管介损与电容量介损（tanδ）无量纲",
    "cooler_status": "冷却器运行状态",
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
    "oil_pressure": "油泵出口压力kPa",
    "oil_pump_status": "油泵运行状态与压力状态（离散）",
    "online_monitor_status": "在线监测装置状态",
    "tap_change_total": "有载分接开关动作次数次",
    "tap_motor_current": "有载分接开关驱动电机电流A",
    "tap_oil_level": "有载分接开关油室油位mm",
    "top_oil_temp": "顶层油温℃",
    "winding_hotspot_temp": "绕组热点温度℃"
}
