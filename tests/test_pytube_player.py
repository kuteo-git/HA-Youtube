"""pytube_player, driven in a real Home Assistant against a fake speaker and a fake pytube server.

Run (from services/ha):
  /Volumes/Data2/dev/ha-venv314/bin/python -m pytest -q -o asyncio_mode=auto tests/test_pytube_player.py
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant.components.media_player import MediaPlayerEntity, MediaPlayerEntityFeature, MediaPlayerState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.core import State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule, MockPlatform, mock_integration, mock_platform, mock_restore_cache)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.pytube_player import media_player as pytube_media_player

SERVER = "http://pytube.test"
PLAYLIST = [
    {"video_id": "aaaaaaaaaaa", "title": "Song A", "artist": "X", "duration_s": 200, "thumbnail_url": "ta"},
    {"video_id": "bbbbbbbbbbb", "title": "Song B", "artist": "Y", "duration_s": 300, "thumbnail_url": "tb"},
    {"video_id": "ccccccccccc", "title": "Song C", "artist": "Z", "duration_s": 100, "thumbnail_url": "tc"},
]
ENTITY = "media_player.pytube_test"


class FakeSpeaker(MediaPlayerEntity):
    _attr_name = "Fake Speaker"
    _attr_should_poll = False
    _attr_supported_features = (
        MediaPlayerEntityFeature.PLAY_MEDIA | MediaPlayerEntityFeature.STOP | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE | MediaPlayerEntityFeature.VOLUME_SET | MediaPlayerEntityFeature.SEEK)

    def __init__(self):
        self._attr_state = MediaPlayerState.IDLE
        self.played = []
        self.stops = 0
        self.seeks = []

    async def async_play_media(self, media_type, media_id, **kwargs):
        self.played.append((media_id, kwargs.get("extra", {}).get("title")))
        self._attr_state = MediaPlayerState.BUFFERING
        self._attr_media_title = self.played[-1][1]
        self._attr_media_content_id = media_id
        self.async_write_ha_state()

    async def async_media_stop(self):
        self.stops += 1
        self.show(MediaPlayerState.IDLE, None)

    async def async_media_seek(self, position):
        self.seeks.append(position)

    async def async_media_pause(self):
        self.show(MediaPlayerState.PAUSED, self._attr_media_title)

    async def async_media_play(self):
        self.show(MediaPlayerState.PLAYING, self._attr_media_title)

    def show(self, state, title, content=None):
        self._attr_state = state
        self._attr_media_title = title
        if content is not None:
            self._attr_media_content_id = content
        self.async_write_ha_state()

    def reports(self, position):
        self._attr_media_position = position
        self._attr_media_position_updated_at = dt_util.utcnow()
        self.async_write_ha_state()

    def plays_last(self):
        self.show(MediaPlayerState.PLAYING, self.played[-1][1])


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def clock():
    c = Clock()
    with patch.object(pytube_media_player, "time", SimpleNamespace(monotonic=c)):
        yield c


@pytest.fixture
def server(aioclient_mock):
    aioclient_mock.get(SERVER + "/v3/playlist", json=PLAYLIST)
    for row in PLAYLIST:
        vid = row["video_id"]
        aioclient_mock.get(SERVER + f"/v3/video/{vid}", json={"mp3_url": f"/v3/mp3/{vid}?device=t"})
        aioclient_mock.get(SERVER + f"/v3/mp3/{vid}", content=b"MP3" + vid.encode())
    return aioclient_mock


@pytest.fixture
async def setup(hass, tmp_path, clock, server):
    return await start(hass, tmp_path, FakeSpeaker())


async def start(hass, tmp_path, speaker):
    hass.config.config_dir = str(tmp_path)
    mock_integration(hass, MockModule("fake"))

    async def setup_fake(hass, config, add, discovery_info=None):
        add([speaker])

    mock_platform(hass, "fake.media_player", MockPlatform(async_setup_platform=setup_fake))
    assert await async_setup_component(hass, "media_player", {"media_player": [{"platform": "fake"}]})
    entry = MockConfigEntry(domain="pytube_player", unique_id=SERVER, data={"server": SERVER}, subentries_data=[{
        "subentry_type": "speaker", "title": "Pytube Test", "unique_id": "pytube_test",
        "data": {"name": "Pytube Test", "target": "media_player.fake_speaker", "key": "pytube_test"}}])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return speaker


async def call(hass, service, **data):
    await hass.services.async_call("media_player", service, {"entity_id": ENTITY, **data}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def play_playlist(hass, speaker):
    await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_playlist_plays_its_first_song_and_lists_the_rest(hass, setup, tmp_path):
    speaker = setup
    await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert speaker.played == [("/local/pytube_player/pytube_test_aaaaaaaaaaa.mp3", "Song A")]
    assert (tmp_path / "www/pytube_player/pytube_test_aaaaaaaaaaa.mp3").read_bytes() == b"MP3aaaaaaaaaaa"
    assert hass.states.get(ENTITY).state == "buffering"

    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    st = hass.states.get(ENTITY)
    assert st.state == "playing"
    assert st.attributes["media_title"] == "Song A"
    assert st.attributes["source_list"] == ["1. Song A", "2. Song B", "3. Song C"]
    assert st.attributes["queue_length"] == 3


async def test_a_finished_song_is_followed_by_the_next(hass, setup, clock, tmp_path):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 195
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1] == ("/local/pytube_player/pytube_test_bbbbbbbbbbb.mp3", "Song B")
    assert not (tmp_path / "www/pytube_player/pytube_test_aaaaaaaaaaa.mp3").exists(), "the last song's file stays"


async def test_a_song_stopped_on_the_speaker_early_stops_the_player(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 30
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(speaker.played) == 1
    assert hass.states.get(ENTITY).state == "idle"


async def test_time_paused_does_not_count_towards_the_end(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 50
    await call(hass, "media_pause")
    assert hass.states.get(ENTITY).state == "paused"
    clock.t += 1000
    await call(hass, "media_play")
    clock.t += 10
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(speaker.played) == 1, "60s heard of a 200s song is a stop, however long it sat paused"


async def test_next_and_previous_stop_the_speaker_and_move_through_the_list(hass, setup):
    speaker = setup
    await play_playlist(hass, speaker)
    await call(hass, "media_next_track")
    assert speaker.stops == 1
    assert speaker.played[-1][1] == "Song B"
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    await call(hass, "media_previous_track")
    await call(hass, "media_previous_track")
    assert speaker.played[-1][1] == "Song C", "previous from the first song wraps to the last"


async def test_picking_a_song_from_the_list_plays_it(hass, setup):
    speaker = setup
    await play_playlist(hass, speaker)
    await call(hass, "select_source", source="3. Song C")
    assert speaker.played[-1][1] == "Song C"


TTS = "http://ha/local/tts/luke_no_cache_tts.wav?v=1"


async def announce(hass, speaker, clock, lasting_s):
    speaker.show(MediaPlayerState.PLAYING, "Bản tin thời tiết", TTS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(speaker.played) == 1, "the announcement is not cut off"
    clock.t += lasting_s
    speaker.show(MediaPlayerState.IDLE, None, TTS)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_an_announcement_over_a_song_resumes_it_a_little_before_where_it_was_cut(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 20
    await announce(hass, speaker, clock, 40)
    assert speaker.played[-1][1] == "Song A"
    assert hass.states.get(ENTITY).state == "buffering"
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.seeks == [17]
    st = hass.states.get(ENTITY)
    assert (st.state, st.attributes["media_title"], st.attributes["media_position"]) == ("playing", "Song A", 17)


async def test_a_song_is_taken_back_from_where_the_speaker_said_it_was_when_that_is_further(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 20
    speaker.reports(30)
    await hass.async_block_till_done(wait_background_tasks=True)
    await announce(hass, speaker, clock, 10)
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.seeks == [27], "this entity's clock starts late, the speaker's position does not"


async def test_a_cast_speaker_going_idle_on_an_announcement_takes_the_song_back_after_it(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 30
    speaker.show(MediaPlayerState.IDLE, None, TTS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(speaker.played) == 1, "a cast speaker loading something else is not a stop"
    speaker.show(MediaPlayerState.IDLE, None, TTS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(speaker.played) == 1, "not taken back before the announcement has played"
    speaker.show(MediaPlayerState.PLAYING, None, TTS)
    clock.t += 4
    speaker.show(MediaPlayerState.IDLE, None, TTS)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song A"
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.seeks == [27]


async def test_a_resumed_song_still_ends_at_its_own_end(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 100
    await announce(hass, speaker, clock, 40)
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    clock.t += 97
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song B", "97s + 97s again of a 200s song is its end"


async def test_an_announcement_over_the_end_of_a_song_is_followed_by_the_next(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 190
    await announce(hass, speaker, clock, 40)
    assert speaker.played[-1][1] == "Song B"


async def test_a_song_kept_off_the_speaker_ten_minutes_is_not_taken_back(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 20
    await announce(hass, speaker, clock, 601)
    assert len(speaker.played) == 1
    assert hass.states.get(ENTITY).state == "idle"


async def test_a_paused_song_stays_paused_through_an_announcement_and_plays_on_from_its_place(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 50
    await call(hass, "media_pause")
    await announce(hass, speaker, clock, 40)
    assert len(speaker.played) == 1
    st = hass.states.get(ENTITY)
    assert (st.state, st.attributes["media_position"]) == ("paused", 50)
    await call(hass, "media_play")
    assert speaker.played[-1][1] == "Song A"
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.seeks == [50]


async def test_an_announcement_over_a_song_just_sent_plays_it_from_the_start_after(hass, setup, clock):
    speaker = setup
    await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    await announce(hass, speaker, clock, 30)
    assert [t for _, t in speaker.played] == ["Song A", "Song A"]
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.seeks == []
    assert hass.states.get(ENTITY).state == "playing"


async def test_the_next_song_waits_for_an_announcement_to_finish(hass, setup, clock, server):
    speaker = setup
    await play_playlist(hass, speaker)
    gate = asyncio.Event()

    async def slow(method, url, data):
        await gate.wait()
        return AiohttpClientMockResponse(method, url, json={"mp3_url": "/v3/mp3/bbbbbbbbbbb?device=t"})

    server.clear_requests()
    server.get(SERVER + "/v3/video/bbbbbbbbbbb", side_effect=slow)
    server.get(SERVER + "/v3/video/ccccccccccc", json={"mp3_url": "/v3/mp3/ccccccccccc?device=t"})
    server.get(SERVER + "/v3/mp3/bbbbbbbbbbb", content=b"MP3b")

    clock.t += 195
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done()
    speaker.show(MediaPlayerState.BUFFERING, "Bản tin thời tiết")
    gate.set()
    for _ in range(50):  # the copy runs on executor threads: give it real time to reach the speaker
        await hass.async_block_till_done()
        await asyncio.sleep(0.01)
    assert len(speaker.played) == 1, "the song in hand waits while the announcement plays"
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song B"


async def test_turning_off_silences_the_speaker(hass, setup):
    speaker = setup
    await play_playlist(hass, speaker)
    await call(hass, "turn_off")
    assert hass.states.get(ENTITY).state == "off"
    assert speaker.stops == 1


async def test_repeat_off_stops_after_the_last_song(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    await call(hass, "repeat_set", repeat="off")
    await call(hass, "select_source", source="3. Song C")
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    clock.t += 100
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song C"
    assert hass.states.get(ENTITY).state == "idle"


async def test_a_youtube_bot_check_stops_with_a_reason(hass, setup, server):
    speaker = setup
    server.clear_requests()
    server.get(SERVER + "/v3/playlist", json=PLAYLIST)
    server.get(SERVER + "/v3/video/aaaaaaaaaaa", status=503, json={"bot_check": True})
    await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    st = hass.states.get(ENTITY)
    assert speaker.played == []
    assert st.state == "idle"
    assert "bot check" in st.attributes["error"]


async def test_an_unavailable_song_is_skipped(hass, setup, server):
    speaker = setup
    server.clear_requests()
    server.get(SERVER + "/v3/playlist", json=PLAYLIST)
    server.get(SERVER + "/v3/video/aaaaaaaaaaa", status=404, json={"unavailable": True})
    server.get(SERVER + "/v3/video/bbbbbbbbbbb", json={"mp3_url": "/v3/mp3/bbbbbbbbbbb?device=t"})
    server.get(SERVER + "/v3/mp3/bbbbbbbbbbb", content=b"MP3b")
    server.get(SERVER + "/v3/video/ccccccccccc", json={"mp3_url": "/v3/mp3/ccccccccccc?device=t"})
    await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert [t for _, t in speaker.played] == ["Song B"]


async def test_a_song_seeked_to_its_end_on_the_speaker_is_followed_by_the_next(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    clock.t += 30
    speaker.reports(185)
    await hass.async_block_till_done(wait_background_tasks=True)
    clock.t += 10
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song B", "the speaker said it was at 195 of 200"


async def test_seeking_the_player_moves_its_clock(hass, setup, clock):
    speaker = setup
    await play_playlist(hass, speaker)
    await call(hass, "media_seek", seek_position=190)
    assert speaker.seeks == [190]
    assert hass.states.get(ENTITY).attributes["media_position"] == 190
    clock.t += 8
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song B"


async def test_a_shuffled_playlist_does_not_always_open_on_its_first_song(hass, setup):
    speaker = setup
    await call(hass, "shuffle_set", shuffle=True)
    with patch.object(pytube_media_player.random, "randrange", side_effect=[2, 0]):
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert speaker.played[-1][1] == "Song C"


def _video_requests(server):
    return [str(url) for method, url, *_ in server.mock_calls if "/v3/video/" in str(url)]


async def test_a_shuffled_playlist_next_opens_on_a_song_already_fetched(hass, setup, server):
    """Opening on a random song meant the server downloading it first: ~5 s, and 2 min for a long
    one, after the R1 knob's press (2026-12-04). The next opener is chosen and fetched ahead."""
    speaker = setup
    await call(hass, "shuffle_set", shuffle=True)
    with patch.object(pytube_media_player.PytubePlayer, "_prefetch_next", lambda self: None), \
            patch.object(pytube_media_player.random, "randrange", side_effect=[2, 1, 0]):
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
        assert speaker.played[-1][1] == "Song C"
        assert any("/v3/video/bbbbbbbbbbb" in u for u in _video_requests(server)), (
            "the next opener was not fetched ahead", _video_requests(server))

        await call(hass, "media_stop")
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert speaker.played[-1][1] == "Song B"


