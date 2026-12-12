"""Config flow for Hisense AC Plugin integration."""
from __future__ import annotations

import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.helpers import config_entry_oauth2_flow, config_validation as cv
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.exceptions import ConfigEntryAuthFailed
from connectlife.api import ConnectLifeApi, LifeConnectAuthError, LifeConnectError
from homeassistant.config_entries import ConfigEntry, OptionsFlow

from .const import CONF_SILENT_DEVICES, DOMAIN
from .oauth2 import HisenseOAuth2Implementation, OAUTH2_CALLBACK_URL

_LOGGER = logging.getLogger(__name__)

class HisenseOptionsFlowHandler(OptionsFlow):
    """Handle Hisense AC options."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize options flow."""
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Manage options."""
        errors = {}
        description_placeholders = {"message": ""}  # Initialize with empty message

        if user_input is not None:
            coordinator = self.hass.data.get(DOMAIN, {}).get(self._config_entry.entry_id)
            if coordinator is None and (user_input.get("refresh_devices") or user_input.get("refresh_token")):
                errors["base"] = "not_loaded"
            elif coordinator is not None:
                try:
                    if user_input.get("refresh_token"):
                        await coordinator.api_client.async_refresh_token()
                    if user_input.get("refresh_devices"):
                        await coordinator.async_refresh()
                        if not coordinator.last_update_success:
                            errors["base"] = "refresh_failed"
                except ConfigEntryAuthFailed:
                    self._config_entry.async_start_reauth(self.hass)
                    errors["base"] = "token_refresh_failed"
                except Exception:
                    errors["base"] = "refresh_failed"

            if not errors:
                # Devices that are not listed right now keep their setting
                shown = self._silent_command_devices()
                selected = self._config_entry.options.get(CONF_SILENT_DEVICES, [])
                silent = [
                    *user_input.get(CONF_SILENT_DEVICES, []),
                    *(device_id for device_id in selected if device_id not in shown),
                ]
                return self.async_create_entry(title="", data={**user_input, CONF_SILENT_DEVICES: silent})

        return self.async_show_form(
            step_id="init",
            data_schema=self._get_options_schema(),
            errors=errors,
            description_placeholders=description_placeholders,
        )

    def _get_options_schema(self) -> vol.Schema:
        """Get options schema."""
        schema: dict[Any, Any] = {
            vol.Optional("refresh_devices", default=False): bool,
            vol.Optional("refresh_token", default=False): bool,
        }
        if devices := self._silent_command_devices():
            selected = self._config_entry.options.get(CONF_SILENT_DEVICES, [])
            default = [device_id for device_id in selected if device_id in devices]
            schema[vol.Optional(CONF_SILENT_DEVICES, default=default)] = cv.multi_select(devices)
        return vol.Schema(schema)

    def _silent_command_devices(self) -> dict[str, str]:
        """Return the names of the devices whose beep can be turned off, by device ID."""
        coordinator = self.hass.data.get(DOMAIN, {}).get(self._config_entry.entry_id)
        if coordinator is None:
            return {}
        return {
            device_id: device.name
            for device_id, device in (coordinator.data or {}).items()
            if coordinator.supports_silent_commands(device)
        }


class OAuth2FlowHandler(
    config_entry_oauth2_flow.AbstractOAuth2FlowHandler,
    domain=DOMAIN,
):
    """Config flow to handle Hisense AC Plugin OAuth2 authentication."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        super().__init__()
        self._reauth_entry: ConfigEntry | None = None

    @property
    def logger(self) -> logging.Logger:
        """Return logger."""
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict:
        """Extra data that needs to be appended to the authorize url."""
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        await self.async_set_unique_id(DOMAIN)
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self._credentials("user", user_input)

    async def async_step_reauth(self, entry_data: dict) -> FlowResult:
        """Allow migration from a rejected web client without deleting the entry."""
        self._reauth_entry = self._get_reauth_entry()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None) -> FlowResult:
        return await self._credentials("reauth_confirm", user_input)

    async def _credentials(self, step_id, user_input):
        errors = {}
        email = self._reauth_entry.data.get("email", "") if self._reauth_entry else ""
        if user_input is not None:
            if user_input.get("use_oauth"):
                self.flow_impl = HisenseOAuth2Implementation(self.hass)
                try:
                    url = await self.flow_impl.async_generate_authorize_url(self.flow_id)
                except Exception:
                    return self.async_abort(reason="authorize_url_fail")
                return self.async_external_step(step_id="auth", url=url)

            email = user_input.get("email", "").strip()
            password = user_input.get("password")
            if not email or not password:
                errors["base"] = "missing_credentials"
            else:
                try:
                    await ConnectLifeApi(email, password).login()
                except LifeConnectAuthError as err:
                    errors["base"] = (
                        "cannot_connect" if err.status in (408, 429) or (err.status or 0) >= 500
                        else "invalid_auth"
                    )
                except (LifeConnectError, aiohttp.ClientError, TimeoutError):
                    errors["base"] = "cannot_connect"
                else:
                    return self._finish({
                        "auth_method": "password", "email": email, "password": password
                    })

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({
                vol.Optional("email", default=email): str,
                vol.Optional("password"): str,
                vol.Optional("use_oauth", default=False): bool,
            }),
            description_placeholders={"oauth_callback_url": OAUTH2_CALLBACK_URL},
            errors=errors,
        )

    def _finish(self, data):
        if self._reauth_entry is not None:
            return self.async_update_reload_and_abort(self._reauth_entry, data=data)
        return self.async_create_entry(title="Hisense AC", data=data)

    async def async_oauth_create_entry(self, data: dict) -> FlowResult:
        return self._finish({
            **data, "auth_method": "oauth", "auth_implementation": DOMAIN, "implementation": DOMAIN
        })

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HisenseOptionsFlowHandler:
        """Get the options flow for this handler."""
        return HisenseOptionsFlowHandler(config_entry)
