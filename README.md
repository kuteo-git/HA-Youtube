# HA Youtube

Play YouTube playlists on the speakers Home Assistant already knows: Google Cast and Nest speakers,
or a PHICOMM R1. Each speaker gets a `media_player` that plays a playlist one song at a time. A
dashboard card picks the speaker, plays a playlist with one tap, searches songs and shows the queue.

![The card playing a playlist, and its playlist editor](https://raw.githubusercontent.com/kuteo-git/HA-Youtube/main/docs/card.png)

It has two parts:

- **The server** (`server/`). It lists a playlist, searches YouTube Music and downloads each song
  as an mp3. It runs on any always-on machine on your network, on port 114.
- **The integration** (`custom_components/pytube_player/`). You install it in Home Assistant
  through HACS. It plays each song on the speaker and serves the card.

## What you need

- Home Assistant 2025.1 or newer, with [HACS](https://hacs.xyz).
- A machine that stays on, such as a Mac mini or a Linux box. It needs Python 3.12, `ffmpeg`,
  [uv](https://docs.astral.sh/uv/) and [Deno](https://deno.com). yt-dlp runs YouTube's signature
  check in Deno.
- Speakers that Home Assistant can play a URL on. A Google Cast or Nest speaker works as it is. A
  PHICOMM R1 needs the [xiaozhi-android](https://github.com/kuteo-git/xiaozhi-android) app and its
  `r1_player` integration, which adds `media_player.r1_direct`.

## Setup

### 1. Run the server

On macOS with Homebrew:

```bash
brew install uv ffmpeg deno
git clone https://github.com/kuteo-git/HA-Youtube.git
cd HA-Youtube/server
uv venv --python 3.12 && uv pip install -r requirements.txt
PYTUBE_CACHE_DIR=~/ha-youtube-cache .venv/bin/python pytube_api.py
```

On Linux, install `ffmpeg`, uv and Deno with your package manager or their install scripts, then
run the last four lines.

From another terminal, check that it answers:

```bash
curl http://127.0.0.1:114/health
# {"cache_directory": "...", "directory_exists": true, "service": "HA Youtube", "status": "healthy"}
```

To keep it running on macOS, stop it with Ctrl+C and run:

```bash
../deploy/install-launchd.sh ~/ha-youtube-cache
```

launchd then starts it at login, and again if it exits. The log is `/tmp/ha-youtube.log`. On Linux,
run `pytube_api.py` under systemd or another service manager.

### 2. Install the integration

1. In Home Assistant, open HACS, then the menu at the top right, then **Custom repositories**.
2. Add `https://github.com/kuteo-git/HA-Youtube` with the type **Integration**.
3. Search HACS for **HA Youtube**, download it, and restart Home Assistant.

### 3. Connect it to the server

1. Go to **Settings > Devices & services > Add integration** and pick **HA Youtube**.
2. Type the server's address with its port, such as `http://192.168.1.10:114`. Use the machine's
   LAN address, not `127.0.0.1`. The integration refuses an address where no HA Youtube server
   answers.

### 4. Add your speakers

On the HA Youtube integration's page, press **Add speaker** once per speaker. Give it a name and pick
the speaker it plays on. "Pytube Kitchen" becomes `media_player.pytube_kitchen`.

A Cast speaker downloads each song from Home Assistant, so Home Assistant needs a local URL the
speaker can reach. Set it under **Settings > System > Network**.

### 5. Add the card

Edit a dashboard, press **Add card** and pick **Pytube Player**, or paste this YAML into a manual
card:

```yaml
type: custom:pytube-player-card
speakers:
  - { entity: media_player.pytube_kitchen, name: Kitchen }
  - { entity: media_player.pytube_bedroom, name: Bedroom }
```

The integration registers the card's JavaScript itself. If the card is missing from the list,
reload the page.

### 6. Add playlists

An admin adds playlists from the card:

1. Press the pencil beside **Playlists**.
2. Press **Thêm playlist** (add playlist).
3. Type a name. The icon is optional, for example `mdi:guitar-acoustic`.
4. Paste a YouTube or YouTube Music playlist link, such as
   `https://www.youtube.com/playlist?list=PL...`. A link to a song inside a playlist works too. Add
   more links to make a mix: each play picks one of them at random.
5. Pick the speakers whose shelf shows it. Pick none to show it on every speaker.
6. Press **Lưu** (save), then the check mark to leave the editor.

In the editor, drag a playlist by its handle to reorder it. Open a playlist with its pencil to rename
or delete it.

### 7. Play from a script or automation

Every saved playlist has an id made from its first name. Renaming the playlist keeps the id, so a
script keeps working:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.pytube_kitchen
data:
  media_content_id: pytube_player://playlist/bolero
  media_content_type: playlist
```

A playlist link or id works as `media_content_id` too. The integration's
[README](custom_components/pytube_player/README.md) covers the rest: next, shuffle and repeat, the
media browser, and what happens after a Home Assistant restart.

## Server settings

All of them are environment variables. `install-launchd.sh` puts the cache folder in the launchd
job. For the others, add `export NAME=value` lines to `server/run.sh` before its last line.

| Variable | Default | |
|---|---|---|
| `PYTUBE_CACHE_DIR` | `server/pytube_cache` | where songs are kept |
| `PYTUBE_CACHE_BUDGET_GB` | `10` | when a download takes the songs past this size, the server deletes the songs played longest ago. It also deletes downloads that stopped writing an hour ago, and nothing else in the folder |
| `PYTUBE_HOST`, `PYTUBE_PORT` | `0.0.0.0`, `114` | |
| `PYTUBE_COOKIES` | `cookies.txt` | a Netscape cookie file the server sends to YouTube, when the file exists |

[docs/openapi.yaml](docs/openapi.yaml) describes the server's HTTP API.

## Related repositories

This repository is all you need to play music. The others are separate projects from the same
household that work with it.

| Repository | What it is | Needed here? |
|---|---|---|
| [xiaozhi-android](https://github.com/kuteo-git/xiaozhi-android) | The app for a PHICOMM R1 speaker, and the `r1_player` integration that makes the R1 a Home Assistant speaker | Only to play on an R1 |
| [robot-esp32](https://github.com/kuteo-git/robot-esp32) | A Vietnamese voice assistant server. Saying "mở nhạc bolero" plays a playlist through HA Youtube | No |
| [vieneu-server](https://github.com/kuteo-git/vieneu-server) | Vietnamese text to speech, used by the voice assistant | No |

The pyscript version this repository used to hold is on the
[`pyscript`](https://github.com/kuteo-git/HA-Youtube/tree/pyscript) branch.

## Development

```bash
cd server && .venv/bin/python -m pytest      # the server: contract tests over HTTP, and unit tests
cd .. && python -m pytest                     # the integration, with pytest-homeassistant-custom-component
```