async def test_the_next_opener_is_a_short_song_when_there_is_one(hass, setup, server):
    """A 2 h 41 min cải lương took 79 s to download and 33 s more to reach the R1 (2026-12-04):
    fetched ahead or not, a long opener is a long wait, so the opener is a song of 15 min or less."""
    speaker = setup
    server.clear_requests()
    rows = [dict(r, duration_s=9707) if r["video_id"] == "bbbbbbbbbbb" else r for r in PLAYLIST]
    server.get(SERVER + "/v3/playlist", json=rows)
    for row in PLAYLIST:
        vid = row["video_id"]
        server.get(SERVER + f"/v3/video/{vid}", json={"mp3_url": f"/v3/mp3/{vid}?device=t"})
        server.get(SERVER + f"/v3/mp3/{vid}", content=b"MP3" + vid.encode())
    await call(hass, "shuffle_set", shuffle=True)
    with patch.object(pytube_media_player.PytubePlayer, "_prefetch_next", lambda self: None), \
            patch.object(pytube_media_player.random, "randrange", side_effect=[2, 0, 0]):
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
        await call(hass, "media_stop")
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert speaker.played[-1][1] == "Song A", speaker.played
    assert not any("/v3/video/bbbbbbbbbbb" in u for u in _video_requests(server)), _video_requests(server)


