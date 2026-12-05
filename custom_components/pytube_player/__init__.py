"""Pytube Player: a YouTube playlist on any speaker, as a media_player. See media_player.py.

Set up from the UI (config_flow.py): a config entry per HA Youtube server, a subentry per speaker.

The integration also serves its dashboard card at /pytube_player/pytube-player-card.js and answers
the card's websocket questions: `pytube_player/queue` (the queue in play order),
`pytube_player/search` (songs for some keywords), `pytube_player/play` (play found songs),
`pytube_player/playlists/subscribe` (the household's playlists, now and on every change) and
`pytube_player/playlists/save` (the edited list, admins only; see playlists.py). The card is registered as a Lovelace resource
whose ?v= follows the file, so a browser fetches a changed card: a module added with
frontend.add_extra_js_url ran, but its element was missing from the registry the dashboard reads.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .playlists import InvalidPlaylists, PlaylistStore
from .playqueue import Track

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.MEDIA_PLAYER]
CARD_FILE = Path(__file__).parent / "frontend" / "pytube-player-card.js"
CARD_URL = "/pytube_player/pytube-player-card.js"


PLAYLISTS = f"{DOMAIN}_playlists"


def players(hass: HomeAssistant) -> dict:
    """The entities of this platform, by entity id."""
    return hass.data.setdefault(DOMAIN, {})


def playlist_store(hass: HomeAssistant) -> PlaylistStore:
    return hass.data[PLAYLISTS]


async def async_setup(hass: HomeAssistant, config) -> bool:
    store = PlaylistStore(hass)
    await store.async_load()
    hass.data[PLAYLISTS] = store
    for command in (ws_queue, ws_search, ws_play, ws_playlists_subscribe, ws_playlists_save):
        websocket_api.async_register_command(hass, command)
    if "http" in hass.config.components:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), False)])
    await _register_card(hass)
    return True


async def _register_card(hass: HomeAssistant) -> None:
    """The card as a Lovelace resource (dashboards kept in storage), at the file's current version."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None or lovelace.resource_mode != "storage":
        return
    version = await hass.async_add_executor_job(lambda: hashlib.sha1(CARD_FILE.read_bytes()).hexdigest()[:10])
    url = f"{CARD_URL}?v={version}"
    resources = lovelace.resources
    await resources.async_get_info()
    for item in resources.async_items():
        if item["url"].split("?")[0] == CARD_URL:
            if item["url"] != url:
                await resources.async_update_item(item["id"], {"res_type": "module", "url": url})
            return
    await resources.async_create_item({"res_type": "module", "url": url})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # A speaker added or removed, or the server's address changed: set the players up again.
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@websocket_api.websocket_command(
    {vol.Required("type"): "pytube_player/queue", vol.Required("entity_id"): cv.entity_id}
)
@callback
def ws_queue(hass: HomeAssistant, connection, msg) -> None:
    player = players(hass).get(msg["entity_id"])
    if player is None:
        connection.send_error(msg["id"], "not_found", "No pytube_player entity " + msg["entity_id"])
        return
    connection.send_result(msg["id"], player.queue_snapshot())


@websocket_api.websocket_command(
    {vol.Required("type"): "pytube_player/search", vol.Required("entity_id"): cv.entity_id,
     vol.Required("query"): str}
)
@websocket_api.async_response
async def ws_search(hass: HomeAssistant, connection, msg) -> None:
    player = players(hass).get(msg["entity_id"])
    if player is None:
        connection.send_error(msg["id"], "not_found", "No pytube_player entity " + msg["entity_id"])
        return
    connection.send_result(msg["id"], await player.search(msg["query"]))


TRACK = vol.Schema(
    {
        vol.Required("video_id"): str,
        vol.Optional("title", default=""): str,
        vol.Optional("artist", default=""): str,
        vol.Optional("duration_s", default=0): vol.Coerce(int),
        vol.Optional("thumbnail", default=""): str,
    },
    extra=vol.REMOVE_EXTRA,
)


@websocket_api.websocket_command(
    {vol.Required("type"): "pytube_player/play", vol.Required("entity_id"): cv.entity_id,
     vol.Required("tracks"): [TRACK], vol.Optional("index", default=0): vol.Coerce(int)}
)
@websocket_api.async_response
async def ws_play(hass: HomeAssistant, connection, msg) -> None:
    player = players(hass).get(msg["entity_id"])
    if player is None:
        connection.send_error(msg["id"], "not_found", "No pytube_player entity " + msg["entity_id"])
        return
    tracks = [Track(t["video_id"], t["title"], t["artist"], t["duration_s"], t["thumbnail"]) for t in msg["tracks"]]
    await player.async_play_tracks(tracks, msg["index"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "pytube_player/playlists/subscribe"})
@callback
def ws_playlists_subscribe(hass: HomeAssistant, connection, msg) -> None:
    store = playlist_store(hass)

    @callback
    def send(playlists) -> None:
        connection.send_message(websocket_api.event_message(
            msg["id"], {"playlists": [p.as_dict() for p in playlists]}))

    connection.subscriptions[msg["id"]] = store.async_listen(send)
    connection.send_result(msg["id"])
    send(store.playlists)


@websocket_api.websocket_command(
    {vol.Required("type"): "pytube_player/playlists/save", vol.Required("playlists"): [dict]}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_playlists_save(hass: HomeAssistant, connection, msg) -> None:
    try:
        saved = await playlist_store(hass).async_save(msg["playlists"])
    except InvalidPlaylists as e:
        connection.send_error(msg["id"], "invalid", str(e))
        return
    connection.send_result(msg["id"], {"playlists": [p.as_dict() for p in saved]})
