MODEL_FOLDER = "0041_YJLW03-64_110-1×800"
MYSQL_TABLE = "yjlw03_64_110_1x800"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "cable_trench_temp": "电缆沟/隧道环境温度-电缆沟敷设°C",
    "conductor_temp": "导体温度°C",
    "h_env_tunnel": "电缆沟/隧道环境湿度%RH",
    "h_soil": "直埋段土壤湿度%",
    "i_ground": "接地电流A",
    "i_load": "载流量A",
    "operating_status": "运行状态",
    "pd_alarm": "局部放电量pC",
    "r_insulation": "绝缘电阻MΩ",
    "sag_design": "架空段弧垂m",
    "sheath_temp": "护套温度°C",
    "soil_temp_buried": "直埋段土壤温度°C",
    "tunnel_ambient_temp": "电缆沟/隧道环境温度-隧道敷设°C",
    "vibration_amp": "架空段振动监测mm",
    "water_level": "电缆沟/隧道水位m"
}
