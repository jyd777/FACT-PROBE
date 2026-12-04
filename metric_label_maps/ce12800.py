MODEL_FOLDER = "0058_CE12800"
MYSQL_TABLE = "ce12800"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "IPv6_route_count": "IPv6路由表项数条",
    "card_status": "板卡状态",
    "cpu_utilization": "CPU利用率%",
    "device_temperature": "设备温度℃",
    "fan_status": "风扇状态",
    "ipv6_neighbor_state": "IPv6邻居状态",
    "mcu_switch_status": "主控板切换状态",
    "memory_utilization": "内存利用率%",
    "mpls_lsp_status": "MPLS LSP状态",
    "port_input_error_rate": "端口输入/输出错误率-输入错误率%",
    "port_io_rate": "端口输入/输出流量bps",
    "port_output_error_rate": "端口输入/输出错误率-输出错误率%",
    "port_status": "端口状态",
    "power_status": "电源状态",
    "uptime_current_hour": "设备运行时间小时"
}
