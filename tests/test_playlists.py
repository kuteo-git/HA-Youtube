"""The household's playlists: edited from the card, kept by the integration, played by id."""
from unittest.mock import patch

import pytest

from homeassistant.exceptions import HomeAssistantError

from custom_components.pytube_player.playlists import InvalidPlaylists, parse, source_of
# The player tests' fixtures: a fake speaker, a mocked server and clock, the entity set up.
from test_pytube_player import ENTITY, auto_enable_custom_integrations, call, clock, server, setup  # noqa: F401

BOLERO = "PL9bOTJ8DH7Btjles5hZAE5Wd657yQZdJZ"
TANCO = "PL9bOTJ8DH7BvjB5udwsvGYoThLP_1IhnD"


@pytest.mark.parametrize("text", [
    BOLERO,
    f" {BOLERO} ",
    f"https://www.youtube.com/playlist?list={BOLERO}",
    f"https://music.youtube.com/playlist?list={BOLERO}&si=abc",
    f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&list={BOLERO}&index=3",
    f"youtube.com/playlist?list={BOLERO}",
])
def test_a_pasted_link_or_id_is_read_as_its_playlist_id(text):
    assert source_of(text) == BOLERO


@pytest.mark.parametrize("text", ["", "bolero", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "PL x y"])
def test_text_naming_no_playlist_is_not_a_source(text):
    assert source_of(text) is None


def test_a_new_playlist_is_given_an_id_from_its_name_that_no_other_has():
    rows = parse([
        {"id": "bolero", "name": "Bolero", "sources": [BOLERO]},
        {"name": "Bolero", "sources": [BOLERO]},
        {"name": "Tân cổ", "icon": "mdi:music-clef-treble", "sources": [TANCO]},
        {"name": "!!!", "sources": [TANCO]},
    ])
    assert [p.id for p in rows] == ["bolero", "bolero_2", "tan_co", "playlist"]
    assert rows[2].icon == "mdi:music-clef-treble"
    assert rows[0].icon == "mdi:playlist-music"


def test_a_renamed_playlist_keeps_its_id():
    [p] = parse([{"id": "bolero", "name": "Nhạc vàng", "sources": [BOLERO]}])
    assert (p.id, p.name) == ("bolero", "Nhạc vàng")


def test_links_are_kept_as_ids_once_each():
    [p] = parse([{"name": "Mix", "sources": [BOLERO, f"https://youtube.com/playlist?list={BOLERO}", TANCO]}])
    assert p.sources == (BOLERO, TANCO)


@pytest.mark.parametrize("rows", [
    [{"name": "", "sources": [BOLERO]}],
    [{"name": "Bolero", "sources": []}],
    [{"name": "Bolero", "sources": ["not a link"]}],
    [{"name": "Bolero", "sources": [BOLERO], "speakers": ["light.kitchen"]}],
    [{"id": "x", "name": "A", "sources": [BOLERO]}, {"id": "x", "name": "B", "sources": [TANCO]}],
])
def test_a_list_that_cannot_be_played_is_refused(rows):
    with pytest.raises(InvalidPlaylists):
        parse(rows)


def test_a_playlist_with_no_speakers_shows_on_every_speaker():
    everywhere, kitchen_only = parse([
        {"name": "A", "sources": [BOLERO]},
        {"name": "B", "sources": [TANCO], "speakers": ["media_player.pytube_kitchen"]},
    ])
    assert everywhere.shown_on("media_player.pytube_r1")
    assert kitchen_only.shown_on("media_player.pytube_kitchen")
    assert not kitchen_only.shown_on("media_player.pytube_r1")


LIST = [
    {"id": "bolero", "name": "Bolero", "icon": "mdi:guitar-acoustic", "sources": [BOLERO], "speakers": []},
    {"id": "mix", "name": "Mix", "icon": "mdi:shuffle-variant", "sources": [BOLERO, TANCO],
     "speakers": ["media_player.pytube_test"]},
]


async def test_the_card_hears_the_list_now_and_after_every_save(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "pytube_player/playlists/subscribe"})
    assert (await client.receive_json())["success"]
    assert (await client.receive_json())["event"] == {"playlists": []}

    await client.send_json_auto_id({"type": "pytube_player/playlists/save", "playlists": LIST})
    pushed = await client.receive_json()
    saved = await client.receive_json()
    if "event" not in pushed:
        pushed, saved = saved, pushed
    assert pushed["event"] == {"playlists": LIST}
    assert saved["result"] == {"playlists": LIST}


async def test_a_saved_list_is_kept_in_storage(hass, setup, hass_ws_client, hass_storage):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "pytube_player/playlists/save", "playlists": LIST})
    assert (await client.receive_json())["success"]
    assert hass_storage["pytube_player.playlists"]["data"] == {"playlists": LIST}


async def test_a_list_that_cannot_be_saved_says_why(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "pytube_player/playlists/save",
                                    "playlists": [{"name": "Bolero", "sources": ["bolero"]}]})
    answer = await client.receive_json()
    assert not answer["success"]
    assert answer["error"]["code"] == "invalid"
    assert "bolero" in answer["error"]["message"]


async def test_only_an_admin_edits_the_list(hass, setup, hass_ws_client, hass_read_only_access_token):
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "pytube_player/playlists/save", "playlists": LIST})
    answer = await client.receive_json()
    assert answer["error"]["code"] == "unauthorized"


async def _save(hass, hass_ws_client):
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "pytube_player/playlists/save", "playlists": LIST})
    assert (await client.receive_json())["success"]


async def test_a_saved_playlist_plays_by_its_id(hass, setup, hass_ws_client, server):
    await _save(hass, hass_ws_client)
    await call(hass, "play_media", media_content_id="pytube_player://playlist/bolero", media_content_type="playlist")
    attrs = hass.states.get(ENTITY).attributes
    assert attrs["playlist_id"] == "bolero"
    assert attrs["playlist_url"] == f"https://www.youtube.com/playlist?list={BOLERO}"
    asked = [str(url) for method, url, *_ in server.mock_calls if "/v3/playlist" in str(url)]
    assert asked and BOLERO in asked[-1]


async def test_a_mix_plays_one_of_its_playlists_at_random(hass, setup, hass_ws_client):
    await _save(hass, hass_ws_client)
    with patch("custom_components.pytube_player.media_player.random.choice", side_effect=lambda xs: xs[-1]):
        await call(hass, "play_media", media_content_id="pytube_player://playlist/mix", media_content_type="playlist")
    attrs = hass.states.get(ENTITY).attributes
    assert attrs["playlist_id"] == "mix"
    assert attrs["playlist_url"].endswith(TANCO)


async def test_an_unknown_playlist_id_is_an_error(hass, setup):
    with pytest.raises(HomeAssistantError):
        await call(hass, "play_media", media_content_id="pytube_player://playlist/nope", media_content_type="playlist")


async def test_a_playlist_played_by_link_names_no_saved_playlist(hass, setup, hass_ws_client):
    await _save(hass, hass_ws_client)
    await call(hass, "play_media", media_content_id="pytube_player://playlist/bolero", media_content_type="playlist")
    await call(hass, "play_media", media_content_id=TANCO, media_content_type="playlist")
    assert hass.states.get(ENTITY).attributes["playlist_id"] == ""
