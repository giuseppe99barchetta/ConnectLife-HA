from __future__ import annotations

import asyncio
import json
import re
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import custom_components.hisense_ac_plugin as integration_module
from custom_components.hisense_ac_plugin import async_unload_entry
from custom_components.hisense_ac_plugin.const import DOMAIN, StatusKey
from custom_components.hisense_ac_plugin.climate import (
    HisenseClimate,
    async_setup_entry as setup_climate,
)
from custom_components.hisense_ac_plugin import climate as climate_module
from custom_components.hisense_ac_plugin.api import HisenseApiClient, _safe_vendor_error
from custom_components.hisense_ac_plugin.devices import BaseBeanParser
from homeassistant.components.climate import ClimateEntityFeature, HVACMode
from homeassistant.components.climate.const import SWING_BOTH, SWING_HORIZONTAL, SWING_OFF, SWING_VERTICAL
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from custom_components.hisense_ac_plugin.config_flow import HisenseOptionsFlowHandler
from custom_components.hisense_ac_plugin.coordinator import (
    HisenseACPluginDataUpdateCoordinator,
)
from custom_components.hisense_ac_plugin import humidifier as humidifier_module
from custom_components.hisense_ac_plugin.models import DeviceInfo
from custom_components.hisense_ac_plugin import number as number_module
from custom_components.hisense_ac_plugin import sensor as sensor_module
from custom_components.hisense_ac_plugin.number import async_setup_entry as setup_number
from custom_components.hisense_ac_plugin.select import async_setup_entry as setup_select
from custom_components.hisense_ac_plugin.button import HisenseButton, async_setup_entry as setup_button
from custom_components.hisense_ac_plugin.binary_sensor import async_setup_entry as setup_binary_sensors
from custom_components.hisense_ac_plugin.humidifier import async_setup_entry as setup_humidifier
from custom_components.hisense_ac_plugin.switch import async_setup_entry as setup_switches
from custom_components.hisense_ac_plugin.switch import HisenseSwitch
from custom_components.hisense_ac_plugin import water_heater as water_heater_module
from custom_components.hisense_ac_plugin.water_heater import (
    HisenseWaterHeater,
    STATE_DUAL_MODE,
    async_setup_entry as setup_water_heater,
)
from custom_components.hisense_ac_plugin.websocket import HisenseWebSocket

MISSING = object()


def test_vendor_error_diagnostics_keeps_codes_and_masks_credentials():
    assert _safe_vendor_error(10041) == "10041"
    assert _safe_vendor_error("Device temporarily unavailable") == "Device temporarily unavailable"
    assert _safe_vendor_error("accessToken=secret-token-value") == "[redacted]"
    assert _safe_vendor_error("puid: abcdef1234567890abcdef1234567890") == "puid: [redacted]"
    assert _safe_vendor_error({"token": "secret"}) is None


def test_rejected_climate_off_raises_and_discards_optimistic_mode():
    climate = _build_climate_with_parser()
    writes = []
    climate.async_write_ha_state = lambda: writes.append(climate.hvac_mode)
    climate.coordinator.async_control_device = AsyncMock(
        side_effect=RuntimeError("Device is not reported status error")
    )
    assert climate.hvac_mode == HVACMode.COOL
    with pytest.raises(RuntimeError, match="Device is not reported status"):
        asyncio.run(climate.async_set_hvac_mode(HVACMode.OFF))

    assert HVACMode.OFF not in writes
    assert climate._last_command_time == 0
    assert climate.hvac_mode == HVACMode.COOL


def test_rejected_climate_temperature_raises_instead_of_reporting_success():
    climate = _build_climate_with_parser()
    climate.async_write_ha_state = lambda: None
    climate.coordinator.async_control_device = AsyncMock(side_effect=RuntimeError("cloud rejected"))

    with pytest.raises(RuntimeError, match="cloud rejected"):
        asyncio.run(climate.async_set_temperature(temperature=25))

    assert climate._last_command_time == 0


def test_online_climate_without_reported_power_is_unavailable():
    climate = _build_climate_with_parser()
    device = climate._device
    assert climate.available is True
    device.status = {}
    assert climate.available is False
    assert climate.hvac_mode == HVACMode.OFF  # unknown physical mode, not proof of OFF


def test_climate_modes_recover_when_cloud_capabilities_return():
    climate = _build_climate_with_parser(parser_attrs={})
    assert climate._attr_hvac_modes == [HVACMode.OFF]

    device = climate._device
    climate.coordinator.api_client.parsers[device.device_id] = SimpleNamespace(attributes={
        StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷"}),
    })
    climate.wait_time = 10**12  # no base coordinator listener needed for this unit test
    climate._handle_coordinator_update()

    assert HVACMode.FAN_ONLY in climate._attr_hvac_modes
    assert HVACMode.HEAT in climate._attr_hvac_modes
    assert HVACMode.COOL in climate._attr_hvac_modes


def test_device_fetch_wraps_cloud_failure_without_losing_cause():
    client = object.__new__(HisenseApiClient)

    async def unavailable_cloud(*args, **kwargs):
        raise RuntimeError("cloud HTTP 504")

    client._api_request = unavailable_cloud

    async def check_failure():
        try:
            await client.async_get_devices()
        except UpdateFailed as err:
            assert "cloud HTTP 504" in str(err)
            assert isinstance(err.__cause__, RuntimeError)
        else:
            raise AssertionError("Expected a coordinator update failure")

    asyncio.run(check_failure())


