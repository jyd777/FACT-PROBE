MODEL_FOLDER = "0057_NE40E"
MYSQL_TABLE = "ne40e"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "bgp_as_path_length": "BGP协议特定状态-AS_PATH长度",
    "bgp_community_attr_abnormal": "BGP协议特定状态-社区属性异常",
    "bgp_update_count": "BGP路由更新消息计数次",
    "cpu_utilization": "CPU利用率%",
    "device_temperature": "设备温度℃",
    "dual_active_redundancy_sync_delay": "主备/双主冗余状态同步时延-双主冗余ms",
    "dual_master_load_a": "双主负载A（综合负载）%",
    "dual_master_load_b": "双主负载B（综合负载）%",
    "fan_status": "风扇状态",
    "high_speed_if_100ge_in_error_rate": "高速接口（40GE/100GE）流量与误码-100GE接口入向误码率",
    "high_speed_if_100ge_in_traffic": "高速接口（40GE/100GE）流量与误码-100GE接口入向流量bps",
    "high_speed_if_100ge_out_error_rate": "高速接口（40GE/100GE）流量与误码-100GE接口出向误码率",
    "high_speed_if_100ge_out_traffic": "高速接口（40GE/100GE）流量与误码-100GE接口出向流量bps",
    "high_speed_if_40ge_in_error_rate": "高速接口（40GE/100GE）流量与误码-40GE接口入向误码率",
    "high_speed_if_40ge_in_traffic": "高速接口（40GE/100GE）流量与误码-40GE接口入向流量bps",
    "high_speed_if_40ge_out_error_rate": "高速接口（40GE/100GE）流量与误码-40GE接口出向误码率",
    "high_speed_if_40ge_out_traffic": "高速接口（40GE/100GE）流量与误码-40GE接口出向流量bps",
    "interface_error_rate": "接口误码率",
    "interface_in_out_traffic": "接口输入/输出流量bps",
    "interface_status": "接口状态",
    "key_neighbor_status_a": "关键邻居状态A",
    "key_neighbor_status_b": "关键邻居状态B",
    "memory_utilization": "内存利用率%",
    "power_status": "电源状态",
    "redundancy_sync_delay": "主备/双主冗余状态同步时延-主备冗余ms",
    "routing_protocol_neighbor_state": "路由协议邻居状态",
    "routing_table_size": "路由表规模条",
    "syslog_level_count": "系统日志级别与数量条"
}
