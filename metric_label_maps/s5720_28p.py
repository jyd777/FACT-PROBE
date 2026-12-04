MODEL_FOLDER = "0050_S5720-28P"
MYSQL_TABLE = "s5720_28p"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "cpu_util": "CPU利用率%",
    "device_status": "设备运行状态",
    "device_temp": "设备温度℃",
    "fan_status": "风扇状态",
    "mem_util": "内存利用率%",
    "optic_module_status": "光模块状态",
    "optic_module_temp": "光模块温度℃",
    "optic_rx_power": "光模块接收光功率dBm",
    "optic_tx_power": "光模块发送光功率dBm",
    "poe_power": "PoE端口功率W",
    "poe_status": "PoE供电状态",
    "port_error_rate": "端口错包率%",
    "port_in_traffic": "端口入向流量Mbps",
    "port_out_traffic": "端口出向流量Mbps",
    "port_status": "端口状态",
    "power_status": "电源状态"
}
