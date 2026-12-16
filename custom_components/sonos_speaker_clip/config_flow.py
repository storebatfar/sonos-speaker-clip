"""Config flow for Sonos Speaker Clip."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from sonos_websocket import SonosWebsocket
from sonos_websocket.exception import SonosWebsocketError

from .api import CannotConnectError, NotSonosError, async_fetch_speaker_info
from .const import (
    CONF_HOUSEHOLD_ID,
    CONF_MODEL,
    CONF_PLAYER_ID,
    CONF_ROOM,
    DOMAIN,
)

_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Optional(CONF_NAME): str,
    }
)


class SonosSpeakerClipConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                info = await async_fetch_speaker_info(
                    async_get_clientsession(self.hass), host
                )
                await self.async_set_unique_id(info.player_id)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                household_id = await self._async_get_household_id(host)
            except NotSonosError:
                errors["base"] = "not_sonos"
            except (
                CannotConnectError,
                SonosWebsocketError,
                ValueError,
                TypeError,
                AttributeError,
            ):
                errors["base"] = "cannot_connect"
            else:
                model = info.model.removeprefix("Sonos ")
                title = user_input.get(CONF_NAME) or f"{info.room} {model}".strip()
                return self.async_create_entry(
                    title=title,
                    data={
                        CONF_HOST: host,
                        CONF_PLAYER_ID: info.player_id,
                        CONF_HOUSEHOLD_ID: household_id,
                        CONF_ROOM: info.room,
                        CONF_MODEL: info.model,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_USER_SCHEMA, user_input),
            errors=errors,
        )

    async def _async_get_household_id(self, host: str) -> str:
        # The speaker's websocket uses a self-signed certificate.
        websocket = SonosWebsocket(
            host, session=async_get_clientsession(self.hass, verify_ssl=False)
        )
        try:
            return await websocket.get_household_id()
        finally:
            await websocket.close()
