# Pytube Player

A YouTube playlist played on another speaker, as a Home Assistant `media_player`.

## Setup

1. Settings > Devices & services > Add integration > **HA Youtube**. Type the server's address with
   its port, such as `http://192.168.1.10:114`. The integration asks the server's `/health` and
   refuses an address where no HA Youtube server answers.
2. On the integration's page, **Add speaker** once per speaker: a name and the speaker it plays on.
   "Pytube Kitchen" becomes `media_player.pytube_kitchen`.

The server's address can be changed later with **Reconfigure**. Removing a speaker removes its entity.

Speakers set up in YAML (`media_player: - platform: pytube_player`, with `name`, `target` and
`server`) are imported once at startup, keeping their entity ids, and a repair notice asks for
the YAML to be removed.

## Use

- Play a playlist with `media_player.play_media`, `media_content_type: playlist`, and a playlist
  id or URL as `media_content_id`.
- Next, previous, pause, stop, on and off, shuffle and repeat work from any media card.
- The Source list holds the next 50 songs; picking one plays it. The Media browser lists the whole
  playlist.
- Volume is the target speaker's.
- `script.play_music_playlist`, `play_music_genre` and `play_music_mix` (HA `scripts.yaml`) find the
  entity whose `target` is the speaker they are given (`media_player.r1` means `r1_direct`), set
  shuffle, and play. A shuffled playlist opens on a random song.

## The card

`custom:pytube-player-card` is the dashboard's "Nghe Nhạc" view: a chip per speaker, the song playing
over its artwork with seek, shuffle, previous, next and repeat, the speaker's volume, a shelf of
playlists (a tap plays it shuffled, `mix` picks one of several), a song search, and the queue in play
order, scrolling inside the card. It takes the dashboard theme's colours.

The search works like the R1 Control app's: keywords separated by commas are each searched on
YouTube Music (the pytube server's `/v3/search`), their songs taken in turn. A tapped song plays with
the other songs found after it, in order, in place of the playlist; recent searches are kept on the
device. A speaker with its own `playlists` shows only those on its shelf.

```yaml
type: custom:pytube-player-card
speakers:
  - { entity: media_player.pytube_r1, name: R1 }
  - { entity: media_player.pytube_luom, name: Lượm, playlists: [{ name: Lượm, playlist: input_text.playlist_luom }] }
playlists:
  - { name: Bolero, icon: mdi:guitar-acoustic, playlist: input_text.playlist_bolero }
  - { name: Mix, icon: mdi:shuffle-variant, mix: [input_text.playlist_bolero, input_text.playlist_tanco] }
```

The integration serves the file at `/pytube_player/pytube-player-card.js` and answers the card's
websocket commands: `pytube_player/queue`, `pytube_player/search` and `pytube_player/play`. Add the file as a
Lovelace resource (Settings > Dashboards > Resources, type JavaScript module).

## How a song plays

1. `/v3/playlist` on the server lists the songs with their titles.
2. `/v3/video/<id>` downloads the song on the server; the entity copies it into
   `www/pytube_player/<entity>_<id>.mp3` and deletes this entity's previous song.
3. The target is sent `/local/pytube_player/...`. `r1_direct` pushes the local file to the R1; a
   Cast speaker fetches it from HA.
4. The song has finished when the target leaves `playing` within 20 seconds of the song's length,
   counted by the entity's own clock with pauses left out. Earlier than that, somebody stopped it,
   and the entity goes idle. If something else plays on the speaker (an announcement), the next
   song follows once it ends.

After a Home Assistant restart, an entity whose speaker is still playing its song takes the song
back and carries on with the next one; a speaker gone quiet is left alone. Songs played from a
search are not taken back: the entity keeps no list of them across a restart.

The server downloads the next song while the current one plays. Three songs in a row that cannot
be played, or a YouTube bot check, stop the player with the reason in the `error` attribute.

## Tests

From the repository root, with `pytest-homeassistant-custom-component` installed:

```sh
python -m pytest
```
