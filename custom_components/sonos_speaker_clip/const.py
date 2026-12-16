"""Constants for Sonos Speaker Clip."""

from __future__ import annotations

DOMAIN = "sonos_speaker_clip"

CONF_PLAYER_ID = "player_id"
CONF_HOUSEHOLD_ID = "household_id"
CONF_ROOM = "room"
CONF_MODEL = "model"

DEFAULT_VOLUME = 0.4
CLOSE_TIMEOUT = 1.0
CLIP_FORMATS = frozenset({".mp3", ".wav"})
