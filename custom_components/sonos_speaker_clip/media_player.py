"""Announce-only media player entity."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    ATTR_MEDIA_EXTRA,
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    async_process_play_media_url,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from sonos_websocket.exception import SonosWebsocketError

from . import SonosSpeakerClipConfigEntry
from .const import (
    CLIP_FORMATS,
    CLOSE_TIMEOUT,
    CONF_HOUSEHOLD_ID,
    CONF_MODEL,
    CONF_PLAYER_ID,
    DEFAULT_VOLUME,
    DOMAIN,
)

APP_ID = "com.storebatfar.sonos_speaker_clip"
AUDIO_CLIP = "audioClip:1"
LOAD_CLIP = "loadAudioClip"
CANCEL_CLIP = "cancelAudioClip"


class _StaleReplyError(HomeAssistantError):
    """The reply belongs to an earlier command, so the socket was out of step."""


def _retrieve_exception(task: asyncio.Task[None]) -> None:
    if not task.cancelled():
        task.exception()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SonosSpeakerClipConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([SonosSpeakerClipPlayer(entry)])


class SonosSpeakerClipPlayer(MediaPlayerEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_state = MediaPlayerState.IDLE
    _attr_volume_level = DEFAULT_VOLUME
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
        | MediaPlayerEntityFeature.BROWSE_MEDIA
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.STOP
    )

    def __init__(self, entry: SonosSpeakerClipConfigEntry) -> None:
        self._websocket = entry.runtime_data
        self._player_id: str = entry.data[CONF_PLAYER_ID]
        self._household_id: str = entry.data[CONF_HOUSEHOLD_ID]
        self._last_clip_id: str | None = None
        self._cmd_ids = itertools.count(1)
        # send_command is send then receive on one socket; overlapping calls raise or cross replies.
        self._send_lock = asyncio.Lock()
        self._attr_unique_id = self._player_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._player_id)},
            manufacturer="Sonos",
            model=entry.data[CONF_MODEL],
            name=entry.title,
            configuration_url=f"http://{entry.data[CONF_HOST]}:1400/support/review",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            volume = last.attributes.get("volume_level")
            if isinstance(volume, int | float) and 0 <= volume <= 1:
                self._attr_volume_level = volume

    def _header(self, command: str) -> dict[str, str]:
        return {
            "namespace": AUDIO_CLIP,
            "command": command,
            "playerId": self._player_id,
            "householdId": self._household_id,
            "cmdId": str(next(self._cmd_ids)),
        }

    def _clip_volume(self, kwargs: dict[str, Any]) -> int:
        volume = kwargs.get(ATTR_MEDIA_EXTRA, {}).get("volume")
        if volume is None:
            return round(self.volume_level * 100)
        if isinstance(volume, bool) or not isinstance(volume, int | float):
            raise HomeAssistantError(f"Clip volume must be a number, got {volume!r}")
        if not 0 <= volume <= 100:
            raise HomeAssistantError(f"Clip volume must be 0-100, got {volume}")
        return round(volume)

    async def async_play_media(
        self, media_type: str, media_id: str, **kwargs: Any
    ) -> None:
        if media_source.is_media_source_id(media_id):
            media = await media_source.async_resolve_media(
                self.hass, media_id, self.entity_id
            )
            media_id = media.url
        url = async_process_play_media_url(self.hass, media_id)

        if PurePosixPath(urlparse(url).path).suffix.lower() not in CLIP_FORMATS:
            raise HomeAssistantError(
                f"Unsupported clip format, use one of {sorted(CLIP_FORMATS)}"
            )

        volume = self._clip_volume(kwargs)
        options = {
            "name": "Home Assistant",
            "appId": APP_ID,
            "streamUrl": url,
            "clipType": "CUSTOM",
            "priority": "HIGH",
            "volume": volume,
        }
        await self._async_send(LOAD_CLIP, options)

    async def async_media_stop(self) -> None:
        await self._async_send(CANCEL_CLIP)

    async def _async_send(
        self, command: str, options: dict[str, Any] | None = None
    ) -> None:
        await self._send_lock.acquire()
        try:
            # Eager start runs the exchange into its try/finally at once, so the lock
            # it releases can never be stranded by a cancel before it starts.
            exchange = self.hass.async_create_task(
                self._async_exchange(command, options), eager_start=True
            )
        except BaseException:
            self._send_lock.release()
            raise
        exchange.add_done_callback(_retrieve_exception)
        # A cancelled caller must not abandon a sent command, or its reply stays
        # buffered on the socket and the next command reads it.
        await asyncio.shield(exchange)

    async def _async_exchange(
        self, command: str, options: dict[str, Any] | None
    ) -> None:
        try:
            if command == CANCEL_CLIP:
                await self._async_cancel_last_clip()
                return
            header, body = await self._async_command(command, options)
            if not header.get("success"):
                raise HomeAssistantError(f"Clip rejected: {body.get('errorCode')}")
            self._last_clip_id = body.get("id")
        finally:
            self._send_lock.release()

    async def _async_cancel_last_clip(self) -> None:
        if self._last_clip_id is None:
            return
        options = {"id": self._last_clip_id}
        # Cancelling is idempotent, so a stale reply is worth one retry on a fresh
        # socket: this is the disarm path, and it should still land.
        try:
            await self._async_command(CANCEL_CLIP, options)
        except _StaleReplyError:
            await self._async_command(CANCEL_CLIP, options)
        self._last_clip_id = None

    async def _async_close(self) -> None:
        # aiohttp marks the socket closed before it waits for the peer, so cutting
        # the wait short still makes the next send reconnect.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await self._websocket.close()

    async def _async_command(
        self, command: str, options: dict[str, Any] | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        header = self._header(command)
        try:
            reply = await self._websocket.send_command(header, options)
        except SonosWebsocketError as err:
            await self._async_close()
            raise HomeAssistantError(f"Cannot reach the speaker: {err}") from err
        except (ValueError, TypeError, AttributeError, KeyError) as err:
            await self._async_close()
            raise HomeAssistantError(
                f"Unreadable reply from the speaker: {err}"
            ) from err
        if (
            not isinstance(reply, list)
            or len(reply) != 2
            or not all(isinstance(part, dict) for part in reply)
        ):
            await self._async_close()
            raise HomeAssistantError(f"Unexpected reply from the speaker to {command}")
        if (
            reply[0].get("response") != command
            or reply[0].get("cmdId", header["cmdId"]) != header["cmdId"]
        ):
            await self._async_close()
            raise _StaleReplyError(f"Out-of-step reply from the speaker to {command}")
        return reply[0], reply[1]

    async def async_set_volume_level(self, volume: float) -> None:
        self._attr_volume_level = volume
        self.async_write_ha_state()

    async def async_browse_media(
        self,
        media_content_type: str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: item.media_content_type.startswith("audio/"),
        )
