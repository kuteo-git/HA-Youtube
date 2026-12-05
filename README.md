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

| Setting | Default | |
|---|---|---|
| `PYTUBE_CACHE_DIR` | `server/pytube_cache` | where songs are kept |
| `PYTUBE_CACHE_BUDGET_GB` | `10` | when a download takes the songs past this, the songs played longest ago are deleted. Downloads that stopped writing an hour ago go too. Nothing else in the folder is touched |
| `PYTUBE_HOST`, `PYTUBE_PORT` | `0.0.0.0`, `114` | |
| `PYTUBE_COOKIES` | `cookies.txt` | a Netscape cookie file YouTube is asked with, when it exists |

### The integration

In HACS, add `https://github.com/kuteo-git/HA-Youtube` as a custom repository of type
Integration, download **HA Youtube**, and restart Home Assistant.

Then Settings > Devices & services > Add integration > **HA Youtube**: type the server's address
(`http://<server>:114`), and add each speaker on the integration's page.

The integration's [README](custom_components/pytube_player/README.md) covers setup, playing, the
card and the scripts that start a playlist. [docs/openapi.yaml](docs/openapi.yaml) describes the
server's HTTP API.

## Development

```bash
cd server && .venv/bin/python -m pytest      # the server: contract tests over HTTP, and unit tests
cd .. && python -m pytest                     # the integration, with pytest-homeassistant-custom-component
```
