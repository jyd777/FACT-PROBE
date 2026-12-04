MODEL_FOLDER = "0048_PMC-987T1-G"
MYSQL_TABLE = "pmc_987t1_g"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "comm_status": "通信状态",
    "device_internal_temp": "装置温度℃",
    "device_operating_status": "装置运行状态",
    "device_self_check_status": "装置自检状态",
    "device_uptime": "装置运行时间小时",
    "goose_comm_status": "GOOSE通信状态",
    "i0_start": "零序电流A",
    "i_brk_ref": "制动电流A",
    "i_diff_start": "差动电流A",
    "i_oc_start": "过流电流A",
    "protection_function_status": "保护功能投退状态",
    "sv_sampling_status": "SV采样值状态",
    "sv_status": "采样值状态",
    "v_min": "电源电压V"
}