def test_coordinator_setup_propagates_transient_cloud_failure():
    api_client = SimpleNamespace(
        async_load_power_estimates=AsyncMock(),
        async_get_devices=AsyncMock(side_effect=UpdateFailed("cloud HTTP 504")),
    )
    coordinator = HisenseACPluginDataUpdateCoordinator(
        DummyHass(), api_client, SimpleNamespace()
    )

    with pytest.raises(UpdateFailed, match="cloud HTTP 504"):
        asyncio.run(coordinator.async_setup())


def test_entry_setup_raises_not_ready_on_transient_cloud_failure(monkeypatch):
    cleanup_calls = []

    class FailingCoordinator:
        def __init__(self, hass, client, entry):
            self.client = client

        async def async_setup(self):
            raise UpdateFailed("cloud HTTP 504")

        async def async_unload(self):
            await self.client.async_cleanup()
            cleanup_calls.append("unload")

    monkeypatch.setattr(
        integration_module, "HisenseACPluginDataUpdateCoordinator", FailingCoordinator
    )
    hass = DummyHass()
    hass.data[DOMAIN] = {}
    entry = SimpleNamespace(entry_id="entry-1", title="Hisense", data={"token": {}})

    with pytest.raises(ConfigEntryNotReady, match="cloud HTTP 504"):
        asyncio.run(integration_module.async_setup_entry(hass, entry))

    assert entry.entry_id not in hass.data[DOMAIN]
    assert cleanup_calls == ["unload"]


class DummyLoop:
    def call_soon_threadsafe(self, callback, *args):
        callback(*args)

    def call_soon(self, callback, *args):
        callback(*args)


class DummyHass:
    def __init__(self):
        self.loop = DummyLoop()
        self.helpers = SimpleNamespace(
            dispatcher=SimpleNamespace(async_dispatcher_send=lambda *args, **kwargs: None)
        )
        self.config = SimpleNamespace(language="en", time_zone="UTC")
        self.data = {
            f"{DOMAIN}.translations": {
                "en": {
                    "STATE_OFF": "Off",
                    "STATE_AUTO": "Auto",
                    "STATE_ELECTRIC": "Electric heating",
                    "STATE_DUAL_MODE": "Dual Mode",
                    "STATE_DUAL_MODE_": "Boost",
                    "STATE_DUAL_1": "Fast",
                    "STATE_DUAL_1_": "Boost 1",
                    "eco_mode": "Eco",
                }
            }
        }

def build_device(
    *,
    device_id="dev1",
    puid="puid-1",
    type_code="016",
    feature_code="500",
    offline_state=1,
    status=None,
):
    data = {
        "deviceId": device_id,
        "puid": puid,
        "deviceNickName": "Device",
        "deviceFeatureCode": feature_code,
        "deviceFeatureName": "Feature",
        "deviceTypeCode": type_code,
        "deviceTypeName": "Type",
        "statusList": status or {StatusKey.POWER: "1"},
    }
    if offline_state is not MISSING:
        data["offlineState"] = offline_state
    return DeviceInfo(data)


def test_websocket_wifi_status_marks_offline_state_one_as_online():
    hass = DummyHass()
    coordinator = HisenseACPluginDataUpdateCoordinator(
        hass,
        api_client=SimpleNamespace(),
        config_entry=SimpleNamespace(),
    )
    coordinator._set_devices({"dev1": build_device(offline_state=1)})

    coordinator._handle_ws_message(
        {
            "msgTypeCode": "status_wifistatus",
            "content": json.dumps({"puid": "puid-1", "onlinestats": 1}),
        }
    )

    assert coordinator._devices["dev1"].offline_state == 1
    assert coordinator._devices["dev1"].is_online is True
    assert coordinator.get_device("puid-1") is coordinator._devices["dev1"]


def test_websocket_status_recalculates_estimated_power():
    hass = DummyHass()
    api_client = object.__new__(HisenseApiClient)
    api_client._power_estimates = {}
    api_client._power_estimates_store = SimpleNamespace(async_delay_save=lambda *args: None)
    coordinator = HisenseACPluginDataUpdateCoordinator(
        hass,
        api_client=api_client,
        config_entry=SimpleNamespace(),
    )
    coordinator._set_devices(
        {"dev1": build_device(status={"f_votage": "230", "f_electricity": "0"})}
    )

    coordinator._handle_ws_message(
        {
            "msgTypeCode": "status_devicestatus",
            "content": json.dumps(
                {"puid": "puid-1", "properties": {"f_electricity": "1520"}}
            ),
        }
    )

    assert coordinator._devices["dev1"].status["f_estimated_power"] == 332
    assert "f_last_connectlife_update" not in coordinator._devices["dev1"].status


def test_water_heater_uses_normalized_mode_for_temperature_range():
    hass = DummyHass()
    device = build_device(
        status={
            StatusKey.POWER: "1",
            StatusKey.MODE: "10",
            StatusKey.WATER_TANK_TEMP: "42",
            StatusKey.TARGET_TEMP: "55",
        }
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.MODE: SimpleNamespace(
                value_map={"10": "双能热水模式"},
            )
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        api_client=SimpleNamespace(parsers={device.device_id: parser}),
        get_device=lambda _device_id: device,
        async_control_device=None,
    )

    heater = HisenseWaterHeater(coordinator, device)

    assert heater.current_mode == STATE_DUAL_MODE
    assert heater._attr_min_temp == 15
    assert heater._attr_max_temp == 65
    assert heater.current_operation == "Boost"
    assert heater.current_mode == STATE_DUAL_MODE


def test_switch_setup_skips_missing_parser_without_crashing():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(type_code="007", feature_code="299")
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={}, static_data={}),
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    async def run_test():
        await setup_switches(hass, entry, added.extend)

    asyncio.run(run_test())

    assert added == []