async def test_an_opener_gone_from_the_playlist_is_not_insisted_on(hass, setup, server):
    speaker = setup
    await call(hass, "shuffle_set", shuffle=True)
    with patch.object(pytube_media_player.PytubePlayer, "_prefetch_next", lambda self: None), \
            patch.object(pytube_media_player.random, "randrange", side_effect=[2, 1, 0, 0]):
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
        server.clear_requests()
        server.get(SERVER + "/v3/playlist", json=[r for r in PLAYLIST if r["video_id"] != "bbbbbbbbbbb"])
        for row in PLAYLIST:
            vid = row["video_id"]
            server.get(SERVER + f"/v3/video/{vid}", json={"mp3_url": f"/v3/mp3/{vid}?device=t"})
            server.get(SERVER + f"/v3/mp3/{vid}", content=b"MP3" + vid.encode())
        await call(hass, "media_stop")
        await call(hass, "play_media", media_content_id="PLtest", media_content_type="playlist")
    assert speaker.played[-1][1] == "Song A"


def _was_playing_song_b(hass):
    mock_restore_cache(hass, [State(ENTITY, "playing", {
        "media_content_id": "bbbbbbbbbbb", "media_title": "Song B", "queue_index": 2,
        "playlist_url": "https://www.youtube.com/playlist?list=PLtest", "media_position": 100,
        "media_position_updated_at": dt_util.utcnow().isoformat(),
    })])


