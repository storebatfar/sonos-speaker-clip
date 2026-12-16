"""Announce-only media player for a single Sonos speaker."""

from __future__ import annotations

import asyncio
import contextlib

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from sonos_websocket import SonosWebsocket

from .const import CLOSE_TIMEOUT, CONF_HOUSEHOLD_ID, CONF_PLAYER_ID

PLATFORMS = [Platform.MEDIA_PLAYER]

type SonosSpeakerClipConfigEntry = ConfigEntry[SonosWebsocket]


async def async_setup_entry(
    hass: HomeAssistant, entry: SonosSpeakerClipConfigEntry
) -> bool:
    # The websocket connects on first send, so an offline speaker never blocks setup.
    entry.runtime_data = SonosWebsocket(
        entry.data[CONF_HOST],
        player_id=entry.data[CONF_PLAYER_ID],
        household_id=entry.data[CONF_HOUSEHOLD_ID],
        session=async_get_clientsession(hass, verify_ssl=False),
        timeout=3,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: SonosSpeakerClipConfigEntry
) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await entry.runtime_data.close()
    return unloaded
