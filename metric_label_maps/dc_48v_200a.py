MODEL_FOLDER = "0076_-48V_200A"
MYSQL_TABLE = "dc_48v_200a"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "cabinet_module_temp": "机柜/模块温度℃",
    "comm_status": "通信状态",
    "device_operating_status": "设备运行状态",
    "fan_status": "风扇转速/状态",
    "i_out": "输出电流A",
    "v_in": "输入电压V",
    "v_out": "输出电压V"
}
