"""Tests for reading speaker identity from the local device description."""

from __future__ import annotations

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sonos_speaker_clip.api import (
    CannotConnectError,
    NotSonosError,
    SpeakerInfo,
    async_fetch_speaker_info,
    parse_device_description,
)

DESCRIPTION = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>urn:schemas-upnp-org:device:ZonePlayer:1</deviceType>
    <friendlyName>192.0.2.10 - Sonos Play:1</friendlyName>
    <manufacturer>Sonos, Inc.</manufacturer>
    <roomName>Test Room</roomName>
    <modelName>Sonos Play:1</modelName>
    <UDN>uuid:RINCON_TEST0000000001400</UDN>
    <deviceList>
      <device>
        <deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
        <friendlyName>192.0.2.10 - Sonos Play:1 Media Server</friendlyName>
        <modelName>Sonos Play:1</modelName>
        <UDN>uuid:RINCON_TEST0000000001400_MS</UDN>
      </device>
      <device>
        <deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
        <friendlyName>Test Room - Sonos Play:1 Media Renderer</friendlyName>
        <roomName>Renderer Room</roomName>
        <modelName>Sonos Play:1</modelName>
        <UDN>uuid:RINCON_TEST0000000001400_MR</UDN>
      </device>
    </deviceList>
  </device>
</root>
"""

NON_SONOS = DESCRIPTION.replace(
    "uuid:RINCON_TEST0000000001400</UDN>\n    <deviceList>",
    "uuid:abc</UDN>\n    <deviceList>",
)

URL = "http://192.0.2.10:1400/xml/device_description.xml"


def test_parse_reads_root_device() -> None:
    assert parse_device_description(DESCRIPTION) == SpeakerInfo(
        "RINCON_TEST0000000001400", "Test Room", "Sonos Play:1"
    )


def test_parse_rejects_non_sonos() -> None:
    assert "uuid:abc" in NON_SONOS
    with pytest.raises(NotSonosError):
        parse_device_description(NON_SONOS)


def test_parse_rejects_non_xml() -> None:
    with pytest.raises(NotSonosError):
        parse_device_description("<html>not a speaker")


async def test_fetch_reads_speaker(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(URL, text=DESCRIPTION)
    info = await async_fetch_speaker_info(async_get_clientsession(hass), "192.0.2.10")
    assert info == SpeakerInfo("RINCON_TEST0000000001400", "Test Room", "Sonos Play:1")


async def test_fetch_maps_connection_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(URL, exc=aiohttp.ClientError())
    with pytest.raises(CannotConnectError):
        await async_fetch_speaker_info(async_get_clientsession(hass), "192.0.2.10")


async def test_fetch_maps_timeout(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(URL, exc=TimeoutError())
    with pytest.raises(CannotConnectError):
        await async_fetch_speaker_info(async_get_clientsession(hass), "192.0.2.10")