def test_rapid_mode_switch_for_009_128_is_created_and_available():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.MODE: "0",
            StatusKey.RAPID: "0",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.FAN_SPEED: "9",
        },
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.RAPID: SimpleNamespace(),
            StatusKey.MODE: SimpleNamespace(),
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}, static_data={}),
        get_device=lambda _device_id: device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    async def run_test():
        await setup_switches(hass, entry, added.extend)

    asyncio.run(run_test())

    rapid_entities = [entity for entity in added if getattr(entity, "_switch_type", None) == "rapid_mode"]
    assert len(rapid_entities) == 1
    assert rapid_entities[0].available is True


def test_rapid_mode_switch_for_009_128_is_skipped_without_t_super():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.MODE: "0",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.FAN_SPEED: "9",
        },
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.MODE: SimpleNamespace(),
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}, static_data={}),
        get_device=lambda _device_id: device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    async def run_test():
        await setup_switches(hass, entry, added.extend)

    asyncio.run(run_test())

    rapid_entities = [entity for entity in added if getattr(entity, "_switch_type", None) == "rapid_mode"]
    assert rapid_entities == []


def test_009_128_exposes_discovered_controls_and_measurements():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.ECO: "1",
            StatusKey.T_TEMP_TYPE: "0",
            "t_sleep": "0",
            "t_device_info": "0",
            "f_votage": "228",
            "f_electricity": "2310",
            "f_e_intemp": "0",
        },
    )
    parser = SimpleNamespace(
        attributes={
            key: SimpleNamespace()
            for key in device.status | {"f_power_display": "0"}
        }
    )
    commands = []

    async def async_control_device(**kwargs):
        commands.append(kwargs)

    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}, static_data={}),
        get_device=lambda _device_id: device,
        async_control_device=async_control_device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    switches, numbers, selects, buttons, sensors, faults = [], [], [], [], [], []

    async def run_test():
        await setup_switches(hass, entry, switches.extend)
        await setup_number(hass, entry, numbers.extend)
        await setup_select(hass, entry, selects.extend)
        await setup_button(hass, entry, buttons.extend)
        for button in buttons:
            await button.async_press()
        await setup_binary_sensors(hass, entry, faults.extend)
        await sensor_module.async_setup_entry(hass, entry, sensors.extend)

    asyncio.run(run_test())

    assert {entity._switch_type for entity in switches} == {"eco_mode", "fahrenheit_display"}
    assert numbers == []
    assert {entity._attr_name for entity in selects} == {"Sleep Level", "Temperature Unit"}
    sleep_select = next(entity for entity in selects if entity._key == "t_sleep")
    assert sleep_select._attr_options == ["Off", "General", "Elderly", "Teenagers", "Children"]
    # Without a writable t_dimmer capability, display buttons were spurious.
    assert {entity._button_type for entity in buttons} == {"refresh"}
    assert {
        entity._button_type: entity._properties for entity in buttons
    } == {
        "refresh": {"t_device_info": "1"},
    }
    assert {tuple(command["properties"].items())[0] for command in commands} == {
        ("t_device_info", "1"),
    }
    assert len(faults) == 2
    electrical_data = next(entity for entity in faults if entity._attr_name == "Electrical Data Available")
    fault = next(entity for entity in faults if entity._attr_name != "Electrical Data Available")
    assert electrical_data.is_on is True
    assert fault.is_on is False
    device.status["f_e_intemp"] = "1"
    assert fault.is_on is True
    device.status["f_e_intemp"] = "0"
    assert fault.is_on is False
    assert {entity._sensor_type for entity in sensors} == {
        "voltage", "electrical_value",
    }
    current = next(entity for entity in sensors if entity._sensor_type == "electrical_value")
    assert current._attr_name == "Current"
    assert current._attr_native_unit_of_measurement == "mA"
    assert current.native_value == 2310.0


def test_refresh_button_unavailable_when_vendor_omits_device_status():
    device = build_device(type_code="009", feature_code="128", status={StatusKey.POWER: "0"})
    coordinator = SimpleNamespace(hass=DummyHass(), get_device=lambda _device_id: device)
    button = HisenseButton(coordinator, device, "refresh")
    assert button.available is True
    device.status = {}
    assert button.available is False


def test_display_buttons_require_writable_cloud_dimmer():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="test-dimmer")
    device = build_device(type_code="009", feature_code="128", status={StatusKey.POWER: "0"})
    parser = SimpleNamespace(attributes={
        "t_dimmer": SimpleNamespace(read_write="RW"),
    })
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}),
        get_device=lambda _id: device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    buttons = []
    asyncio.run(setup_button(hass, entry, buttons.extend))
    assert {button._button_type for button in buttons} == {"display_on", "display_off"}


def test_property_list_is_cached_per_model():
    client = object.__new__(HisenseApiClient)
    client._property_lists = {}
    client._empty_property_list_checked_at = {}
    calls = []

    async def get_property_list(device_type, feature_code):
        calls.append((device_type, feature_code))
        return {"status": [{"propertyKey": "t_power"}]}

    client.async_get_property_list = get_property_list

    async def run_test():
        first = await client._async_get_cached_property_list("009", "128")
        second = await client._async_get_cached_property_list("009", "128")
        return first, second

    first, second = asyncio.run(run_test())

    assert first == second == [{"propertyKey": "t_power"}]
    assert calls == [("009", "128")]


