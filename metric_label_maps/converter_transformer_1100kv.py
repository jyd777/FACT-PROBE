MODEL_FOLDER = "0003_±1100kV 换流变"
MYSQL_TABLE = "converter_transformer_1100kv"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "ambient_temp": "环境温度℃",
    "bushing_dielectric_loss": "套管介损tanδ",
    "cooling_system_status": "冷却系统运行状态",
    "cooling_water_flow": "冷却水压力/流量-流量m³/h",
    "cooling_water_pressure": "冷却水压力/流量-压力MPa",
    "core_ground_current": "铁芯接地电流mA",
    "l_oil_min": "油位mm",
    "l_oltc_min": "有载分接开关油室油位mm",
    "load_current": "负载电流A",
    "lr_annual_max": "SF6年泄漏率允许上限MPa/year",
    "max_during_action": "有载分接开关驱动电机电流A",
    "oil_dga_c2h2": "油中乙炔含量(C2H2)μL/L",
    "oil_dga_h2": "油中氢气含量(H2)μL/L",
    "oil_dga_th": "油中总烃含量(TH)μL/L",
    "oil_dissolved_gas_content": "油中溶解气体含量μL/L",
    "oil_temp_top": "油温℃",
    "ol_tap_changer_operations": "有载分接开关动作次数次",
    "sf6_pressure": "SF6气体压力MPa",
    "transformer_protection_status": "本体保护动作状态",
    "winding_temp": "绕组温度℃"
}
