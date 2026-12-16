"""Tests for the announce-only media player."""

from __future__ import annotations

import asyncio
import gc
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from aiohttp import WSMessage, WSMsgType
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
from sonos_websocket import SonosWebsocket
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


def _reply(command: str, success: bool = True, **body: Any) -> list[dict]:
    return [{"response": command, "success": success}, body]


async def _echo(header: dict, options: dict) -> list[dict]:
    if header["command"] == "loadAudioClip":
        return _reply("loadAudioClip", id="clip-1", status="INACTIVE")
    return _reply(header["command"])


@pytest.fixture
def websocket_cls() -> Iterator[MagicMock]:
    with patch(WEBSOCKET) as cls:
        cls.return_value.send_command = AsyncMock(side_effect=_echo)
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
        timeout=3,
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
            "cmdId": "1",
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
    websocket.send_command.side_effect = None
    websocket.send_command.return_value = _reply(
        "loadAudioClip", False, errorCode="ERROR_INVALID_PARAMETER"
    )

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
            "cmdId": "2",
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
    websocket.send_command.side_effect = None
    websocket.send_command.return_value = _reply(
        "cancelAudioClip", False, errorCode="ERROR_INVALID_OBJECT_ID"
    )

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

    websocket.send_command.side_effect = _echo
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )
    assert websocket.send_command.await_args.args[1] == {"id": "clip-1"}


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
            return await _echo(header, options)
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


class FakeSpeaker:
    """Stands in for the speaker behind a real SonosWebsocket."""

    def __init__(self) -> None:
        self.sent: list[list[dict]] = []
        self.sockets: list[FakeSocket] = []
        self.replies: list[Any] = []
        self.gate: asyncio.Event | None = None
        self.waiting = asyncio.Event()
        self.hang_on_close = False
        self.before_reply: list[list[dict]] = []
        self._clips = 0

    def reply_to(self, payload: list[dict]) -> Any:
        if self.replies:
            return self.replies.pop(0)
        command = payload[0]["command"]
        header = {
            "namespace": "audioClip:1",
            "householdId": HOUSEHOLD_ID,
            "playerId": PLAYER_ID,
            "response": command,
            "success": True,
            "type": "audioClip",
            "cmdId": payload[0].get("cmdId"),
        }
        if command == "loadAudioClip":
            self._clips += 1
            return [header, {"id": f"clip-{self._clips}", "status": "INACTIVE"}]
        return [header, {}]


class FakeSocket:
    def __init__(self, speaker: FakeSpeaker) -> None:
        self._speaker = speaker
        self._inbox: asyncio.Queue[WSMessage] = asyncio.Queue()
        self.closed = False

    async def send_json(self, payload: list[dict]) -> None:
        self._speaker.sent.append(payload)
        while self._speaker.before_reply:
            early = self._speaker.before_reply.pop(0)
            self._inbox.put_nowait(WSMessage(WSMsgType.TEXT, json.dumps(early), None))
        reply = self._speaker.reply_to(payload)
        if isinstance(reply, WSMessage):
            self._inbox.put_nowait(reply)
            return
        data = reply if isinstance(reply, str) else json.dumps(reply)
        self._inbox.put_nowait(WSMessage(WSMsgType.TEXT, data, None))

    async def receive(self) -> WSMessage:
        if (gate := self._speaker.gate) is not None:
            self._speaker.gate = None
            self._speaker.waiting.set()
            await gate.wait()
        return await self._inbox.get()

    async def close(self) -> None:
        self.closed = True
        if self._speaker.hang_on_close:
            await asyncio.Event().wait()


@pytest.fixture
def speaker() -> Iterator[FakeSpeaker]:
    fake = FakeSpeaker()

    async def connect(self: SonosWebsocket) -> None:
        socket = FakeSocket(fake)
        fake.sockets.append(socket)
        self.ws = socket

    with (
        patch.object(SonosWebsocket, "connect", connect),
        patch("custom_components.sonos_speaker_clip.media_player.DRAIN_TIMEOUT", 0.05),
    ):
        yield fake


def _sent(speaker: FakeSpeaker) -> list[tuple[str, dict]]:
    return [(header["command"], options) for header, options in speaker.sent]


async def _stop(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "media_player", "media_stop", {"entity_id": ENTITY_ID}, blocking=True
    )


