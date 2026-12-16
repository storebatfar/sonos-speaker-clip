"""Tests for the announce-only media player."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import media_source
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, State
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)
from sonos_websocket.exception import SonosWebsocketError

from custom_components.sonos_speaker_clip.const import (
    CONF_HOUSEHOLD_ID,
    CONF_MODEL,
    CONF_PLAYER_ID,
    CONF_ROOM,
    DOMAIN,
)

PLAYER_ID = "RINCON_TEST0000000001400"
HOUSEHOLD_ID = "HHID_TEST"
ENTITY_ID = "media_player.test_room_play_1"
WEBSOCKET = "custom_components.sonos_speaker_clip.SonosWebsocket"
CLIP_OK = [{"success": True}, {"id": "clip-1", "status": "INACTIVE"}]


@pytest.fixture
def websocket_cls() -> Iterator[MagicMock]:
    with patch(WEBSOCKET) as cls:
        cls.return_value.send_command = AsyncMock(return_value=CLIP_OK)
        cls.return_value.close = AsyncMock()
        yield cls


@pytest.fixture
def websocket(websocket_cls: MagicMock) -> MagicMock:
    return websocket_cls.return_value


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test Room Play:1",
        unique_id=PLAYER_ID,
        data={
            CONF_HOST: "192.0.2.10",
            CONF_PLAYER_ID: PLAYER_ID,
            CONF_HOUSEHOLD_ID: HOUSEHOLD_ID,
            CONF_ROOM: "Test Room",
            CONF_MODEL: "Sonos Play:1",
        },
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await async_process_ha_core_config(hass, {"internal_url": "http://ha.local:8123"})
    assert await async_setup_component(hass, "media_source", {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _play(hass: HomeAssistant, media_id: str, **extra) -> None:
    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": ENTITY_ID,
            "media_content_type": "music",
            "media_content_id": media_id,
            **extra,
        },
        blocking=True,
    )


async def test_entity_created(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    websocket: MagicMock,
    websocket_cls: MagicMock,
) -> None:
    await _setup(hass, entry)

    state = hass.states.get(ENTITY_ID)
    websocket_cls.assert_called_once_with(
        "192.0.2.10",
        player_id=PLAYER_ID,
        household_id=HOUSEHOLD_ID,
        session=ANY,
    )
    assert state.state == "idle"
    assert state.attributes["volume_level"] == 0.4
    features = state.attributes["supported_features"]
    assert features & MediaPlayerEntityFeature.STOP
    assert features & MediaPlayerEntityFeature.MEDIA_ANNOUNCE
    websocket.send_command.assert_not_called()


async def test_setup_succeeds_when_speaker_unreachable(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    websocket.send_command.side_effect = SonosWebsocketError("offline")
    await _setup(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ENTITY_ID) is not None
    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3")


async def test_play_sends_clip_to_player_id(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    await _play(hass, "http://x/a.mp3", announce=True)

    websocket.send_command.assert_awaited_once_with(
        {
            "namespace": "audioClip:1",
            "command": "loadAudioClip",
            "playerId": PLAYER_ID,
            "householdId": HOUSEHOLD_ID,
        },
        {
            "name": "Home Assistant",
            "appId": "com.storebatfar.sonos_speaker_clip",
            "streamUrl": "http://x/a.mp3",
            "clipType": "CUSTOM",
            "priority": "HIGH",
            "volume": 40,
        },
    )


async def test_play_uses_extra_volume(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    await _play(hass, "http://x/a.mp3", extra={"volume": 65})

    assert websocket.send_command.await_args.args[1]["volume"] == 65


@pytest.mark.parametrize("volume", [150, -1, "loud", True])
async def test_play_rejects_bad_volume(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock, volume
) -> None:
    await _setup(hass, entry)

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3", extra={"volume": volume})

    websocket.send_command.assert_not_called()


async def test_play_tts_relative_url_with_query(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    with patch.object(
        media_source,
        "async_resolve_media",
        AsyncMock(
            return_value=media_source.PlayMedia(
                "/api/tts_proxy/abc.mp3?token=x", "audio/mpeg"
            )
        ),
    ):
        await _play(hass, "media-source://tts/cloud?message=hi")

    options = websocket.send_command.await_args.args[1]
    assert options["streamUrl"] == "http://ha.local:8123/api/tts_proxy/abc.mp3?token=x"


async def test_play_rejects_unsupported_format(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.flac")

    websocket.send_command.assert_not_called()


async def test_play_raises_on_rejected_clip(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)
    websocket.send_command.return_value = [
        {"success": False},
        {"errorCode": "ERROR_INVALID_PARAMETER"},
    ]

    with pytest.raises(HomeAssistantError, match="ERROR_INVALID_PARAMETER"):
        await _play(hass, "http://x/a.mp3")


async def test_stop_cancels_last_clip(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    websocket.send_command.reset_mock()

    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )

    websocket.send_command.assert_awaited_once_with(
        {
            "namespace": "audioClip:1",
            "command": "cancelAudioClip",
            "playerId": PLAYER_ID,
            "householdId": HOUSEHOLD_ID,
        },
        {"id": "clip-1"},
    )


async def test_stop_without_clip_is_noop(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )

    websocket.send_command.assert_not_called()


async def test_stop_tolerates_finished_clip(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    websocket.send_command.return_value = [
        {"success": False},
        {"errorCode": "ERROR_INVALID_OBJECT_ID"},
    ]

    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )

    websocket.send_command.reset_mock()
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )
    websocket.send_command.assert_not_called()


async def test_stop_raises_when_speaker_unreachable(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    websocket.send_command.side_effect = SonosWebsocketError("offline")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
        )


async def test_volume_set_persists(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    await hass.services.async_call(
        "media_player",
        "volume_set",
        {"entity_id": ENTITY_ID, "volume_level": 0.55},
        blocking=True,
    )

    assert hass.states.get(ENTITY_ID).attributes["volume_level"] == 0.55


async def test_volume_restored(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    mock_restore_cache(hass, [State(ENTITY_ID, "idle", {"volume_level": 0.7})])

    await _setup(hass, entry)

    assert hass.states.get(ENTITY_ID).attributes["volume_level"] == 0.7


async def test_unload_closes_websocket(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)

    assert await hass.config_entries.async_unload(entry.entry_id)

    websocket.close.assert_awaited_once()


async def test_play_and_stop_do_not_overlap(
    hass: HomeAssistant, entry: MockConfigEntry, websocket: MagicMock
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")

    release = asyncio.Event()
    entered = asyncio.Event()
    current = maximum = calls = 0

    async def send_command(header, options):
        nonlocal current, maximum, calls
        calls += 1
        current += 1
        maximum = max(maximum, current)
        try:
            if calls == 1:
                entered.set()
                await release.wait()
            return CLIP_OK
        finally:
            current -= 1

    websocket.send_command.side_effect = send_command

    play = hass.async_create_task(_play(hass, "http://x/b.mp3"))
    await entered.wait()
    stop = hass.async_create_task(
        hass.services.async_call(
            "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
        )
    )
    for _ in range(10):
        await asyncio.sleep(0)
    release.set()
    await asyncio.gather(play, stop)

    assert calls == 2
    assert maximum == 1