def test_empty_property_list_is_not_cached_forever(monkeypatch):
    client = object.__new__(HisenseApiClient)
    client._property_lists = {}
    client._empty_property_list_checked_at = {}
    calls = []
    clock = [100]
    monkeypatch.setattr(
        "custom_components.hisense_ac_plugin.api.time",
        SimpleNamespace(monotonic=lambda: clock[0]),
    )

    async def fetch(_type, _feature):
        calls.append(1)
        return {"status": []} if len(calls) == 1 else {"status": [{"propertyKey": "t_work_mode"}]}

    client.async_get_property_list = fetch

    async def check():
        assert await client._async_get_cached_property_list("009", "128") == []
        clock[0] = 161
        assert await client._async_get_cached_property_list("009", "128") == [{"propertyKey": "t_work_mode"}]
        assert await client._async_get_cached_property_list("009", "128") == [{"propertyKey": "t_work_mode"}]

    asyncio.run(check())
    assert len(calls) == 2


def test_estimated_power_is_calibrated_from_cloud_energy():
    client = object.__new__(HisenseApiClient)
    client._power_estimates = {}
    saved = []
    client._power_estimates_store = SimpleNamespace(
        async_delay_save=lambda data_func, delay: saved.append(data_func())
    )
    device = build_device(
        status={
            "f_votage": "230",
            "f_electricity": "1000",
            "f_power_consumption": "1.000",
        }
    )

    client.update_estimated_power(device)
    assert device.status["f_estimated_power"] == 218
    assert device.status["f_estimated_power_confidence"] == 0

    client._power_estimates[device.puid].update(
        time=time.monotonic() - 3600,
        apparent_power=230,
        apparent_energy=0,
        energy_kwh=1.000,
    )
    device.status["f_power_consumption"] = "1.184"
    client.update_estimated_power(device)

    assert 0.8 < device.status["f_estimated_power_factor"] < 0.95
    assert device.status["f_estimated_power"] < 218
    assert device.status["f_estimated_power_confidence"] == 8
    assert saved[-1][device.puid]["calibration_samples"] == 1

    device.status.pop("f_electricity")
    client.update_estimated_power(device)
    assert "f_estimated_power" not in device.status


def test_power_calibration_is_restored():
    client = object.__new__(HisenseApiClient)
    client._power_estimates = {}

    class Store:
        async def async_load(self):
            return {"device-1": {"power_factor": 0.82, "calibration_samples": 5}}

    client._power_estimates_store = Store()

    asyncio.run(client.async_load_power_estimates())

    assert client._power_estimates["device-1"] == {
        "power_factor": 0.82,
        "apparent_energy": 0.0,
        "calibration_samples": 5,
    }


def test_async_unload_entry_calls_coordinator_cleanup():
    hass = DummyHass()
    cleanup_calls = []
    entry = SimpleNamespace(entry_id="entry-1")

    class ConfigEntriesManager:
        async def async_unload_platforms(self, config_entry, platforms):
            return True

    class Coordinator:
        async def async_unload(self):
            cleanup_calls.append("cleanup")

    hass.config_entries = ConfigEntriesManager()
    hass.data[DOMAIN] = {entry.entry_id: Coordinator()}

    result = asyncio.run(async_unload_entry(hass, entry))

    assert result is True
    assert cleanup_calls == ["cleanup"]
    assert entry.entry_id not in hass.data[DOMAIN]


def test_options_flow_uses_private_config_entry_storage():
    entry = SimpleNamespace(entry_id="entry-1", data={})
    flow = HisenseOptionsFlowHandler(entry)
    assert flow._config_entry is entry


def test_switch_scheduled_update_does_not_await_none():
    switch = HisenseSwitch.__new__(HisenseSwitch)
    switch._last_action_time = time.time()
    switch._debounce_delay = 10
    calls = []
    switch.async_schedule_update_ha_state = lambda force: calls.append(force)

    asyncio.run(HisenseSwitch._async_schedule_update(switch))

    assert calls == [True]


def test_climate_setup_accepts_split_ac_family_009_128():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "0",
            StatusKey.T_TEMP_TYPE: "0",
        },
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={}, static_data={}),
        async_config_entry_first_refresh=_async_noop,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    async def run_test():
        await setup_climate(hass, entry, added.extend)

    asyncio.run(run_test())

    assert device.is_air_conditioner() is True
    assert len(added) == 1
    assert isinstance(added[0], HisenseClimate)


def test_climate_009_128_available_when_offline_state_one_int():
    climate = _build_climate_device_for_availability(1)
    assert climate.available is True


def test_climate_009_128_available_when_offline_state_one_str():
    climate = _build_climate_device_for_availability("1")
    assert climate.available is True


def test_climate_009_128_available_when_offline_state_missing_but_status_present():
    climate = _build_climate_device_for_availability(MISSING)
    assert climate.available is True


def test_sensor_metadata_uses_english_fallback_strings():
    for sensor_type, sensor_info in sensor_module.SENSOR_TYPES.items():
        assert not _contains_chinese(sensor_info["name"]), sensor_type
        assert not _contains_chinese(sensor_info["description"]), sensor_type


def test_environment_sensors_remain_available_in_dry_mode_and_without_static_flag(monkeypatch):
    monkeypatch.setattr(
        sensor_module.CoordinatorEntity,
        "available",
        property(lambda self: True),
        raising=False,
    )
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.MODE: "3",
            StatusKey.TEMPERATURE: "22.5",
            StatusKey.FHUMIDITY: "67",
        },
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.MODE: SimpleNamespace(),
            StatusKey.TEMPERATURE: SimpleNamespace(),
            StatusKey.FHUMIDITY: SimpleNamespace(),
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}, static_data={device.device_id: {}}),
        get_device=lambda _device_id: device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    asyncio.run(sensor_module.async_setup_entry(hass, entry, added.extend))

    environment = {
        entity._sensor_type: entity
        for entity in added
        if entity._sensor_type in {"indoor_temperature", "indoor_humidity"}
    }
    assert set(environment) == {"indoor_temperature", "indoor_humidity"}
    assert environment["indoor_temperature"].available is True
    assert environment["indoor_temperature"].native_value == 22.5
    assert environment["indoor_humidity"].available is True
    assert environment["indoor_humidity"].native_value == 67.0


