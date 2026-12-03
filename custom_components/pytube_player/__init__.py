"""Pytube Player: a YouTube playlist on any speaker, as a media_player. See media_player.py.

The integration also serves its dashboard card at /pytube_player/pytube-player-card.js and answers
the card's `pytube_player/queue` websocket question. The card is loaded as a Lovelace resource
(deploy_pytube_player.sh registers it): a module added with frontend.add_extra_js_url ran, but
its element was missing from the registry the dashboard reads.
"""
from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

DOMAIN = "pytube_player"
CARD_FILE = Path(__file__).parent / "frontend" / "pytube-player-card.js"
CARD_URL = "/pytube_player/pytube-player-card.js"


def players(hass: HomeAssistant) -> dict:
    """The entities of this platform, by entity id."""
    return hass.data.setdefault(DOMAIN, {})


async def async_setup(hass: HomeAssistant, config) -> bool:
    websocket_api.async_register_command(hass, ws_queue)
    if "http" in hass.config.components:
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), False)])
    return True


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
