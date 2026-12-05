# HA Youtube

YouTube playlists on your Home Assistant speakers. Two parts work together:

- **The server** (`server/`) lists a playlist, searches YouTube Music and downloads each song as
  an mp3. It runs on any machine on your network, on port 114.
- **The integration** (`custom_components/pytube_player/`) gives each speaker a
  `media_player.pytube_*` entity that plays a playlist on it one song at a time, and a dashboard
  card to pick playlists, search songs and see the queue.

The pyscript version this repository used to hold lives on the
[`pyscript`](https://github.com/kuteo-git/HA-Youtube/tree/pyscript) branch.

## Install

### The server

Needs Python 3.12, `ffmpeg` and Deno (yt-dlp uses Deno for YouTube's signature challenge).

```bash
git clone https://github.com/kuteo-git/HA-Youtube.git && cd HA-Youtube/server
uv venv --python 3.12 && uv pip install -r requirements.txt
PYTUBE_CACHE_DIR=/path/to/cache .venv/bin/python pytube_api.py
curl http://127.0.0.1:114/health
```

On macOS, `deploy/install-launchd.sh /path/to/cache` runs it under launchd, starting at login and
restarting if it exits. The log is `/tmp/ha-youtube.log`.

### The integration

In HACS, add `https://github.com/kuteo-git/HA-Youtube` as a custom repository of type
Integration, download **HA Youtube**, and restart Home Assistant.

Then add one entity per speaker to `configuration.yaml` and restart again:

```yaml
media_player:
  - platform: pytube_player
    name: Pytube Kitchen
    target: media_player.kitchen_speaker
    server: http://192.168.1.10:114
```

The integration's [README](custom_components/pytube_player/README.md) covers playing, the card and
the scripts that start a playlist.

## Development

```bash
server/.venv/bin/python server/tests/test_pytube_api.py
server/.venv/bin/python server/tests/test_pytube_playlist_swr.py
python -m pytest      # the integration, with pytest-homeassistant-custom-component installed
```
