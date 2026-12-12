"""The Hisense AC Plugin integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_entry_oauth2_flow, config_validation as cv
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.helpers.typing import ConfigType

from .api import HisenseApiClient
from .const import DOMAIN
from .gateway import GatewayClient
from .oauth2 import HisenseOAuth2Implementation, OAuth2Session
from .coordinator import HisenseACPluginDataUpdateCoordinator
from .config_flow import OAuth2FlowHandler

_LOGGER = logging.getLogger(__name__)

# This integration can only be configured via config entry
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [Platform.CLIMATE, Platform.SWITCH, Platform.WATER_HEATER, Platform.NUMBER, Platform.SELECT, Platform.BUTTON, Platform.BINARY_SENSOR, Platform.SENSOR, Platform.HUMIDIFIER]

async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Hisense AC Plugin component."""
    _LOGGER.debug("Setting up Hisense AC Plugin")

    hass.data.setdefault(DOMAIN, {})

    implementation = HisenseOAuth2Implementation(
        hass,
    )
    
    OAuth2FlowHandler.async_register_implementation(
        hass,
        implementation,
    )
    
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Hisense AC Plugin from a config entry."""
    _LOGGER.debug("Setting up config entry: %s", entry.title)

    if entry.data.get("auth_method") == "password":
        api_client = GatewayClient(hass, entry.data["email"], entry.data["password"])
    else:
        implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(
            hass, entry
        )
        api_client = HisenseApiClient(hass, OAuth2Session(hass, implementation, entry))

    # Create update coordinator
    coordinator = HisenseACPluginDataUpdateCoordinator(hass, api_client, entry)
    
    # Initialize coordinator and get initial device list
    try:
        if not await coordinator.async_setup():
            await coordinator.async_unload()
            _LOGGER.error("Failed to setup coordinator")
            return False
    except ConfigEntryAuthFailed:
        await coordinator.async_unload()
        raise
    except UpdateFailed as error:
        await coordinator.async_unload()
        raise ConfigEntryNotReady(f"ConnectLife API unavailable: {error}") from error

    # Store coordinator in hass.data
    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = hass.data[DOMAIN][entry.entry_id]
        await coordinator.async_unload()
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
