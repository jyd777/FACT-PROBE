MODEL_FOLDER = "0024_ODFPS-334000_500"
MYSQL_TABLE = "odfps_334000_500"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bushing_dielectric_loss": "套管介损%",
    "common_winding_current": "公共绕组电流A",
    "cooling_status": "冷却系统运行状态",
    "cooling_water_flow": "冷却水压力/流量-流量m³/h",
    "cooling_water_pressure": "冷却水压力/流量-压力MPa",
    "core_ground_current": "铁芯接地电流mA",
    "oil_dissolved_gas_content": "油中溶解气体含量μL/L",
    "oil_level": "油位m",
    "oltc_oil_chamber_level": "有载分接开关油室油位m",
    "oltc_operation_count": "有载分接开关动作次数次",
    "third_winding_current_temp": "第三绕组电流/温度A",
    "top_oil_temp": "顶层油温℃",
    "winding_hotspot_temp": "绕组热点温度℃"
}
