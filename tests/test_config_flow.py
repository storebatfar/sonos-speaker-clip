"""Tests for the config flow."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from sonos_websocket.exception import SonosWebsocketError

from custom_components.sonos_speaker_clip.api import (
    CannotConnectError,
    NotSonosError,
    SpeakerInfo,
)
from custom_components.sonos_speaker_clip.const import (
    CONF_HOUSEHOLD_ID,
    CONF_MODEL,
    CONF_PLAYER_ID,
    CONF_ROOM,
    DOMAIN,
)

PLAYER_ID = "RINCON_TEST0000000001400"
HOST = "192.0.2.10"
INFO = SpeakerInfo(player_id=PLAYER_ID, room="Test Room", model="Sonos Play:1")

FETCH = "custom_components.sonos_speaker_clip.config_flow.async_fetch_speaker_info"
WEBSOCKET = "custom_components.sonos_speaker_clip.config_flow.SonosWebsocket"
SETUP = "custom_components.sonos_speaker_clip.async_setup_entry"


@pytest.fixture
def fetch() -> Iterator[AsyncMock]:
    with patch(FETCH, AsyncMock(return_value=INFO)) as mock:
        yield mock


@pytest.fixture
def websocket() -> Iterator[MagicMock]:
    with patch(WEBSOCKET) as cls:
        cls.return_value.get_household_id = AsyncMock(return_value="HHID_TEST")
        cls.return_value.close = AsyncMock()
        yield cls


@pytest.fixture(autouse=True)
def setup_entry() -> Iterator[AsyncMock]:
    with patch(SETUP, AsyncMock(return_value=True)) as mock:
        yield mock


async def _submit(hass: HomeAssistant, user_input: dict):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def test_user_flow_creates_entry(hass: HomeAssistant, fetch, websocket) -> None:
    result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Room Play:1"
    assert result["data"] == {
        "host": HOST,
        CONF_PLAYER_ID: PLAYER_ID,
        CONF_HOUSEHOLD_ID: "HHID_TEST",
        CONF_ROOM: "Test Room",
        CONF_MODEL: "Sonos Play:1",
    }
    assert result["result"].unique_id == PLAYER_ID
    websocket.return_value.close.assert_awaited_once()


async def test_user_flow_custom_name(hass: HomeAssistant, fetch, websocket) -> None:
    result = await _submit(hass, {"host": HOST, "name": "Garage højre"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Garage højre"


async def test_default_title_without_room(hass: HomeAssistant, websocket) -> None:
    info = SpeakerInfo(player_id=PLAYER_ID, room="", model="Sonos One")
    with patch(FETCH, AsyncMock(return_value=info)):
        result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "One"


async def test_cannot_connect_http(hass: HomeAssistant, websocket) -> None:
    with patch(FETCH, AsyncMock(side_effect=CannotConnectError)):
        result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_cannot_connect_websocket(hass: HomeAssistant, fetch, websocket) -> None:
    websocket.return_value.get_household_id.side_effect = SonosWebsocketError

    result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    websocket.return_value.close.assert_awaited_once()


async def test_not_sonos(hass: HomeAssistant, websocket) -> None:
    with patch(FETCH, AsyncMock(side_effect=NotSonosError)):
        result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_sonos"}


async def test_duplicate_aborts(hass: HomeAssistant, fetch, websocket) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=PLAYER_ID, data={"host": "192.0.2.99"}
    )
    entry.add_to_hass(hass)

    result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == HOST
    websocket.assert_not_called()


@pytest.mark.parametrize(
    ("fetch_error", "household_error"),
    [
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), None),
        (None, ValueError("not enough values to unpack")),
    ],
)
async def test_unreadable_speaker_reply_is_cannot_connect(
    hass: HomeAssistant, websocket, fetch_error, household_error
) -> None:
    websocket.return_value.get_household_id.side_effect = household_error
    with patch(FETCH, AsyncMock(return_value=INFO, side_effect=fetch_error)):
        result = await _submit(hass, {"host": HOST})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