def test_indoor_temperature_sensor_and_climate_accept_legacy_t_temp_in_alias(monkeypatch):
    monkeypatch.setattr(
        sensor_module.CoordinatorEntity,
        "available",
        property(lambda self: True),
        raising=False,
    )
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="199",
        status={
            StatusKey.POWER: "0",
            StatusKey.MODE: "3",
            "t_temp_in": "21.0",
        },
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.MODE: SimpleNamespace(value_map={"3": "除湿"}),
            "t_temp_in": SimpleNamespace(),
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={device.device_id: parser}, static_data={}),
        get_device=lambda _device_id: device,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    asyncio.run(sensor_module.async_setup_entry(hass, entry, added.extend))

    temperature = next(entity for entity in added if entity._sensor_type == "indoor_temperature")
    assert temperature.available is True
    assert temperature.native_value == 21.0

    climate = HisenseClimate(coordinator, device)
    assert climate.current_temperature == 21.0


def test_switch_metadata_uses_english_fallback_strings_for_dehumidifier_fan_speed():
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="007",
        feature_code="299",
        status={
            StatusKey.POWER: "1",
            StatusKey.FAN_SPEED: "2",
        },
    )
    parser = SimpleNamespace(
        attributes={
            StatusKey.FAN_SPEED: SimpleNamespace(
                key=StatusKey.FAN_SPEED,
                value_map={"0": "低风", "1": "高风", "2": "自动", "3": "中风"},
            )
        }
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(
            parsers={device.device_id: parser},
            static_data={
                device.device_id: {
                    "Wind_speed_gear_selection_auto": "1",
                    "Wind_speed_gear_selection_middle": "1",
                    "Wind_speed_gear_selection_high": "1",
                    "Wind_speed_gear_selection_low": "1",
                }
            },
        ),
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []

    async def run_test():
        await setup_switches(hass, entry, added.extend)

    asyncio.run(run_test())

    fan_speed_entities = [
        entity for entity in added if getattr(entity, "_switch_type", "").startswith("fan_speed_")
    ]

    assert fan_speed_entities
    for entity in fan_speed_entities:
        assert not _contains_chinese(entity._switch_info["name"]), entity._switch_type
        assert not _contains_chinese(entity._switch_info["description"]), entity._switch_type


def test_climate_009_128_target_temp_uses_t_temp_key():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
        }
    )
    assert climate.target_temperature == 25.0


def test_climate_009_128_missing_temp_range_logs_debug_not_warning():
    warnings = []
    debug_messages = []
    original_warning = climate_module._LOGGER.warning
    original_debug = climate_module._LOGGER.debug
    climate_module._LOGGER.warning = lambda message, *args, **kwargs: warnings.append(
        message % args if args else message
    )
    climate_module._LOGGER.debug = lambda message, *args, **kwargs: debug_messages.append(
        message % args if args else message
    )
    try:
        _build_climate_with_parser(
            parser_attrs={
                StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷", "3": "除湿", "4": "自动"}),
                StatusKey.FAN_SPEED: SimpleNamespace(value_map={"0": "自动", "6": "中低", "7": "中", "8": "中高", "9": "高"}),
                StatusKey.SWING: SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
            }
        )
    finally:
        climate_module._LOGGER.warning = original_warning
        climate_module._LOGGER.debug = original_debug

    assert all("Target temperature attribute or value range not found" not in message for message in warnings)
    assert any("Target temperature attribute or value range not found" in message for message in debug_messages)


def test_climate_009_128_mode_zero_maps_to_fan_only():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "0",
            StatusKey.T_TEMP_TYPE: "0",
        }
    )
    assert climate.hvac_mode == HVACMode.FAN_ONLY


def test_climate_009_128_fan_speed_fallback_and_english_modes():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
            "t_fan_speed_s": "9",
        }
    )
    assert climate.fan_mode == "high"
    assert "ultra_low" in climate.fan_modes
    assert "ultra_high" in climate.fan_modes


def test_climate_009_128_vertical_swing_only():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
            StatusKey.SWING: "1",
        },
        parser_attrs={
            StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷", "3": "除湿", "4": "自动"}),
            StatusKey.TARGET_TEMP: SimpleNamespace(value_range="16~32,61~90"),
            StatusKey.FAN_SPEED: SimpleNamespace(value_map={"0": "自动", "6": "中低", "7": "中", "8": "中高", "9": "高"}),
            StatusKey.SWING: SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
        },
        static_data={
            "Upper_and_lower_damper_control": "1",
            "Left_and_right_damper_control": "0",
        },
    )
    assert climate.swing_mode == SWING_VERTICAL
    assert climate._attr_swing_modes == [SWING_OFF, SWING_VERTICAL]


