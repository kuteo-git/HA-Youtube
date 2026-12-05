"""Pytube Player: a YouTube playlist on any speaker, as a media_player. See media_player.py.

Set up from the UI (config_flow.py): a config entry per HA Youtube server, a subentry per speaker.

The integration also serves its dashboard card at /pytube_player/pytube-player-card.js and answers
the card's websocket questions: `pytube_player/queue` (the queue in play order),
`pytube_player/search` (songs for some keywords) and `pytube_player/play` (play found songs). The card is loaded as a Lovelace resource
(deploy_pytube_player.sh registers it): a module added with frontend.add_extra_js_url ran, but
its element was missing from the registry the dashboard reads.
"""
from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .playqueue import Track

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.MEDIA_PLAYER]
CARD_FILE = Path(__file__).parent / "frontend" / "pytube-player-card.js"
CARD_URL = "/pytube_player/pytube-player-card.js"


def players(hass: HomeAssistant) -> dict:
    """The entities of this platform, by entity id."""
    return hass.data.setdefault(DOMAIN, {})


async def async_setup(hass: HomeAssistant, config) -> bool:
    for command in (ws_queue, ws_search, ws_play):
        websocket_api.async_register_command(hass, command)
    if "http" in hass.config.components:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), False)])
    return True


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
