"""ConnectLife app gateway adapter for the existing status and capability parsers."""
from __future__ import annotations

import asyncio
from datetime import date

from connectlife.api import ConnectLifeApi, LifeConnectAuthError, LifeConnectError
from homeassistant.exceptions import ConfigEntryAuthFailed

from .api import HisenseApiClient
from .const import (
    API_DEVICE_CONTROL, API_DEVICE_LIST, API_GET_HOUR_POWER,
    API_GET_PROPERTY_LTST, API_QUERY_STATIC_DATA, API_SELF_CHECK,
)
from .models import HisenseApiError


class GatewayClient(HisenseApiClient):
    """Keep the original deviceList, deviceId, puid and raw statusList fields."""

    supports_websocket = False

    def __init__(self, hass, email: str, password: str):
        super().__init__(hass, None)
        self.gateway = ConnectLifeApi(email, password)
        self._lock = asyncio.Lock()

    async def _call(self, operation, *args):
        # The library refreshes mutable token state before every operation.
        async with self._lock:
            try:
                return await operation(*args)
            except LifeConnectError as err:
                if err.status in (401, 403) or (
                    isinstance(err, LifeConnectAuthError)
                    and err.status not in (408, 429) and (err.status or 0) < 500
                ):
                    raise ConfigEntryAuthFailed("ConnectLife authentication failed") from None
                raise HisenseApiError("ConnectLife gateway unavailable") from None

    async def async_refresh_token(self) -> None:
        await self._call(self.gateway.login)

    async def _api_request(self, method, endpoint, data=None, headers=None):
        params = data or {}
        if endpoint == API_DEVICE_LIST:
            devices = await self._call(self.gateway.get_appliances_json)
            return {"resultCode": 0, "deviceList": devices}
        if endpoint == API_DEVICE_CONTROL:
            await self._call(self.gateway.update_appliance, params["puid"], params["properties"])
            return {"resultCode": 0}
        if endpoint == API_GET_PROPERTY_LTST:
            response = await self._call(
                self.gateway.get_property_list, params["deviceTypeCode"], params["deviceFeatureCode"]
            )
        elif endpoint == API_QUERY_STATIC_DATA:
            response = await self._call(self.gateway.query_static_data, params["puid"])
        elif endpoint == API_SELF_CHECK:
            response = await self._call(self.gateway.get_self_check, params["puid"])
        elif endpoint == API_GET_HOUR_POWER:
            response = await self._call(
                self.gateway.get_hour_power, params["puid"], date.fromisoformat(params["date"])
            )
        else:
            raise HisenseApiError(f"Unsupported gateway endpoint: {endpoint}")
        # The library already checked resultCode, including string "0".
        return {**response, "resultCode": 0}