def test_climate_009_128_supports_horizontal_and_both_swing_when_lr_key_present():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
            StatusKey.SWING: "1",
            "t_left_right": "1",
        },
        parser_attrs={
            StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷", "3": "除湿", "4": "自动"}),
            StatusKey.TARGET_TEMP: SimpleNamespace(value_range="16~32,61~90"),
            StatusKey.FAN_SPEED: SimpleNamespace(value_map={"0": "自动", "6": "中低", "7": "中", "8": "中高", "9": "高"}),
            StatusKey.SWING: SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
            "t_left_right": SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
        },
        static_data={
            "Upper_and_lower_damper_control": "1",
            "Left_and_right_damper_control": "1",
        },
    )
    assert climate.swing_mode == SWING_BOTH
    assert climate._attr_swing_modes == [SWING_OFF, SWING_VERTICAL, SWING_HORIZONTAL, SWING_BOTH]


def test_climate_009_128_supports_horizontal_alias_key_when_exposed():
    climate = _build_climate_with_parser(
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
            StatusKey.SWING: "0",
            "t_lr": "1",
        },
        parser_attrs={
            StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷", "3": "除湿", "4": "自动"}),
            StatusKey.TARGET_TEMP: SimpleNamespace(value_range="16~32,61~90"),
            StatusKey.FAN_SPEED: SimpleNamespace(value_map={"0": "自动", "6": "中低", "7": "中", "8": "中高", "9": "高"}),
            StatusKey.SWING: SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
            "t_lr": SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
        },
        static_data={
            "Upper_and_lower_damper_control": "1",
            "Left_and_right_damper_control": "1",
        },
    )
    assert climate.swing_mode == SWING_HORIZONTAL
    assert SWING_HORIZONTAL in climate._attr_swing_modes
    assert SWING_BOTH in climate._attr_swing_modes


def test_filtered_parser_keeps_horizontal_swing_alias_when_property_list_exposes_it():
    parser = HisenseApiClient.create_filtered_parser(
        BaseBeanParser(),
        [
            {"propertyKey": "t_work_mode", "propertyValueList": "0,1,2,3,4"},
            {"propertyKey": "t_up_down", "propertyValueList": "0,1"},
            {"propertyKey": "t_lr", "propertyValueList": "0,1"},
            {"propertyKey": "t_beep", "propertyValueList": "0,1"},
            {"propertyKey": "t_sleep", "propertyValueList": "0,1,2,3,4"},
            {"propertyKey": "f_votage", "propertyValueList": None},
            {"propertyKey": "f_electricity", "propertyValueList": None},
            {"propertyKey": "f_power_display", "propertyValueList": None},
            {"propertyKey": "f_cool_qvalue", "propertyValueList": None},
            {"propertyKey": "f_heat_qvalue", "propertyValueList": None},
            {"propertyKey": "f_ecm", "propertyValueList": "0,1"},
        ],
    )

    assert "t_lr" in parser.attributes
    assert {"t_beep", "t_sleep", "f_votage", "f_electricity", "f_power_display", "f_cool_qvalue", "f_heat_qvalue", "f_ecm"} <= set(parser.attributes)


def test_daily_power_consumption_sums_hourly_payload_values():
    value = HisenseApiClient._calculate_daily_power_consumption(
        {
            "0": "0",
            "08": "0,25",
            "9": 0.5,
            "10": {"value": "1.25"},
            "11": None,
        }
    )

    assert value == 2.0


def test_daily_power_consumption_returns_none_when_payload_has_no_values():
    assert HisenseApiClient._calculate_daily_power_consumption({}) is None
    assert HisenseApiClient._calculate_daily_power_consumption({"0": None, "1": ""}) is None


def test_no_warning_for_ac_only_empty_number_platform():
    _assert_no_no_entities_warning(number_module, setup_number)


def test_no_warning_for_ac_only_empty_water_heater_platform():
    _assert_no_no_entities_warning(water_heater_module, setup_water_heater)


def test_no_warning_for_ac_only_empty_humidifier_platform():
    _assert_no_no_entities_warning(humidifier_module, setup_humidifier)


def test_websocket_async_connect_is_non_blocking_and_cancellable():
    events = []

    class TestWebSocket(HisenseWebSocket):
        async def _run_forever(self):
            events.append("started")
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                events.append("cancelled")
                raise

    async def run_test():
        hass = DummyHass()
        ws = TestWebSocket(
            hass,
            api_client=SimpleNamespace(),
            message_callback=lambda message: None,
        )
        ws.async_connect()
        await asyncio.sleep(0)
        assert ws._ws_task is not None
        assert "started" in events
        await ws.async_disconnect()
        assert ws._ws_task is None
        assert "cancelled" in events

    asyncio.run(run_test())


def test_websocket_connect_failure_does_not_block_startup():
    class TestWebSocket(HisenseWebSocket):
        async def _run_forever(self):
            raise RuntimeError("boom")

    async def run_test():
        hass = DummyHass()
        ws = TestWebSocket(
            hass,
            api_client=SimpleNamespace(),
            message_callback=lambda message: None,
        )
        ws.async_connect()
        await asyncio.sleep(0)
        assert ws._ws_task is not None
        await ws.async_disconnect()

    asyncio.run(run_test())


async def _async_noop():
    return None


def _build_climate_device_for_availability(offline_state):
    hass = DummyHass()
    device = build_device(
        type_code="009",
        feature_code="128",
        offline_state=offline_state,
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "0",
            StatusKey.T_TEMP_TYPE: "0",
        },
    )
    coordinator = SimpleNamespace(
        hass=hass,
        api_client=SimpleNamespace(parsers={device.device_id: None}, static_data={}),
        get_device=lambda _device_id: device,
    )
    return HisenseClimate(coordinator, device)


