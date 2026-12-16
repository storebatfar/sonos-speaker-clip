# Sonos Speaker Clip

A Home Assistant integration that turns **one Sonos speaker** into an
announcement-only media player, using the speaker's own local API.

It exists for one thing the built-in Sonos integration can't do: speak through
a **single speaker inside a stereo pair** (or a surround/sub setup). Home
Assistant only sees a pair as one player, its left speaker, so an announcement
always comes out of the left speaker or both. This integration addresses the
speaker you choose, for example the right one standing next to the front door.

It works for ordinary, unpaired speakers too.

> Not affiliated with, endorsed by, or supported by Sonos, Inc.

## What it does

- Plays **audio clips** (TTS, chimes, MP3/WAV files) on one speaker.
- Music playing on that speaker **dips during the clip and comes back by
  itself**. This is Sonos's own announcement behaviour, so there's no
  snapshot/restore.
- A new clip **interrupts** one that's still playing; clips don't queue.
- **Stop** cancels the clip that's playing.
- Everything stays on your network: no Sonos account and no cloud.

It does not play music, join groups or control transport. Keep using the
built-in Sonos integration for that.

## Requirements

- A Sonos speaker on S2 firmware (the local API needs it).
- The speaker's IP address. **Give it a fixed address in your router**: the
  integration talks to that IP. If the address does change, add the speaker
  again with the new IP and the existing entry is updated.
- Home Assistant must be able to reach the speaker on ports 1400 and 1443, and
  the speaker must be able to reach Home Assistant's internal URL (it fetches
  the audio from there).

## Installation

1. In Home Assistant, open **Settings → Marketplace**, choose **Add from link**
   and add `https://github.com/storebatfar/sonos-speaker-clip` as an
   integration.
2. Install **Sonos Speaker Clip** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Sonos Speaker
   Clip** and enter the speaker's IP address. You can give it a name, such as
   "Garage right".

To find the IP of a speaker that's part of a pair, open the Sonos app and go to
**Settings → System → About My System**. Every speaker in the pair is listed
with its own IP address.

## Usage

Speak with the normal `tts.speak` action:

```yaml
action: tts.speak
target:
  entity_id: tts.google_cloud
data:
  media_player_entity_id: media_player.garage_right
  message: "The alarm is armed"
```

Or play a file with a per-clip volume (0–100):

```yaml
action: media_player.play_media
target:
  entity_id: media_player.garage_right
data:
  media_content_type: music
  media_content_id: media-source://media_source/local/doorbell.mp3
  extra:
    volume: 50
```

Stop the clip that's playing:

```yaml
action: media_player.media_stop
target:
  entity_id: media_player.garage_right
```

### Volume

The entity's volume slider sets the **default announcement volume** (40 % to
start with). It doesn't change the speaker's music volume. `extra.volume` on a
single `play_media` call overrides it for that clip.

### Formats

Only MP3 and WAV are supported, the same limit as the built-in Sonos
integration's announcements.

## How it works

The integration reads the speaker's ID from
`http://<ip>:1400/xml/device_description.xml` and sends Sonos's
`audioClip:1 loadAudioClip` command over the local websocket
(`wss://<ip>:1443/websocket/api`), addressed to that speaker's ID. It uses the
`sonos-websocket` library that ships with Home Assistant, so it installs no
extra packages.

## License

MIT
