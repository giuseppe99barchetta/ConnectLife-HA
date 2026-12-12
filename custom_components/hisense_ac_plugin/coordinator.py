"""Data update coordinator for Hisense AC Plugin."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from collections import deque
from typing import Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HisenseApiClient, DeviceInfo
from .const import CONF_SILENT_DEVICES, UPDATE_INTERVAL
from .websocket import HisenseWebSocket

_LOGGER = logging.getLogger(__name__)

class HisenseACPluginDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from the API."""

    def __init__(
        self,
        hass: HomeAssistant,
        api_client: HisenseApiClient,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            name="hisense_ac_plugin",
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
        )
        self.api_client = api_client
        self.config_entry = config_entry
        self._devices: dict[str, DeviceInfo] = {}
        self._puid_to_device_id: dict[str, str] = {}
        self._websocket: HisenseWebSocket | None = None
        self._websocket_connected = False
        self.last_rest_success_at: str | None = None
        self.last_ws_event_at: str | None = None
        self._diagnostic_ws_events = deque(maxlen=100)

    async def async_setup(self) -> bool:
        """Set up the coordinator."""
        try:
            await self.api_client.async_load_power_estimates()
            devices = await self._async_update_data()
            if not devices:
                _LOGGER.error("No devices found during setup")
                return False
                
            _LOGGER.debug("Initial device list: %s", devices)
            if not self.api_client.supports_websocket:
                return True
            # Set up WebSocket connection
            self._websocket = HisenseWebSocket(
                self.hass,
                self.api_client,
                self._handle_ws_message
            )
            self._websocket.async_connect()
            self._websocket_connected = True
            _LOGGER.info("WebSocket background task scheduled")
            
            return True
        except (ConfigEntryAuthFailed, UpdateFailed):
            raise
        except Exception as error:
            _LOGGER.error("Error setting up coordinator: %s", error)
            return False

    async def _async_update_data(self):
        """Update data via library."""
        try:
            _LOGGER.debug("Starting periodic update for all devices")
            
            # Get all device statuses in one call
            devices = await self.api_client.async_get_devices()
            if not devices:
                _LOGGER.warning("No devices found during update")
                raise UpdateFailed("No devices found")
            
            # Update coordinator data
            self._set_devices(devices)
            self.last_rest_success_at = datetime.now(timezone.utc).isoformat()
            _LOGGER.info("Successfully updated %d devices", len(devices))
            
            return self._devices
            
        except ConfigEntryAuthFailed:
            raise
        except Exception as error:
            _LOGGER.error("Error updating device data: %s", error)
            raise UpdateFailed(f"Error communicating with API: {error}") from error

    async def async_refresh_device(self, device_id: str) -> None:
        """Manually refresh a specific device's status."""
        try:
            if device_id not in self._devices:
                _LOGGER.warning("Device %s not found", device_id)
                return

            _LOGGER.debug("Manually refreshing device %s", device_id)
            
            # Get all device statuses in one call since it's more efficient
            devices = await self.api_client.async_get_devices()
            if devices and device_id in devices:
                self._set_devices(devices)
                self.last_rest_success_at = datetime.now(timezone.utc).isoformat()
                self.async_set_updated_data(self._devices)
                _LOGGER.info("Manually refreshed device %s", device_id)
            else:
                _LOGGER.warning("Device %s not found in update response", device_id)
                
        except ConfigEntryAuthFailed:
            self.config_entry.async_start_reauth(self.hass)
            raise
        except Exception as error:
            _LOGGER.error("Error refreshing device %s: %s", device_id, error)

    async def async_refresh_all_devices(self) -> None:
        """Manually refresh all devices' status."""
        try:
            _LOGGER.debug("Manually refreshing all devices")
            devices = await self.api_client.async_get_devices()
            if devices:
                self._set_devices(devices)
                self.last_rest_success_at = datetime.now(timezone.utc).isoformat()
                self.async_set_updated_data(self._devices)
                _LOGGER.info("Successfully refreshed %d devices", len(devices))
            else:
                _LOGGER.warning("No devices found during refresh")
                
        except ConfigEntryAuthFailed:
            self.config_entry.async_start_reauth(self.hass)
            raise
        except Exception as error:
            _LOGGER.error("Error refreshing devices: %s", error)

    def supports_silent_commands(self, device: DeviceInfo) -> bool:
        """Return whether the API says that this device's beep can be turned off.

        The built-in parser always knows t_beep, so it proves nothing.
        """
        declared = self.api_client._property_lists.get((device.type_code, device.feature_code), [])
        return any(
            isinstance(prop, dict)
            and prop.get("propertyKey") == "t_beep"
            and "0" in str(prop.get("propertyValueList") or "").split(",")
            for prop in declared
        )

    def _wants_silent_commands(self, puid: str) -> bool:
        device = self.get_device(puid)
        return (
            device is not None
            and device.device_id in self.config_entry.options.get(CONF_SILENT_DEVICES, [])
            and self.supports_silent_commands(device)
        )

    async def _async_send_command(self, puid: str, properties: dict[str, Any]) -> dict[str, Any]:
        """Send a command, silently if this device is selected for it."""
        if "t_beep" not in properties and self._wants_silent_commands(puid):
            try:
                return await self.api_client.async_control_device(
                    puid=puid, properties={**properties, "t_beep": "0"}
                )
            except ConfigEntryAuthFailed:
                raise
            except Exception as error:
                # The beep setting must never stop a command, such as turning off an AC.
                # Commands set fixed values, so sending one again is safe.
                _LOGGER.warning("Silent command failed, sending it again with the beep: %s", error)
        return await self.api_client.async_control_device(puid=puid, properties=properties)

    async def async_control_device(self, puid: str, properties: dict[str, Any]) -> dict[str, Any]:
        """Control a device."""
        try:
            _LOGGER.debug(
                "Controlling device %s with properties: %s",
                puid,
                properties
            )
            
            result = await self._async_send_command(puid, properties)
            _LOGGER.debug("Control result: %s", result)
            # Refresh device status immediately after control
            # await self.async_refresh_device(puid)
            
            _LOGGER.info(
                "Successfully controlled device %s: %s",
                puid,
                result
            )
            return result
            
        except ConfigEntryAuthFailed:
            self.config_entry.async_start_reauth(self.hass)
            raise
        except Exception as error:
            _LOGGER.error("Error controlling device %s: %s", puid, error)
            raise UpdateFailed(error) from error

    def get_device(self, device_id: str) -> DeviceInfo | None:
        """Get device by ID or puid."""
        return self._devices.get(device_id) or self._devices.get(
            self._puid_to_device_id.get(device_id, "")
        )

    def _set_devices(self, devices: dict[str, DeviceInfo]) -> None:
        """Replace the device cache and its PUID index."""
        self._devices = devices
        self._puid_to_device_id = {
            device.puid: device_id for device_id, device in devices.items() if device.puid
        }
        self.data = devices

    async def async_unload(self) -> None:
        """Unload the coordinator."""
        if self._websocket and self._websocket_connected:
            await self._websocket.async_disconnect()
            self._websocket = None
            self._websocket_connected = False
            _LOGGER.debug("WebSocket connection closed")

        # Coordinator owns integration teardown. API cleanup handles any API-level
        # websocket plus OAuth session close, and remains idempotent.
        await self.api_client.async_cleanup()
        _LOGGER.debug("Coordinator unloaded")

    @callback
    def _handle_ws_message(self, message: dict[str, Any]) -> None:
        """Handle websocket message."""
        import json
        import base64

        # Never log raw push payloads: they may contain device IDs or tokens.
        try:
            msg_type = message.get("msgTypeCode")
            _LOGGER.debug("Message type: %s", msg_type)
            if msg_type not in ["status_wifistatus", "status_devicestatus"]:
                return

            # Parse content field which is a JSON string
            content = message.get("content", "{}")
            if not isinstance(content, str):
                _LOGGER.warning("Content is not a string: %s", type(content))
                return

            try:
                content_data = json.loads(content)
                

                device_id = content_data.get("puid")
                
                
                device_key = self._puid_to_device_id.get(device_id)
                device = self._devices.get(device_key) if device_key else None
                
                if device and device_key:
                    self.last_ws_event_at = datetime.now(timezone.utc).isoformat()
                    self._diagnostic_ws_events.append({
                        "timestamp": self.last_ws_event_at,
                        "type": msg_type,
                        "status_keys": sorted(content_data.get("properties", {}).keys())
                        if isinstance(content_data.get("properties"), dict) else [],
                    })
                    device_data = device.to_dict()
                    
                    # Update device data based on message type
                    if msg_type == "status_wifistatus":
                        # Update online status
                        online_status = content_data.get("onlinestats")
                        if online_status is not None:
                            device_data["offlineState"] = DeviceInfo.ws_online_status_to_api_offline_state(
                                online_status
                            )
                            _LOGGER.debug(
                                "Updated device %s websocket online status=%s mapped_offlineState=%s",
                                device_id,
                                online_status,
                                device_data["offlineState"],
                            )
                    else:  # status_devicestatus
                        # Update device status attributes
                        status = content_data.get("status")
                        properties = content_data.get("properties", {})
                        
                        # Handle base64 encoded status if present
                        if status and isinstance(status, str):
                            try:
                                decoded_status = base64.b64decode(status).decode('utf-8')
                                status_json = json.loads(decoded_status)
                                if status_json and isinstance(status_json, dict):
                                    # Update device status with decoded values
                                    for key, value in status_json.items():
                                        device_data["statusList"][key] = value
                            except Exception as e:
                                _LOGGER.warning("Failed to decode status: %s", e)
                        
                        # Update with properties if available
                        if properties and isinstance(properties, dict):
                            for key, value in properties.items():
                                device_data["statusList"][key] = value
                    
                    # Update device in coordinator
                    updated_device = DeviceInfo(device_data)
                    if msg_type == "status_devicestatus":
                        self.api_client.update_estimated_power(updated_device)
                    self._devices[device_key] = updated_device
                    self.data = self._devices
                    
                    # Get device type and parse status using appropriate parser
                    device_type = updated_device.get_device_type()
                    if device_type:
                        try:
                            from .devices import get_device_parser
                            parser = get_device_parser(device_type.type_code, device_type.feature_code)
                            _LOGGER.debug("Using parser for device type %s-%s", device_type.type_code, device_type.feature_code)
                            
                            # No need to parse status here, it will be parsed when accessed by climate entity
                            _LOGGER.debug("Device status updated: %s", updated_device.status)
                        except Exception as err:
                            _LOGGER.error("Failed to get device parser: %s", err)
                    
                    # Notify listeners of the update
                    self.hass.loop.call_soon_threadsafe(
                        self.async_set_updated_data,
                        self._devices
                    )
                    _LOGGER.info("Device %s updated via WebSocket", device_id)
                else:
                    _LOGGER.debug("Device with puid %s not found in devices list", device_id)
                
            except json.JSONDecodeError as e:
                _LOGGER.warning("Failed to parse message content: %s", e)
                
        except Exception as error:
            _LOGGER.error("Error handling websocket message: %s", error, exc_info=True)
