"""Read a Sonos speaker's identity from its local device description."""

from __future__ import annotations

from dataclasses import dataclass
from xml.etree import ElementTree as ET

import aiohttp

_NS = {"u": "urn:schemas-upnp-org:device-1-0"}
_RINCON_PREFIX = "uuid:RINCON_"
_TIMEOUT = aiohttp.ClientTimeout(total=5)


class NotSonosError(Exception):
    """The host answered, but it is not a Sonos speaker."""


class CannotConnectError(Exception):
    """The host could not be reached."""


@dataclass(frozen=True)
class SpeakerInfo:
    player_id: str
    room: str
    model: str


def parse_device_description(xml: str) -> SpeakerInfo:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as err:
        raise NotSonosError("Device description is not valid XML") from err

    device = root.find("u:device", _NS)
    if device is None:
        raise NotSonosError("Device description has no root device")

    # Only the root device's own children: a stereo pair's sub-devices
    # (_MR, _MS) carry their own UDN and room name.
    udn = device.findtext("u:UDN", default="", namespaces=_NS).strip()
    if not udn.startswith(_RINCON_PREFIX):
        raise NotSonosError(f"Unexpected UDN: {udn!r}")

    return SpeakerInfo(
        player_id=udn.removeprefix("uuid:"),
        room=device.findtext("u:roomName", default="", namespaces=_NS).strip(),
        model=device.findtext("u:modelName", default="", namespaces=_NS).strip(),
    )


async def async_fetch_speaker_info(
    session: aiohttp.ClientSession, host: str
) -> SpeakerInfo:
    url = f"http://{host}:1400/xml/device_description.xml"
    try:
        async with session.get(url, timeout=_TIMEOUT) as response:
            response.raise_for_status()
            xml = await response.text()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CannotConnectError(f"Cannot reach {host}") from err
    return parse_device_description(xml)
