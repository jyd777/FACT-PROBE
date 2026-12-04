MODEL_FOLDER = "0040_KYN61-40.5"
MYSQL_TABLE = "kyn61_40_5"

METRIC_LABEL_BY_FIELD: dict[str, str] = {
    "any_phase": "母线电压kV",
    "breaker_status": "断路器分合闸状态",
    "cabinet_humidity": "柜内湿度%RH",
    "comm_status": "保护装置通信状态",
    "energy_status": "断路器储能状态",
    "ground_switch_status": "接地开关状态",
    "i_actual": "主回路电流A",
    "main_circuit_temp": "主回路温度°C",
    "partial_discharge_level": "局部放电水平pC",
    "permanent_magnet_coil_current": "永磁机构线圈电流/电压-线圈电流A",
    "permanent_magnet_coil_voltage": "永磁机构线圈电流/电压-线圈电压V",
    "spring_mechanism_motor_current": "弹簧机构电机电流/运行时间-电机电流A",
    "spring_mechanism_motor_runtime": "弹簧机构电机电流/运行时间-运行时间s"
}