def _build_climate_with_parser(status=None, parser_attrs=None, static_data=None):
    hass = DummyHass()
    device = build_device(
        type_code="009",
        feature_code="128",
        status=status
        or {
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "2",
            StatusKey.T_TEMP_TYPE: "0",
            StatusKey.FAN_SPEED: "9",
            StatusKey.SWING: "0",
        },
    )
    default_parser_attrs = {
        StatusKey.MODE: SimpleNamespace(value_map={"0": "送风", "1": "制热", "2": "制冷", "3": "除湿", "4": "自动"}),
        StatusKey.TARGET_TEMP: SimpleNamespace(value_range="16~32,61~90"),
        StatusKey.FAN_SPEED: SimpleNamespace(value_map={"0": "自动", "6": "中低", "7": "中", "8": "中高", "9": "高"}),
        StatusKey.SWING: SimpleNamespace(value_map={"0": "取消", "1": "开启"}),
    }
    if parser_attrs is not None:
        default_parser_attrs = parser_attrs
    parser = SimpleNamespace(attributes=default_parser_attrs)
    coordinator = SimpleNamespace(
        hass=hass,
        api_client=SimpleNamespace(
            parsers={device.device_id: parser},
            static_data={device.device_id: static_data or {}},
        ),
        get_device=lambda _device_id: device,
        async_control_device=None,
    )
    return HisenseClimate(coordinator, device)


def _assert_no_no_entities_warning(module, setup_fn):
    hass = DummyHass()
    entry = SimpleNamespace(entry_id="entry-1")
    device = build_device(
        type_code="009",
        feature_code="128",
        status={
            StatusKey.POWER: "1",
            StatusKey.TEMPERATURE: "24",
            StatusKey.TARGET_TEMP: "25",
            StatusKey.MODE: "0",
            StatusKey.T_TEMP_TYPE: "0",
        },
    )
    coordinator = SimpleNamespace(
        hass=hass,
        data={device.device_id: device},
        api_client=SimpleNamespace(parsers={}, static_data={}),
        async_config_entry_first_refresh=_async_noop,
    )
    hass.data[DOMAIN] = {entry.entry_id: coordinator}
    added = []
    warnings = []
    original_warning = module._LOGGER.warning
    module._LOGGER.warning = lambda message, *args, **kwargs: warnings.append(
        message % args if args else message
    )
    try:
        asyncio.run(setup_fn(hass, entry, added.extend))
    finally:
        module._LOGGER.warning = original_warning

    assert added == []
    assert all("No supported" not in message for message in warnings)


def _contains_chinese(value: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", value))


def test_mode_changes_keep_features_and_allow_temperature_only():
    climate = _build_climate_with_parser()
    send = climate.coordinator.async_control_device = AsyncMock()
    features = climate.supported_features
    fans = climate.fan_modes
    assert features & ClimateEntityFeature.TARGET_TEMPERATURE
    assert features & ClimateEntityFeature.FAN_MODE
    assert "auto" in fans
    for power, mode in [("0", "2"), ("1", "0"), ("1", "1"), ("1", "2"), ("1", "3"), ("1", "4")]:
        climate._device.status.update(t_power=power, t_work_mode=mode)
        assert climate.supported_features == features
        assert climate.fan_modes == fans
        asyncio.run(climate.async_set_temperature(temperature=32))
        send.assert_awaited_once_with(puid="puid-1", properties={"t_temp": "32"})
        send.reset_mock()


@pytest.mark.parametrize("args", [
    {}, {"temperature": 33}, {"temperature": float("nan")},
    {"temperature": 22, "target_temp_low": 19}, {"temperature": 22, "target_temp_high": 25},
    {"temperature": 22, "hvac_mode": "unsupported"},
])
def test_invalid_temperature_request_sends_nothing(args):
    climate = _build_climate_with_parser()
    send = climate.coordinator.async_control_device = AsyncMock()
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_temperature(**args))
    send.assert_not_awaited()


def test_explicit_mode_before_temperature():
    climate = _build_climate_with_parser()
    climate._device.status["t_power"] = "0"
    send = climate.coordinator.async_control_device = AsyncMock()
    asyncio.run(climate.async_set_temperature(temperature=24, hvac_mode=HVACMode.COOL))
    assert [call.kwargs["properties"] for call in send.await_args_list] == [
        {"t_power": "1", "t_work_mode": "2"}, {"t_temp": "24"}
    ]


@pytest.mark.parametrize("field", ["readWrite", "readWriteType", "rw"])
def test_cloud_read_only_overrides_built_in_controls(field):
    climate = _build_climate_with_parser()
    climate.coordinator.api_client._property_lists = {("009", "128"): [
        {"propertyKey": key, field: "R"} for key in ("t_temp", "t_fan_speed")
    ]}
    send = climate.coordinator.async_control_device = AsyncMock()
    assert not climate.supported_features & (
        ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.FAN_MODE
    )
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_temperature(temperature=22))
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_fan_mode("high"))
    send.assert_not_awaited()


@pytest.mark.parametrize("mode, fan", [("3", "high"), ("0", "auto"), ("2", "invalid")])
def test_invalid_fan_write(mode, fan):
    climate = _build_climate_with_parser()
    climate._device.status[StatusKey.MODE] = mode
    send = climate.coordinator.async_control_device = AsyncMock()
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_fan_mode(fan))
    send.assert_not_awaited()


def test_partial_metadata_and_fahrenheit_recovery():
    climate = _build_climate_with_parser(status={"t_power": "1", "t_temp_type": "1"}, parser_attrs={})
    assert not climate.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE
    assert not climate.fan_modes
    assert (climate._attr_min_temp, climate._attr_max_temp) == (61, 86)
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_temperature(temperature=72))
    climate.coordinator.api_client.parsers["dev1"] = _build_climate_with_parser()._parser
    climate._handle_coordinator_update()
    assert climate._attr_max_temp == 90
    assert climate.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE
    assert "high" in climate.fan_modes
    climate._device.status["t_temp_type"] = "0"
    climate._handle_coordinator_update()
    assert climate._attr_max_temp == 32


