"""Run with pytest and the connectlife version pinned in manifest.json."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
from aiohttp.test_utils import TestServer
from connectlife import test_server
from connectlife.api import ConnectLifeApi, LifeConnectAuthError
import pytest

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.components.climate import ClimateEntityFeature
from custom_components.hisense_ac_plugin import api, sensor as sensors, switch as switches
from custom_components.hisense_ac_plugin.climate import HisenseClimate
from custom_components.hisense_ac_plugin.config_flow import HisenseOptionsFlowHandler, OAuth2FlowHandler
from custom_components.hisense_ac_plugin.const import DOMAIN, StatusKey
from custom_components.hisense_ac_plugin.coordinator import HisenseACPluginDataUpdateCoordinator
from custom_components.hisense_ac_plugin.gateway import GatewayClient
from custom_components.hisense_ac_plugin.oauth2 import OAuth2Session
from custom_components.hisense_ac_plugin.sensor import HisenseSensor
from custom_components.hisense_ac_plugin.switch import HisenseSwitch


def test_gateway_and_legacy_identity(monkeypatch):
    """Use the package's local simulator for CDC, token exchange and both API formats."""
    monkeypatch.setattr(test_server, "appliances", {"pu-7": {
        "deviceId": "dev-9", "puid": "pu-7", "deviceNickName": "Bedroom",
        "deviceTypeCode": "009", "deviceFeatureCode": "128", "offlineState": 1,
        "statusList": {"t_power": "1", "t_work_mode": "2", "t_temp": "23",
                       "t_fan_speed": "9", "t_purify": "1", "f_temp_in": "24", "t_temp_in": "25"},
    }})

    async def run():
        hass = SimpleNamespace(data={}, config=SimpleNamespace(time_zone="UTC"))
        async with TestServer(test_server.create_app()) as server:
            url = str(server.make_url("/")).rstrip("/")
            client = GatewayClient(hass, "test@example.invalid", "fake")
            client.gateway = ConnectLifeApi("test@example.invalid", "fake", test_server=url)
            await client.async_refresh_token()
            monkeypatch.setattr(api, "API_BASE_URL", url)
            entry = SimpleNamespace(options={}, data={"token": {
                "access_token": client.gateway._access_token, "expires_in": 3600,
            }})
            oauth = OAuth2Session(hass, None, entry)
            legacy = api.HisenseApiClient(hass, oauth)
            try:
                for backend, power in [(legacy, "0"), (client, "1")]:
                    coordinator = HisenseACPluginDataUpdateCoordinator(hass, backend, entry)
                    devices = await coordinator._async_update_data()
                    device = devices["dev-9"]
                    assert coordinator.get_device("pu-7") is device
                    entity = HisenseClimate(coordinator, device)
                    assert entity._attr_unique_id == "dev-9_climate"
                    assert entity._attr_device_info.kwargs["identifiers"] == {("hisense_ac_plugin", "dev-9")}
                    assert entity._device_id == "pu-7"
                    switch = HisenseSwitch(coordinator, device, "power", {
                        "key": StatusKey.POWER, "name": "Power", "icon_off": "mdi:power"
                    })
                    sensor = HisenseSensor(coordinator, device, "temperature", {
                        "key": StatusKey.TEMPERATURE, "name": "Temperature", "icon": "mdi:thermometer"
                    })
                    assert switch._attr_unique_id == "dev-9_power"
                    assert sensor._attr_unique_id == "dev-9_temperature"
                    for other in (switch, sensor):
                        assert other._attr_device_info.kwargs["identifiers"] == {("hisense_ac_plugin", "dev-9")}
                    entry.entry_id = "entry"
                    hass.data[DOMAIN] = {"entry": coordinator}
                    added = []
                    await sensors.async_setup_entry(hass, entry, added.extend)
                    await switches.async_setup_entry(hass, entry, added.extend)
                    assert {e._attr_unique_id for e in added} >= {
                        "dev-9_indoor_temperature", "dev-9_panel_temperature", "dev-9_purifier_mode"
                    }
                    assert entity.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE
                    assert not entity.supported_features & ClimateEntityFeature.FAN_MODE
                    assert not entity.fan_modes
                    await coordinator.async_control_device(device.puid, {StatusKey.POWER: power})
                    assert (await coordinator._async_update_data())["dev-9"].status["t_power"] == power
                assert switch.is_on
                entry.async_start_reauth = Mock()
                client.gateway.update_appliance = AsyncMock(side_effect=LifeConnectAuthError("rejected"))
                with pytest.raises(ConfigEntryAuthFailed):
                    await switch.async_turn_off()
                assert switch.is_on
                entry.async_start_reauth.assert_called_once_with(hass)
                monkeypatch.setattr(test_server, "reject_tokens", True)
                for backend in (legacy, client):
                    coordinator = HisenseACPluginDataUpdateCoordinator(hass, backend, entry)
                    with pytest.raises(ConfigEntryAuthFailed):
                        await coordinator.async_setup()
            finally:
                await oauth.close()

    asyncio.run(run())


