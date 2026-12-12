"""OAuth2 implementation for Hisense AC Plugin."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, cast

import aiohttp
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.const import CONF_CLIENT_ID, CONF_CLIENT_SECRET

from .const import DOMAIN, OAUTH2_AUTHORIZE, OAUTH2_TOKEN, CLIENT_ID, CLIENT_SECRET

_LOGGER = logging.getLogger(__name__)

OAUTH2_CALLBACK_URL = "http://homeassistant.local:8123/auth/external/callback"

class OAuth2Session:
    """OAuth2 session handler."""

    def __init__(
        self,
        hass: HomeAssistant,
        oauth2_implementation: HisenseOAuth2Implementation,
        entry,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.oauth2_implementation = oauth2_implementation
        self.token = dict(entry.data.get("token", {}))
        self.session = aiohttp.ClientSession()
        self._lock = asyncio.Lock()

    async def async_ensure_token_valid(self, *, force=False) -> None:
        """Serialize refreshes and persist rotated credentials in the same entry."""
        async with self._lock:
            if not force and self.token.get("access_token") and not self._is_token_expired():
                return
            if not self.token.get("refresh_token"):
                raise ConfigEntryAuthFailed("Missing ConnectLife refresh token")
            try:
                refreshed = await self.oauth2_implementation.async_refresh_token(self.token)
            except aiohttp.ClientError as err:
                if getattr(err, "status", None) in (400, 401, 403):
                    raise ConfigEntryAuthFailed("ConnectLife rejected OAuth refresh") from err
                raise
            if not refreshed.get("access_token"):
                raise ConfigEntryAuthFailed("Missing ConnectLife access token")
            self.token = {**self.token, **refreshed}
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, "token": self.token}
            )

    def _is_token_expired(self) -> bool:
        """Check if token is expired."""
        expires_at = self.token.get("expires_at")
        if not expires_at:
            expires_in = self.token.get("expires_in", 0)
            if expires_in:
                self.token["expires_at"] = time.time() + expires_in
                return False
            return True
        return time.time() >= expires_at - 300  # Refresh 5 minutes before expiry

    async def async_get_access_token(self) -> str:
        """Get the access token."""
        await self.async_ensure_token_valid()
        return self.token["access_token"]

    async def close(self) -> None:
        """Close the session."""
        if not self.session.closed:
            await self.session.close()

class HisenseOAuth2Implementation(config_entry_oauth2_flow.LocalOAuth2Implementation):
    """Hisense OAuth2 implementation."""

    def __init__(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Initialize Hisense OAuth2 implementation."""
        super().__init__(
            hass=hass,
            domain=DOMAIN,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            authorize_url=OAUTH2_AUTHORIZE,
            token_url=OAUTH2_TOKEN,
        )
        _LOGGER.debug(
            "Initialized OAuth2 implementation with authorize_url: %s, token_url: %s",
            OAUTH2_AUTHORIZE,
            OAUTH2_TOKEN,
        )

    @property
    def redirect_uri(self) -> str:
        """Return the redirect uri."""
        return OAUTH2_CALLBACK_URL

    @property
    def name(self) -> str:
        """Name of the implementation."""
        return "Hisense AC"

    async def _token_request(self, data: dict) -> dict:
        """Make a token request."""
        _LOGGER.debug("Making token request with data: %s", {
            k: '***' if k in ('code', 'client_secret', 'refresh_token') else v 
            for k, v in data.items()
        })

        data["redirect_uri"] = self.redirect_uri
        response = await super()._token_request(data)
        
        # Add expires_at to the token response
        if "expires_in" in response and "expires_at" not in response:
            response["expires_at"] = time.time() + int(response["expires_in"])
        
        _LOGGER.debug("Token request successful, response: %s", {
            k: '***' if k in ('access_token', 'refresh_token') else v 
            for k, v in response.items()
        })
        
        return response

    async def async_refresh_token(self, token: dict) -> dict:
        """Refresh tokens."""
        _LOGGER.debug("Refreshing token...")
        
        refresh_token = token.get("refresh_token")
        if not refresh_token:
            raise ValueError("No refresh token available")

        new_token = await self._token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": refresh_token,
            }
        )

        _LOGGER.debug("Token refreshed successfully")
        return new_token

    async def async_generate_authorize_url(self, flow_id: str) -> str:
        """Generate authorization url."""
        url = await super().async_generate_authorize_url(flow_id)
        _LOGGER.debug("Generated authorization URL: %s", url)
        return url

    async def async_resolve_external_data(self, external_data: Any) -> dict:
        """Resolve the authorization code to tokens."""
        _LOGGER.debug("Resolving external data: %s", {
            k: '***' if k in ('code', 'state') else v 
            for k, v in (external_data if isinstance(external_data, dict) else {}).items()
        })
        return await super().async_resolve_external_data(external_data)