def _discover_ac(status, properties=()):
    climate = _build_climate_with_parser(status={"t_power": "1", **status})
    coordinator = climate.coordinator
    coordinator.api_client._property_lists = {("009", "128"): properties}
    coordinator.data = {"dev1": climate._device}
    coordinator.hass.data[DOMAIN] = {"entry": coordinator}
    coordinator.async_control_device = AsyncMock()
    coordinator.async_request_refresh = AsyncMock()
    added = []
    for setup in (sensor_module.async_setup_entry, setup_switches):
        asyncio.run(setup(coordinator.hass, SimpleNamespace(entry_id="entry"), added.extend))
    return climate, {entity._attr_unique_id: entity for entity in added}


def test_panel_is_distinct_and_never_uses_target():
    climate, entities = _discover_ac({"f_temp_in": "21", "t_temp_in": 0, "t_temp": "24"})
    panel = entities["dev1_panel_temperature"]
    indoor = entities["dev1_indoor_temperature"]
    assert indoor.native_value == climate.current_temperature == 21
    assert panel.native_value == 0
    del climate._device.status["t_temp_in"]
    assert panel.native_value is None
    del climate._device.status["f_temp_in"]
    assert indoor.native_value is climate.current_temperature is None


@pytest.mark.parametrize("status", [
    {"f_temp_in": "21"}, {"t_temp_in": "22"}, {"f_temp_in": "21", "t_temp_in": "nan"},
    {"f_temp_in": False, "t_temp_in": "23"},
])
def test_single_temperature_creates_no_duplicate(status):
    climate, entities = _discover_ac(status)
    assert "dev1_panel_temperature" not in entities
    assert entities["dev1_indoor_temperature"].native_value == climate.current_temperature


@pytest.mark.parametrize("status, prop", [
    ({}, {}), ({"t_purify": "2"}, {}), ({"t_purify": "1"}, {"readWrite": "R"}),
    ({"t_purify": 1}, {"readWrite": "RW", "rw": "R"}),
    ({"t_purify": 1}, {"propertyValueList": "0,1,2"}),
    ({}, {"propertyValueList": "0,1", "readWriteType": "R"}),
])
def test_purifier_rejects_unsupported_or_conflicting_declarations(status, prop):
    _, entities = _discover_ac(status, [{"propertyKey": "t_purify", **prop}])
    assert "dev1_purifier_mode" not in entities


def test_purifier_metadata_state_and_commands():
    prop = {"propertyKey": "t_purify", "propertyValueList": "1,0"}
    climate, entities = _discover_ac({}, [prop])
    switch = entities["dev1_purifier_mode"]
    assert switch.available and switch.is_on is None
    for raw, expected in [(0, False), (1, True), ("0", False), ("1", True), ("2", None)]:
        climate._device.status["t_purify"] = raw
        assert switch.is_on is expected
    assert not switch.available
    climate._device.status["t_purify"] = "0"
    send = climate.coordinator.async_control_device
    for action, value in [(switch.async_turn_on, "1"), (switch.async_turn_off, "0")]:
        asyncio.run(action())
        send.assert_awaited_once_with(puid="puid-1", properties={"t_purify": value})
        send.reset_mock()
    prop["rw"] = "R"
    with pytest.raises(HomeAssistantError):
        asyncio.run(switch.async_turn_on())
    send.assert_not_awaited()


def test_successful_fan_and_filtered_fan_control():
    climate = _build_climate_with_parser(static_data={"Wind_speed_gear_selection": "1"})
    send = climate.coordinator.async_control_device = AsyncMock()
    asyncio.run(climate.async_set_fan_mode("high"))
    send.assert_awaited_once_with(puid="puid-1", properties={"t_fan_speed": "9"})
    with pytest.raises(HomeAssistantError):
        asyncio.run(climate.async_set_fan_mode("ultra_low"))
    assert send.await_count == 1


def test_purifier_failed_write_keeps_state():
    climate, entities = _discover_ac({"t_purify": 1})
    switch = entities["dev1_purifier_mode"]
    climate.coordinator.async_control_device.side_effect = RuntimeError("rejected")
    with pytest.raises(RuntimeError, match="rejected"):
        asyncio.run(switch.async_turn_off())
    assert switch.is_on
    climate.coordinator.async_request_refresh.assert_not_awaited()


@pytest.mark.parametrize("flag", ["RW", "R/W", "WR", "READ_WRITE"])
def test_equivalent_write_permissions_keep_controls(flag):
    props = [
        {"propertyKey": key, "readWrite": flag, "rw": "W"}
        for key in ("t_temp", "t_fan_speed", "t_purify")
    ]
    climate, entities = _discover_ac({"t_purify": "1"}, props)
    assert climate.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE
    assert climate.supported_features & ClimateEntityFeature.FAN_MODE
    assert entities["dev1_purifier_mode"].available


def test_partial_status_keeps_purifier_unknown_but_requires_evidence_to_write():
    climate, entities = _discover_ac({"t_purify": "1"})
    switch = entities["dev1_purifier_mode"]
    del climate._device.status["t_purify"]
    assert switch.available
    assert switch.is_on is None
    with pytest.raises(HomeAssistantError):
        asyncio.run(switch.async_turn_off())
    climate.coordinator.async_control_device.assert_not_awaited()
    climate._device.status["t_purify"] = 0
    assert switch.available and switch.is_on is False