def test_password_setup_and_reauth_replace_credentials_in_place(monkeypatch):
    login = AsyncMock()
    monkeypatch.setattr(ConnectLifeApi, "login", login)
    flow = OAuth2FlowHandler()
    flow.async_set_unique_id = AsyncMock()
    flow._async_current_entries = lambda: []
    flow.async_create_entry = Mock()
    flow.async_show_form = Mock()
    credentials = {"email": "me@example.invalid", "password": "fake"}
    asyncio.run(flow.async_step_user(credentials))
    flow.async_set_unique_id.assert_awaited_once_with("hisense_ac_plugin")
    assert DOMAIN == "hisense_ac_plugin"
    data = {"auth_method": "password", **credentials}
    assert flow.async_create_entry.call_args.kwargs["data"] == data
    entry = SimpleNamespace(data={"token": {"access_token": "old"}}, unique_id=DOMAIN)
    flow._get_reauth_entry = lambda: entry
    flow.async_update_reload_and_abort = Mock()
    asyncio.run(flow.async_step_reauth(entry.data))
    assert flow.async_show_form.call_args.kwargs["step_id"] == "reauth_confirm"
    login.side_effect = LifeConnectAuthError("invalid login")
    asyncio.run(flow.async_step_reauth_confirm(credentials))
    assert flow.async_show_form.call_args.kwargs["errors"] == {"base": "invalid_auth"}
    flow.async_update_reload_and_abort.assert_not_called()
    login.side_effect = None
    asyncio.run(flow.async_step_reauth_confirm(credentials))
    flow.async_update_reload_and_abort.assert_called_once_with(entry, data=data)
    assert flow.async_create_entry.call_count == 1


def test_options_without_coordinator():
    entry = SimpleNamespace(entry_id="failed", options={})
    flow = HisenseOptionsFlowHandler(entry)
    flow.hass = SimpleNamespace(data={})
    flow.async_show_form = Mock()
    asyncio.run(flow.async_step_init({"refresh_token": True}))
    assert flow.async_show_form.call_args.kwargs["errors"] == {"base": "not_loaded"}


def test_invalid_client_on_refresh():
    async def run():
        entry = SimpleNamespace(data={"token": {"refresh_token": "expired"}})
        impl = SimpleNamespace(async_refresh_token=AsyncMock(
            side_effect=aiohttp.ClientResponseError(None, (), status=400)
        ))
        session = OAuth2Session(None, impl, entry)
        try:
            with pytest.raises(ConfigEntryAuthFailed):
                await api.HisenseApiClient(SimpleNamespace(data={}), session).async_get_devices()
        finally:
            await session.close()

    asyncio.run(run())


def test_rotated_oauth_token_persisted_once():
    async def run():
        entry = SimpleNamespace(data={"token": {"refresh_token": "old"}})
        hass = SimpleNamespace(config_entries=Mock())
        token = {"access_token": "new", "refresh_token": "rotated", "expires_at": 9999999999}
        impl = SimpleNamespace(async_refresh_token=AsyncMock(return_value=token))
        session = OAuth2Session(hass, impl, entry)
        try:
            assert await asyncio.gather(
                session.async_get_access_token(), session.async_get_access_token()
            ) == ["new", "new"]
            impl.async_refresh_token.assert_awaited_once()
            hass.config_entries.async_update_entry.assert_called_once_with(entry, data={"token": token})
        finally:
            await session.close()

    asyncio.run(run())


def test_oauth_still_optional():
    flow = OAuth2FlowHandler()
    flow.async_set_unique_id = AsyncMock()
    flow._async_current_entries = lambda: []
    flow.async_external_step = Mock()
    flow.flow_id = "flow"
    flow.hass = SimpleNamespace()
    asyncio.run(flow.async_step_user({"use_oauth": True}))
    flow.async_external_step.assert_called_once_with(step_id="auth", url="https://example.invalid")
