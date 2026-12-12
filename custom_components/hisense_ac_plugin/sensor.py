"""Platform for Hisense AC sensor integration."""
from __future__ import annotations

import logging
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorEntity,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.const import (
    UnitOfTemperature,
    UnitOfEnergy,
)

from .api import HisenseApiClient
from .capabilities import temperature_value
from .const import (
    DOMAIN,
    StatusKey,
    ATTR_INDOOR_TEMPERATURE,
    ATTR_ENERGY_CONSUMPTION,
)
from .models import DeviceInfo as HisenseDeviceInfo
from .coordinator import HisenseACPluginDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# Define sensor types
SENSOR_TYPES = {
    "voltage": {
        "key": "f_votage",
        "name": "Voltage",
        "icon": "mdi:sine-wave",
        "device_class": SensorDeviceClass.VOLTAGE,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": "V",
        "description": "Reported supply voltage"
    },
    "electrical_value": {
        "key": "f_electricity",
        "name": "Current",
        "icon": "mdi:current-ac",
        "device_class": SensorDeviceClass.CURRENT,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": "mA",
        "description": "Reported electrical current"
    },
    "power_display": {
        "key": "f_power_display",
        "name": "Power",
        "icon": "mdi:flash",
        "device_class": SensorDeviceClass.POWER,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": "W",
        "requires_status": True,
        "description": "Reported electrical power"
    },
    "estimated_power": {
        "key": "f_estimated_power",
        "name": "Estimated Power",
        "icon": "mdi:flash-outline",
        "device_class": SensorDeviceClass.POWER,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": "W",
        "description": "Power estimated from voltage, current and cloud energy"
    },
    "estimated_power_confidence": {
        "key": "f_estimated_power_confidence",
        "name": "Estimated Power Confidence",
        "icon": "mdi:chart-bell-curve-cumulative",
        "device_class": None,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": "%",
        "description": "Confidence based on valid cloud-energy calibration samples"
    },
    "panel_temperature": {
        "key": "t_temp_in",
        "name": "Panel Temperature",
        "description": "Temperature reported by the control panel",
        "icon": "mdi:thermometer",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": UnitOfTemperature.CELSIUS,
    },
    "indoor_temperature": {
        "key": StatusKey.TEMPERATURE,
        "fallback_keys": ("t_temp_in",),
        "name": "Indoor Temperature",
        "icon": "mdi:thermometer",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "state_class": SensorStateClass.MEASUREMENT,
        "unit": UnitOfTemperature.CELSIUS,
        "description": "Current indoor temperature"
    },
    "power_consumption": {
        "key": StatusKey.CONSUMPTION,  # 使用设备特定的键名
        "name": "Power Consumption",
        "icon": "mdi:flash",
        "device_class": SensorDeviceClass.ENERGY,
        "state_class": SensorStateClass.TOTAL_INCREASING,
        "unit": UnitOfEnergy.KILO_WATT_HOUR,
        "description": "Accumulated power consumption"
    },
    "indoor_humidity": {
        "key": StatusKey.FHUMIDITY,  # 使用设备特定的键名
        "name": "Indoor Humidity",
        "icon": "mdi:water-percent",  # 使用湿度相关的图标
        "device_class": SensorDeviceClass.HUMIDITY,  # 使用正确的设备类
        "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
        "unit": "%",  # 使用百分比作为单位
        "description": "Current indoor humidity"  # 更新描述
    },
    # "water_tank_temp": {
    #     "key": StatusKey.WATER_TANK_TEMP,  # 使用设备特定的键名
    #     "name": "Water Tank Temp",  # 水箱温度
    #     "icon": "mdi:thermometer",  # 使用温度相关的图标
    #     "device_class": SensorDeviceClass.TEMPERATURE,  # 使用正确的设备类
    #     "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
    #     "unit": UnitOfTemperature.CELSIUS,  # 使用摄氏度作为单位
    #     "description": "Current water tank temperature"  # 更新描述
    # },
    "in_water_temp": {
        "key": StatusKey.IN_WATER_TEMP,  # 使用设备特定的键名
        "name": "In Water Temp",  # 进水口温度
        "icon": "mdi:thermometer",  # 使用温度相关的图标
        "device_class": SensorDeviceClass.TEMPERATURE,  # 使用正确的设备类
        "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
        "unit": UnitOfTemperature.CELSIUS,  # 使用摄氏度作为单位
        "description": "Current in water temperature"  # 更新描述
    },
    "out_water_temp": {
        "key": StatusKey.OUT_WATER_TEMP,  # 使用设备特定的键名
        "name": "Out Water Temp",  # 出水口温度
        "icon": "mdi:thermometer",  # 使用温度相关的图标
        "device_class": SensorDeviceClass.TEMPERATURE,  # 使用正确的设备类
        "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
        "unit": UnitOfTemperature.CELSIUS,  # 使用摄氏度作为单位
        "description": "Current out water temperature"  # 更新描述
    },
    "f_zone1water_temp1": {
        "key": StatusKey.ZONE1WATER_TEMP1,  # 使用设备特定的键名
        "name": "Zone 1 Actual Temp",  # 温区1实际值
        "icon": "mdi:thermometer",  # 使用温度相关的图标
        "device_class": SensorDeviceClass.TEMPERATURE,  # 使用正确的设备类
        "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
        "unit": UnitOfTemperature.CELSIUS,  # 使用摄氏度作为单位
        "description": "Current out water temperature"  # 更新描述
    },
    "f_zone2water_temp2": {
        "key": StatusKey.ZONE2WATER_TEMP2,  # 使用设备特定的键名
        "name": "Zone 2 Actual Temp",  # 温区2实际值
        "icon": "mdi:thermometer",  # 使用温度相关的图标
        "device_class": SensorDeviceClass.TEMPERATURE,  # 使用正确的设备类
        "state_class": SensorStateClass.MEASUREMENT,  # 使用正确的状态类
        "unit": UnitOfTemperature.CELSIUS,  # 使用摄氏度作为单位
        "description": "Current out water temperature"  # 更新描述
    },
    "f_e_intemp": {
        "key": StatusKey.F_E_INTEMP,
        "name": "Indoor Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_incoiltemp": {
        "key": StatusKey.F_E_INCOILTEMP,
        "name": "Indoor Coil Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inhumidity": {
        "key": StatusKey.F_E_INHUMIDITY,
        "name": "Indoor Humidity Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_infanmotor": {
        "key": StatusKey.F_E_INFANMOTOR,
        "name": "Indoor Fan Motor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_arkgrille": {
        "key": StatusKey.F_E_ARKGRILLE,
        "name": "Cabinet Grill Protection Alert",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_invzero": {
        "key": StatusKey.F_E_INVZERO,
        "name": "Indoor Zero Voltage Detection Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_incom": {
        "key": StatusKey.F_E_INCOM,
        "name": "Indoor-Outdoor Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_indisplay": {
        "key": StatusKey.F_E_INDISPLAY,
        "name": "Indoor Display Board Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inkeys": {
        "key": StatusKey.F_E_INKEYS,
        "name": "Indoor Key Panel Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inwifi": {
        "key": StatusKey.F_E_INWIFI,
        "name": "WiFi Control Board Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inele": {
        "key": StatusKey.F_E_INELE,
        "name": "Indoor Power Board Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_ineeprom": {
        "key": StatusKey.F_E_INEEPROM,
        "name": "Indoor EEPROM Error",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outeeprom": {
        "key": StatusKey.F_E_OUTEEPROM,
        "name": "Outdoor EEPROM Error",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outcoiltemp": {
        "key": StatusKey.F_E_OUTCOILTEMP,
        "name": "Outdoor Coil Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outgastemp": {
        "key": StatusKey.F_E_OUTGASTEMP,
        "name": "Exhaust Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outtemp": {
        "key": StatusKey.F_E_OUTTEMP,
        "name": "Outdoor Ambient Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_push": {
        "key": StatusKey.F_E_PUSH,
        "name": "Push Notification Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_waterfull": {
        "key": StatusKey.F_E_WATERFULL,
        "name": "Tank Full Alert",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_upmachine": {
        "key": StatusKey.F_E_UPMACHINE,
        "name": "Upper Indoor Fan Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_dwmachine": {
        "key": StatusKey.F_E_DWMACHINE,
        "name": "Lower Outdoor Fan Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_filterclean": {
        "key": StatusKey.F_E_FILTERCLEAN,
        "name": "Filter Clean Alert",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_wetsensor": {
        "key": StatusKey.F_E_WETSENSOR,
        "name": "Moisture Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tubetemp": {
        "key": StatusKey.F_E_TUBETEMP,
        "name": "Pipe Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_temp": {
        "key": StatusKey.F_E_TEMP,
        "name": "Room Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_pump": {
        "key": StatusKey.F_E_PUMP,
        "name": "Pump Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_exhaust_hightemp": {
        "key": StatusKey.F_E_EXHAUST_HIGHTEMP,
        "name": "Exhaust Overheating",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_high_pressure": {
        "key": StatusKey.F_E_HIGH_PRESSURE,
        "name": "High Pressure Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_low_pressure": {
        "key": StatusKey.F_E_LOW_PRESSURE,
        "name": "Low Pressure Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_wire_drive": {
        "key": StatusKey.F_E_WIRE_DRIVE,
        "name": "Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_coiltemp": {
        "key": StatusKey.F_E_COILTEMP,
        "name": "Coil Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_env_temp": {
        "key": StatusKey.F_E_ENV_TEMP,
        "name": "Environmental Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_exhaust": {
        "key": StatusKey.F_E_EXHAUST,
        "name": "Exhaust Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inwater": {
        "key": StatusKey.F_E_INWATER,
        "name": "Inlet Water Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_water_tank": {
        "key": StatusKey.F_E_WATER_TANK,
        "name": "Tank Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_return_air": {
        "key": StatusKey.F_E_RETURN_AIR,
        "name": "Return Air Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outwater": {
        "key": StatusKey.F_E_OUTWATER,
        "name": "Outlet Water Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_solar_temperature": {
        "key": StatusKey.F_E_SOLAR_TEMPERATURE,
        "name": "Solar Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_compressor_overload": {
        "key": StatusKey.F_E_COMPRESSOR_OVERLOAD,
        "name": "Compressor Overload",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_excessive_current": {
        "key": StatusKey.F_E_EXCESSIVE_CURRENT,
        "name": "Overcurrent",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_fan_fault": {
        "key": StatusKey.F_E_FAN_FAULT,
        "name": "Fan Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_displaycom_fault": {
        "key": StatusKey.F_E_DISPLAYCOM_FAULT,
        "name": "Display Board Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_upwatertank_fault": {
        "key": StatusKey.F_E_UPWATERTANK_FAULT,
        "name": "Upper Tank Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_downwatertank_fault": {
        "key": StatusKey.F_E_DOWNWATERTANK_FAULT,
        "name": "Lower Tank Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_suctiontemp_fault": {
        "key": StatusKey.F_E_SUCTIONTEMP_FAULT,
        "name": "Suction Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_e2data_fault": {
        "key": StatusKey.F_E_E2DATA_FAULT,
        "name": "EEPROM Data Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_drivecom_fault": {
        "key": StatusKey.F_E_DRIVECOM_FAULT,
        "name": "Drive Board Communication Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_drive_fault": {
        "key": StatusKey.F_E_DRIVE_FAULT,
        "name": "Drive Board Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_returnwatertemp_fault": {
        "key": StatusKey.F_E_RETURNWATERTEMP_FAULT,
        "name": "Return Water Temperature Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_clockchip_fault": {
        "key": StatusKey.F_E_CLOCKCHIP_FAULT,
        "name": "Clock Chip Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_eanode_fault": {
        "key": StatusKey.F_E_EANODE_FAULT,
        "name": "Anode Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_powermodule_fault": {
        "key": StatusKey.F_E_POWERMODULE_FAULT,
        "name": "Power Module Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_fan_fault_tip": {
        "key": StatusKey.F_E_FAN_FAULT_TIP,
        "name": "Outdoor Fan Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_pressuresensor_fault_tip": {
        "key": StatusKey.F_E_PRESSURESENSOR_FAULT_TIP,
        "name": "Pressure Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_solarwater_tip": {
        "key": StatusKey.F_E_TEMPFAULT_SOLARWATER_TIP,
        "name": "Solar Water Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_mixedwater_tip": {
        "key": StatusKey.F_E_TEMPFAULT_MIXEDWATER_TIP,
        "name": "Mixed Water Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_balance_watertank_tip": {
        "key": StatusKey.F_E_TEMPFAULT_BALANCE_WATERTANK_TIP,
        "name": "Balance Tank Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_eheating_outlet_tip": {
        "key": StatusKey.F_E_TEMPFAULT_EHEATING_OUTLET_TIP,
        "name": "Electric Heater Outlet Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_refrigerant_outlet_tip": {
        "key": StatusKey.F_E_TEMPFAULT_REFRIGERANT_OUTLET_TIP,
        "name": "Refrigerant Outlet Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_tempfault_refrigerant_inlet_tip": {
        "key": StatusKey.F_E_TEMPFAULT_REFRIGERANT_INLET_TIP,
        "name": "Refrigerant Inlet Sensor Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_inwaterpump_tip": {
        "key": StatusKey.F_E_INWATERPUMP_TIP,
        "name": "Pump Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    },
    "f_e_outeeprom_tip": {
        "key": StatusKey.F_E_OUTEEPROM_TIP,
        "name": "Outdoor EEPROM Fault",
        "icon": "mdi:alert",
        "device_class": SensorDeviceClass.ENUM,
        "state_class": None,
        "unit": None,
        "description": ""
    }
}

for sensor_info in SENSOR_TYPES.values():
    if sensor_info["device_class"] == SensorDeviceClass.ENUM:
        sensor_info["description"] = sensor_info["name"]

FAULT_SENSOR_TYPES = {
    sensor_type: sensor_info
    for sensor_type, sensor_info in SENSOR_TYPES.items()
    if sensor_type.startswith("f_e_")
}

RETIRED_SENSOR_TYPES = {
    "cooling_qvalue",
    "heating_qvalue",
    "energy_calculation_method",
    "last_connectlife_update",
}
SENSOR_TYPES = {
    sensor_type: sensor_info
    for sensor_type, sensor_info in SENSOR_TYPES.items()
    if sensor_type not in FAULT_SENSOR_TYPES
}

async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Hisense AC sensor platform."""
    coordinator: HisenseACPluginDataUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id]

    try:
        # Get devices from coordinator
        devices = coordinator.data
        _LOGGER.debug("Setting up sensors with coordinator data: %s", devices)

        if not devices:
            _LOGGER.warning("No devices found in coordinator data")
            return

        entity_registry = er.async_get(hass)
        for device in devices.values():
            if not isinstance(device, HisenseDeviceInfo):
                continue
            retired_types = RETIRED_SENSOR_TYPES.copy()
            if (
                device.type_code == "009"
                and device.feature_code == "128"
                and "f_power_display" not in device.status
            ):
                retired_types.add("power_display")
            for sensor_type in retired_types:
                entity_id = entity_registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{device.device_id}_{sensor_type}"
                )
                if entity_id:
                    entity_registry.async_remove(entity_id)

        entities = []
        for device_id, device in devices.items():
            _LOGGER.debug("Processing device for sensors: %s", device.to_dict())
            if isinstance(device, HisenseDeviceInfo) and device.is_devices():
                # Add sensors for each supported feature
                for sensor_type, sensor_info in SENSOR_TYPES.items():
                    # Check if the device supports this attribute
                    parser = coordinator.api_client.parsers.get(device.device_id)
                    if sensor_type == "panel_temperature" and (
                        not device.is_air_conditioner()
                        or temperature_value(device.status.get(StatusKey.TEMPERATURE)) is None
                        or temperature_value(device.status.get("t_temp_in")) is None
                    ):
                        continue
                    sensor_keys = (sensor_info["key"], *sensor_info.get("fallback_keys", ()))
                    if any(device.has_attribute(key, parser) for key in sensor_keys):
                        if sensor_info.get("requires_status") and sensor_info["key"] not in device.status:
                            continue
                        if device.status.get("f_zone2_select") == "0" and sensor_type == "f_zone2water_temp2":
                            continue
                        _LOGGER.info(
                            "Adding  sensor for device    %s: %s",
                            device.feature_code,
                            sensor_info["name"]
                        )
                        static_data = coordinator.api_client.static_data.get(device.device_id)
                        _LOGGER.info("获取到静态数据: %s: %s", device.feature_code, static_data)
                        if static_data is not None:
                            hasHumidity = static_data.get("f_humidity")
                            if sensor_info["key"] == StatusKey.FHUMIDITY and hasHumidity == "0":
                                continue

                        entity = HisenseSensor(
                            coordinator,
                            device,
                            sensor_type,
                            sensor_info
                        )
                        entities.append(entity)
            else:
                _LOGGER.warning(
                    "Skipping unsupported device: %s-%s (%s)",
                    getattr(device, 'type_code', None),
                    getattr(device, 'feature_code', None),
                    getattr(device, 'name', None)
                )

        if not entities:
            _LOGGER.warning("No supported sensors found")
            return

        _LOGGER.info("Adding %d sensor entities", len(entities))
        async_add_entities(entities)

    except Exception as err:
        _LOGGER.error("Failed to set up sensor platform: %s", err)
        raise

class HisenseSensor(CoordinatorEntity, SensorEntity):
    """Representation of a Hisense AC sensor."""

    _attr_has_entity_name = True

    def __init__(
            self,
            coordinator: HisenseACPluginDataUpdateCoordinator,
            device: HisenseDeviceInfo,
            sensor_type: str,
            sensor_info: dict,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device.device_id
        self._sensor_type = sensor_type
        self._sensor_key = sensor_info["key"]
        self._fallback_keys = sensor_info.get("fallback_keys", ())
        self._sensor_info = sensor_info
        self._attr_unique_id = f"{device.device_id}_{sensor_type}"
        self._attr_name = sensor_info["name"]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.device_id)},
            name=device.name,
            manufacturer="Hisense",
            model=f"{device.type_name} ({device.feature_name})",
        )
        self._attr_icon = sensor_info["icon"]
        self._attr_device_class = sensor_info.get("device_class")
        self._attr_state_class = sensor_info.get("state_class")
        self._attr_entity_category = sensor_info.get("entity_category")
        self._attr_native_unit_of_measurement = sensor_info.get("unit")
        self._attr_entity_registry_enabled_default = True

    @property
    def name(self) -> str:
        """动态获取翻译后的名称"""
        hass = self.hass
        translation_key = self._sensor_type  # 使用传感器类型作为键
        current_lang = hass.config.language
        translations = hass.data.get(f"{DOMAIN}.translations", {}).get(current_lang, {})
        translated_name = translations.get(translation_key, self._sensor_info["name"])
        return translated_name

    @property
    def _device(self):
        """Get current device data from coordinator."""
        return self.coordinator.get_device(self._device_id)

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        if not super().available:  # 继承父类的可用性检查（设备在线）
            return False
        if self._sensor_type in {
            "power_consumption", "voltage", "electrical_value", "power_display", "estimated_power",
            "estimated_power_confidence",
        }:
            return True
        if self._sensor_type == "f_zone2water_temp2":
            current_mode = self._device.get_status_value(StatusKey.MODE)
            allowed_modes = {"0", "6"}  # 仅允许制热和制热+制热水模式
            if current_mode not in allowed_modes:
                return False

        return True

    @property
    def native_value(self) -> float | str | None:
        """Return the sensor value."""
        if not self._device:
            return None
        value = self._device.get_status_value(self._sensor_key)
        if self._sensor_type in {"indoor_temperature", "panel_temperature"}:
            value = temperature_value(value)
        if value is None:
            for fallback_key in self._fallback_keys:
                value = temperature_value(self._device.get_status_value(fallback_key))
                if value is not None:
                    break
        if value is None:
            return None
            
        try:
            # Convert to float for numeric sensors
            if self._attr_device_class in [
                SensorDeviceClass.TEMPERATURE,
                SensorDeviceClass.ENERGY,
                SensorDeviceClass.VOLTAGE,
                SensorDeviceClass.CURRENT,
                SensorDeviceClass.POWER,
                SensorDeviceClass.HUMIDITY,
            ]:
                return float(value)
            return value
        except (ValueError, TypeError):
            _LOGGER.warning(
                "Could not convert %s value '%s' to float",
                self._attr_name,
                value
            )
            return None

    @property
    def extra_state_attributes(self) -> dict[str, float | int] | None:
        """Expose the factor used for the estimated-power calculation."""
        if self._sensor_type != "estimated_power":
            return None
        factor = self._device.get_status_value("f_estimated_power_factor")
        if factor is None:
            return None
        return {
            "power_factor": factor,
            "calibration_samples": self._device.get_status_value("f_estimated_power_samples", 0),
        }