async def test_after_a_restart_the_song_still_playing_is_taken_back(hass, tmp_path, clock, server):
    _was_playing_song_b(hass)
    speaker = FakeSpeaker()
    speaker._attr_state, speaker._attr_media_title = MediaPlayerState.PLAYING, "Song B"
    await start(hass, tmp_path, speaker)
    await hass.async_block_till_done(wait_background_tasks=True)
    st = hass.states.get(ENTITY)
    assert st.state == "playing" and st.attributes["media_title"] == "Song B", st
    assert speaker.played == [], "the song is taken back, not sent again"
    clock.t += 195
    speaker.show(MediaPlayerState.IDLE, None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1][1] == "Song C"


async def test_after_a_restart_a_speaker_gone_quiet_is_left_alone(hass, tmp_path, clock, server):
    _was_playing_song_b(hass)
    speaker = FakeSpeaker()
    await start(hass, tmp_path, speaker)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ENTITY).state == "idle"
    assert speaker.played == []


async def test_the_card_is_told_the_queue_in_play_order_from_the_current_song(hass, setup, hass_ws_client):
    speaker = setup
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "pytube_player/queue", "entity_id": ENTITY})
    assert (await ws.receive_json())["result"] == {"current": None, "tracks": []}
    await play_playlist(hass, speaker)
    await call(hass, "media_next_track")
    await ws.send_json({"id": 2, "type": "pytube_player/queue", "entity_id": ENTITY})
    got = (await ws.receive_json())["result"]
    assert got["current"] == 1
    assert [(t["index"], t["title"], t["artist"], t["duration_s"]) for t in got["tracks"]] == [
        (1, "Song B", "Y", 300), (2, "Song C", "Z", 100), (0, "Song A", "X", 200)]
    await ws.send_json({"id": 3, "type": "pytube_player/queue", "entity_id": "media_player.nobody"})
    assert (await ws.receive_json())["error"]["code"] == "not_found"