async def test_cancelled_play_keeps_socket_in_sync(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.gate = release = asyncio.Event()

    play = asyncio.ensure_future(_play(hass, "http://x/a.mp3"))
    await speaker.waiting.wait()
    play.cancel()
    with pytest.raises(asyncio.CancelledError):
        await play
    release.set()

    await _stop(hass)
    await _play(hass, "http://x/b.mp3")
    await _stop(hass)

    assert [command for command, _ in _sent(speaker)] == [
        "loadAudioClip",
        "cancelAudioClip",
        "loadAudioClip",
        "cancelAudioClip",
    ]
    assert _sent(speaker)[1][1] == {"id": "clip-1"}
    assert _sent(speaker)[3][1] == {"id": "clip-2"}
    assert len(speaker.sockets) == 1


async def test_cancelled_play_failure_is_retrieved(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    speaker: FakeSpeaker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _setup(hass, entry)
    speaker.gate = release = asyncio.Event()
    speaker.replies = ["not json"]

    play = asyncio.ensure_future(_play(hass, "http://x/a.mp3"))
    await speaker.waiting.wait()
    play.cancel()
    with pytest.raises(asyncio.CancelledError):
        await play
    release.set()
    await hass.async_block_till_done()
    del play
    gc.collect()
    await asyncio.sleep(0)

    assert "never retrieved" not in caplog.text
    assert speaker.sockets[0].closed


async def test_mismatched_reply_closes_socket(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.replies = [
        [{"response": "cancelAudioClip", "success": True}, {"id": "stale"}]
    ]

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3")
    assert speaker.sockets[0].closed

    await _play(hass, "http://x/b.mp3")
    await _stop(hass)

    assert len(speaker.sockets) == 2
    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "clip-1"})


@pytest.mark.parametrize(
    "reply",
    [
        [{"success": True}],
        [{"response": "loadAudioClip", "success": True}, "clip-1"],
        {"response": "loadAudioClip"},
        "not json",
    ],
)
async def test_malformed_reply_raises_ha_error(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker, reply
) -> None:
    await _setup(hass, entry)
    speaker.replies = [reply]

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3")
    assert speaker.sockets[0].closed


async def test_stop_waits_for_inflight_play(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.gate = release = asyncio.Event()

    play = hass.async_create_task(_play(hass, "http://x/a.mp3"))
    await speaker.waiting.wait()
    stop = hass.async_create_task(_stop(hass))
    for _ in range(10):
        await asyncio.sleep(0)
    release.set()
    await asyncio.gather(play, stop)

    assert _sent(speaker) == [
        ("loadAudioClip", ANY),
        ("cancelAudioClip", {"id": "clip-1"}),
    ]


def _stale(command: str, **body: Any) -> list[dict]:
    return [{"response": command, "success": True, "cmdId": "999"}, body]


async def test_command_ids_increase(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)

    await _play(hass, "http://x/a.mp3")
    await _stop(hass)
    await _play(hass, "http://x/b.mp3")

    assert [header["cmdId"] for header, _ in speaker.sent] == ["1", "2", "3"]


async def test_stale_reply_to_play_closes_socket(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.replies = [_stale("loadAudioClip", id="old-clip")]

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3")
    assert speaker.sockets[0].closed

    await _play(hass, "http://x/b.mp3")
    await _stop(hass)

    assert len(speaker.sockets) == 2
    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "clip-1"})


async def test_stop_retries_once_after_stale_reply(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    speaker.replies = [_stale("loadAudioClip", id="clip-2")]

    await _stop(hass)

    assert _sent(speaker)[1:] == [
        ("cancelAudioClip", {"id": "clip-1"}),
        ("cancelAudioClip", {"id": "clip-2"}),
    ]
    assert speaker.sockets[0].closed
    assert len(speaker.sockets) == 2
    await _stop(hass)
    assert len(speaker.sent) == 3


async def test_stop_gives_up_after_two_stale_replies(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    speaker.replies = [_stale("cancelAudioClip"), _stale("cancelAudioClip")]

    with pytest.raises(HomeAssistantError):
        await _stop(hass)

    await _stop(hass)
    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "clip-1"})
    assert len(speaker.sent) == 4


async def test_close_wait_is_bounded(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.hang_on_close = True
    speaker.replies = [_stale("loadAudioClip")]

    try:
        with patch(
            "custom_components.sonos_speaker_clip.media_player.CLOSE_TIMEOUT", 0.05
        ):
            async with asyncio.timeout(2):
                with pytest.raises(HomeAssistantError):
                    await _play(hass, "http://x/a.mp3")
    finally:
        speaker.hang_on_close = False

    await _play(hass, "http://x/b.mp3")
    assert len(speaker.sockets) == 2


async def test_unload_close_wait_is_bounded(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    speaker.hang_on_close = True

    with patch("custom_components.sonos_speaker_clip.CLOSE_TIMEOUT", 0.05):
        async with asyncio.timeout(2):
            assert await hass.config_entries.async_unload(entry.entry_id)

    assert speaker.sockets[0].closed


async def test_play_reads_past_a_stale_reply(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.before_reply = [_stale("loadAudioClip", id="late-clip")]

    await _play(hass, "http://x/a.mp3")
    await _stop(hass)

    assert len(speaker.sockets) == 1
    assert not speaker.sockets[0].closed
    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "clip-1"})


async def test_stop_also_cancels_a_clip_found_in_a_stale_reply(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    speaker.before_reply = [_stale("loadAudioClip", id="late-clip")]

    await _stop(hass)

    assert _sent(speaker)[1:] == [
        ("cancelAudioClip", {"id": "clip-1"}),
        ("cancelAudioClip", {"id": "late-clip"}),
    ]
    await _stop(hass)
    assert len(speaker.sent) == 3


async def test_numeric_cmd_id_echo_is_accepted(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.replies = [
        [{"response": "loadAudioClip", "success": True, "cmdId": 1}, {"id": "clip-9"}]
    ]

    await _play(hass, "http://x/a.mp3")
    await _stop(hass)

    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "clip-9"})


async def test_stop_retries_when_socket_closes_after_a_stale_reply(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    await _play(hass, "http://x/a.mp3")
    speaker.before_reply = [_stale("loadAudioClip", id="clip-2")]
    speaker.replies = [WSMessage(WSMsgType.CLOSED, None, None)]

    await _stop(hass)

    assert speaker.sockets[0].closed
    assert len(speaker.sockets) == 2
    assert _sent(speaker)[1:] == [
        ("cancelAudioClip", {"id": "clip-1"}),
        ("cancelAudioClip", {"id": "clip-2"}),
    ]


async def test_clip_in_the_last_stale_reply_is_recorded(
    hass: HomeAssistant, entry: MockConfigEntry, speaker: FakeSpeaker
) -> None:
    await _setup(hass, entry)
    speaker.before_reply = [
        _stale("loadAudioClip", id=f"late-{n}") for n in range(1, 5)
    ]

    with pytest.raises(HomeAssistantError):
        await _play(hass, "http://x/a.mp3")
    await _stop(hass)

    assert _sent(speaker)[-1] == ("cancelAudioClip", {"id": "late-4"})
