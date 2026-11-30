from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.hisense_ac_plugin.config_flow import HisenseOptionsFlowHandler
from custom_components.hisense_ac_plugin.const import CONF_SILENT_DEVICES, DOMAIN
from custom_components.hisense_ac_plugin.coordinator import HisenseACPluginDataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed

BEEP = {"propertyKey": "t_beep", "propertyValueList": "0,1"}


def make_coordinator(*, properties=(BEEP,), selected=("dev1",), **control):
    """Two ACs of one model. Only the selected ones get silent commands."""
    api = SimpleNamespace(
        _property_lists={("009", "128"): list(properties)},
        async_control_device=AsyncMock(**(control or {"return_value": {"success": True}})),
    )
    coordinator = HisenseACPluginDataUpdateCoordinator(
        SimpleNamespace(), api_client=api, config_entry=SimpleNamespace(options={CONF_SILENT_DEVICES: list(selected)})
    )
    coordinator._set_devices(
        {
            f"dev{n}": SimpleNamespace(
                device_id=f"dev{n}", puid=f"puid-{n}", name=f"AC {n}", type_code="009", feature_code="128"
            )
            for n in (1, 2)
        }
    )
    return coordinator


def send(coordinator, puid="puid-1", properties=None):
    properties = {"t_power": "0"} if properties is None else properties
    result = asyncio.run(coordinator.async_control_device(puid, properties))
    return result, [call.kwargs["properties"] for call in coordinator.api_client.async_control_device.await_args_list]


@pytest.mark.parametrize("identity", ["dev1", "puid-1"])
def test_a_selected_device_gets_silent_commands(identity):
    properties = {"t_power": "0"}
    result, sent = send(make_coordinator(), identity, properties)
    assert result == {"success": True}
    assert sent == [{"t_power": "0", "t_beep": "0"}]
    assert properties == {"t_power": "0"}


def test_other_devices_and_the_default_are_unchanged():
    assert send(make_coordinator(), "puid-2")[1] == [{"t_power": "0"}]
    coordinator = make_coordinator()
    coordinator.config_entry.options = {}
    assert send(coordinator)[1] == [{"t_power": "0"}]


def test_an_explicit_beep_command_is_kept():
    assert send(make_coordinator(), properties={"t_beep": "1"})[1] == [{"t_beep": "1"}]


@pytest.mark.parametrize(
    "properties",
    [
        (),
        ({"propertyKey": "t_power", "propertyValueList": "0,1"},),
        ({"propertyKey": "t_beep", "propertyValueList": "1"},),
        ({"propertyKey": "t_beep", "propertyValueList": "10,1"},),
        ({"propertyKey": "t_beep", "propertyValueList": None},),
        ("not a property",),
    ],
)
def test_the_beep_is_never_sent_unless_the_api_declares_it(properties):
    """The built-in parser always knows t_beep, so it proves nothing about the device."""
    assert send(make_coordinator(properties=properties))[1] == [{"t_power": "0"}]


def test_a_refused_silent_command_is_repeated_without_the_beep():
    """The beep setting must never stop a command, such as turning off an AC."""
    result, sent = send(make_coordinator(side_effect=[RuntimeError("rejected"), {"success": True}]))
    assert result == {"success": True}
    assert sent == [{"t_power": "0", "t_beep": "0"}, {"t_power": "0"}]


def test_a_failed_command_still_raises():
    coordinator = make_coordinator(side_effect=RuntimeError("offline"))
    with pytest.raises(UpdateFailed):
        send(coordinator)
    assert coordinator.api_client.async_control_device.await_count == 2
    normal = make_coordinator(selected=(), side_effect=RuntimeError("offline"))
    with pytest.raises(UpdateFailed):
        send(normal)
    assert normal.api_client.async_control_device.await_count == 1


def make_flow(coordinator):
    entry = coordinator.config_entry
    entry.entry_id = "entry"
    flow = HisenseOptionsFlowHandler(entry)
    flow.hass = SimpleNamespace(data={DOMAIN: {"entry": coordinator}})
    flow.async_create_entry = lambda title, data: data
    flow.async_show_form = lambda **kwargs: kwargs
    return flow


def test_the_option_lists_only_devices_that_declare_the_beep():
    schema = asyncio.run(make_flow(make_coordinator()).async_step_init())["data_schema"].schema
    assert schema[CONF_SILENT_DEVICES] == {"dev1": "AC 1", "dev2": "AC 2"}
    schema = asyncio.run(make_flow(make_coordinator(properties=())).async_step_init())["data_schema"].schema
    assert CONF_SILENT_DEVICES not in schema


def test_saving_the_option_keeps_choices_that_are_not_shown():
    coordinator = make_coordinator(selected=("dev1", "missing"))
    saved = asyncio.run(make_flow(coordinator).async_step_init({CONF_SILENT_DEVICES: ["dev2"]}))
    assert saved[CONF_SILENT_DEVICES] == ["dev2", "missing"]
    hidden = make_coordinator(properties=())
    saved = asyncio.run(make_flow(hidden).async_step_init({"refresh_devices": False}))
    assert saved[CONF_SILENT_DEVICES] == ["dev1"]


@pytest.mark.parametrize("name", ["strings.json", "translations/en.json", "translations/zh-Hans.json"])
def test_the_option_has_a_label_and_a_description(name):
    root = Path(__file__).parents[1] / "custom_components" / "hisense_ac_plugin"
    step = json.loads((root / name).read_text(encoding="utf-8"))["options"]["step"]["init"]
    assert step["data"][CONF_SILENT_DEVICES]
    assert step["data_description"][CONF_SILENT_DEVICES]