def _found(*rows):
    return {"results": [{"video_id": v, "title": t, "artist": "A", "duration": d, "thumbnail": "th"} for v, t, d in rows]}


async def test_a_search_lists_the_songs_of_every_keyword_in_turn(hass, setup, server, hass_ws_client):
    server.get(SERVER + "/v3/search", params={"q": "phi nhung", "limit": "20"},
               json=_found(("p1p1p1p1p1p", "P1", "3:56"), ("p2p2p2p2p2p", "P2", "1:02:03"), ("sharedsongx", "Both", "4:00")))
    server.get(SERVER + "/v3/search", params={"q": "che linh", "limit": "20"},
               json=_found(("c1c1c1c1c1c", "C1", "5:00"), ("sharedsongx", "Both", "4:00")))
    server.get(SERVER + "/v3/search", params={"q": "nobody", "limit": "20"}, status=500, json={"error": "boom"})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "pytube_player/search", "entity_id": ENTITY, "query": " phi nhung, che linh ,, nobody"})
    got = (await ws.receive_json())["result"]
    assert [(t["video_id"], t["title"], t["duration_s"]) for t in got["tracks"]] == [
        ("p1p1p1p1p1p", "P1", 236), ("c1c1c1c1c1c", "C1", 300), ("p2p2p2p2p2p", "P2", 3723), ("sharedsongx", "Both", 240)]
    assert got["failed"] == ["nobody"]


async def test_a_found_song_plays_with_the_other_found_songs_after_it(hass, setup, server, hass_ws_client):
    speaker = setup
    for vid in ("ddddddddddd", "eeeeeeeeeee"):
        server.get(SERVER + f"/v3/video/{vid}", json={"mp3_url": f"/v3/mp3/{vid}?device=t"})
        server.get(SERVER + f"/v3/mp3/{vid}", content=b"MP3" + vid.encode())
    found = [{"video_id": "ddddddddddd", "title": "Song D", "artist": "P", "duration_s": 200, "thumbnail": "td"},
             {"video_id": "eeeeeeeeeee", "title": "Song E", "artist": "Q", "duration_s": 100, "thumbnail": "te"}]
    await play_playlist(hass, speaker)
    await call(hass, "shuffle_set", shuffle=True)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "pytube_player/play", "entity_id": ENTITY, "tracks": found, "index": 1})
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert speaker.played[-1] == ("/local/pytube_player/pytube_test_eeeeeeeeeee.mp3", "Song E")
    assert hass.states.get(ENTITY).attributes["playlist_url"] == ""
    assert hass.states.get(ENTITY).attributes["shuffle"] is False, "found songs play in the order they were found"
    await ws.send_json({"id": 2, "type": "pytube_player/queue", "entity_id": ENTITY})
    assert [t["title"] for t in (await ws.receive_json())["result"]["tracks"]] == ["Song E", "Song D"]
    speaker.plays_last()
    await hass.async_block_till_done(wait_background_tasks=True)
    await call(hass, "media_next_track")
    assert speaker.played[-1] == ("/local/pytube_player/pytube_test_ddddddddddd.mp3", "Song D")
