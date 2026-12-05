"""media_player platform: a YouTube playlist played on another speaker, one song at a time.

One entity per speaker subentry of the server's config entry (config_flow.py). A YAML
`platform: pytube_player` entry is imported into that shape once and then does nothing.

The HA Youtube server lists the playlist and downloads each song. The song is copied
into www/pytube_player/ and handed to the target as /local/...: the R1 component pushes a local
file to the speaker (its own fetches from HA stall), and a Cast speaker fetches it from HA.

A song's end is read from the target leaving "playing" for this song, timed by this entity's own
clock. The R1 has reported a frozen position before, so its position is never trusted.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
import logging
import os
import random
import time

import aiohttp
import voluptuous as vol

from homeassistant.components.media_player import (
    PLATFORM_SCHEMA,
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
)
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import CONF_NAME, EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import players, playlist_store
from .const import CONF_KEY, CONF_SERVER, CONF_TARGET, DOMAIN, SUBENTRY_SPEAKER
from .playlists import PLAYLIST_URI
from .playqueue import PlayQueue, Track, finished, tracks_from_playlist, tracks_from_search

_LOGGER = logging.getLogger(__name__)

PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend(
    {
        vol.Required(CONF_NAME): cv.string,
        vol.Required(CONF_TARGET): cv.entity_id,
        vol.Required(CONF_SERVER): cv.url,
    }
)

TRACK_URI = "pytube_player://track/"
SOURCE_WINDOW = 50
START_TIMEOUT_S = 90
RESUME_WAIT_S = 300
# A song displaced by something else on the speaker (an announcement) is taken back when the speaker
# is free again, from a little before where it was cut, unless it was kept off this long: then the
# speaker was taken for something else.
TAKE_BACK_WITHIN_S = 10 * 60
REWIND_S = 3
SEARCH_LIMIT = 20
MAX_KEYWORDS = 5
MAX_FAILURES = 3
OPENER_MAX_S = 15 * 60   # a shuffled play opens on a song this short, when the playlist has one
WWW_DIR = "pytube_player"
ACTIVE = {MediaPlayerState.PLAYING, MediaPlayerState.PAUSED, MediaPlayerState.BUFFERING}

SUPPORT = (
    MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.SEEK
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.TURN_ON
    | MediaPlayerEntityFeature.TURN_OFF
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.SHUFFLE_SET
    | MediaPlayerEntityFeature.REPEAT_SET
    | MediaPlayerEntityFeature.SELECT_SOURCE
    | MediaPlayerEntityFeature.BROWSE_MEDIA
)


class Phase(Enum):
    LOADING = "loading"      # asking the server, copying the file
    SENT = "sent"            # handed to the target, not yet heard playing
    PLAYING = "playing"
    PAUSED = "paused"
    DISPLACED = "displaced"  # something else (an announcement) took the speaker; this song comes back after
    HELD = "held"            # paused, then displaced: not on the speaker; play sends it again from `played`


@dataclass
class Sitting:
    track: Track
    phase: Phase
    file: str = ""
    played: float = 0.0   # seconds heard before `started`
    started: float = 0.0  # monotonic time the target was last seen playing this song
    reported: float = 0.0     # the target's own position, as last reported
    reported_at: float = 0.0  # monotonic time that position was true
    reported_live: bool = False
    seek_to: float = 0.0       # where to seek once the target plays it (a song taken back)
    displaced_at: float = 0.0
    resumes_playing: bool = True  # displaced while playing, not paused
    other_played: bool = True     # what displaced it has been heard playing (a cast speaker idles first)

    def heard(self) -> float:
        return self.played + (time.monotonic() - self.started if self.phase is Phase.PLAYING else 0.0)

    def reached(self) -> float:
        """How far into the song it got: this entity's clock, or the target's position when that is
        further on (somebody seeked on the speaker itself)."""
        target = self.reported + (time.monotonic() - self.reported_at if self.reported_live else 0.0)
        return max(self.heard(), target)


@dataclass(frozen=True)
class Resume:
    """The song this entity was playing when Home Assistant stopped, to take back if the speaker
    is still playing it."""
    video_id: str
    title: str
    index: int
    position: float


class SkipSong(Exception):
    """This song cannot be played; the next one may."""


class StopPlaying(Exception):
    """No song will play now (the server refuses all of them, or the playlist is empty)."""


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    """A YAML speaker becomes a subentry of its server's config entry; the entry adds the entity."""
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT},
        data={CONF_NAME: config[CONF_NAME], CONF_TARGET: config[CONF_TARGET], CONF_SERVER: config[CONF_SERVER]},
    )
    ir.async_create_issue(hass, DOMAIN, "yaml_imported", is_fixable=False, is_persistent=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="yaml_imported")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_SPEAKER:
            speaker = subentry.data
            async_add_entities(
                [PytubePlayer(speaker[CONF_NAME], speaker[CONF_TARGET], entry.data[CONF_SERVER], speaker[CONF_KEY])],
                config_subentry_id=subentry.subentry_id,
            )


def playlist_url(media_id: str) -> str:
    media_id = media_id.strip()
    if media_id.startswith("http"):
        return media_id
    return "https://www.youtube.com/playlist?list=" + media_id


class PytubePlayer(MediaPlayerEntity, RestoreEntity):
    _attr_should_poll = False
    _attr_supported_features = SUPPORT
    _attr_media_content_type = MediaType.MUSIC
    _attr_media_image_remotely_accessible = True

    def __init__(self, name: str, target: str, server: str, key: str):
        self._attr_name = name
        self._slug = key
        self._attr_unique_id = "pytube_player_" + self._slug
        self._target = target
        self._server = server.rstrip("/")
        self._on = True
        self._shuffle = False
        self._repeat = RepeatMode.ALL
        self._playlist_url = ""
        self._playlist_id = ""  # the household playlist the URL was picked from, if any
        self._saved_index = 0
        self._queue: PlayQueue | None = None
        self._sitting: Sitting | None = None
        self._task: asyncio.Task | None = None
        self._unsub_start_timeout = None
        self._resume: Resume | None = None
        self._quiet: asyncio.Event | None = None  # set on every change of the target, while a song waits
        self._unsub_resume = None
        self._failures = 0
        self._error = ""
        self._position_at = dt_util.utcnow()
        # Playlist URL -> the song its next shuffled play opens on, already asked of the server.
        self._openers: dict[str, str] = {}

    # ---- lifecycle -------------------------------------------------------------------------

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        if last is not None:
            self._on = last.state != MediaPlayerState.OFF
            self._playlist_url = last.attributes.get("playlist_url") or ""
            self._playlist_id = last.attributes.get("playlist_id") or ""
            self._saved_index = max(int(last.attributes.get("queue_index") or 1) - 1, 0)
            self._shuffle = bool(last.attributes.get("shuffle"))
            self._repeat = RepeatMode(last.attributes.get("repeat") or RepeatMode.ALL)
            self._resume = _resume_from(last, self._saved_index)
        players(self.hass)[self.entity_id] = self
        self.async_on_remove(lambda: players(self.hass).pop(self.entity_id, None))
        self.async_on_remove(async_track_state_change_event(self.hass, [self._target], self._on_target_event))
        self.async_on_remove(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._on_stop))
        if self._resume:
            self._unsub_resume = async_call_later(self.hass, RESUME_WAIT_S, self._forget_resume)
            self._try_resume(self.hass.states.get(self._target))

    @callback
    def _forget_resume(self, _now=None) -> None:
        self._resume = None
        if self._unsub_resume:
            self._unsub_resume()
            self._unsub_resume = None

    @callback
    def _try_resume(self, st: State | None) -> None:
        """Once the target answers after a restart: take back the song if it is still playing ours."""
        r = self._resume
        if r is None or st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        self._forget_resume()
        file = self._file_name(r.video_id)
        content = str(st.attributes.get("media_content_id") or "")
        if st.state in ACTIVE and (file in content or st.attributes.get("media_title") == r.title):
            self._start(self._reattach(r, file))

    async def _reattach(self, r: Resume, file: str) -> None:
        try:
            rows = await self._get_json("/v3/playlist", {"url": self._playlist_url, "device": self._device()}, 300)
        except (SkipSong, StopPlaying) as e:
            self._give_up(str(e))
            return
        tracks = tracks_from_playlist(rows)
        ids = [t.video_id for t in tracks]
        if r.video_id not in ids:
            self._give_up("Bài đang phát không còn trong playlist")
            return
        index = r.index if r.index < len(ids) and ids[r.index] == r.video_id else ids.index(r.video_id)
        self._queue = PlayQueue(tracks, self._shuffle, index)
        self._sitting = Sitting(tracks[index], Phase.PLAYING, file=file, played=r.position, started=time.monotonic())
        self._position_at = dt_util.utcnow()
        self._on_target(self.hass.states.get(self._target))
        self.async_write_ha_state()

    @callback
    def _on_stop(self, _event) -> None:
        self._cancel_task()
        self._cancel_start_timeout()
        self._forget_resume()

    async def async_will_remove_from_hass(self) -> None:
        self._cancel_task()
        self._cancel_start_timeout()
        self._forget_resume()

    # ---- what the card shows ---------------------------------------------------------------

    async def search(self, query: str) -> dict:
        """Songs for each comma-separated keyword, from the pytube server: what the card's search
        lists. A keyword the server could not answer is named in `failed`."""
        keywords = [k.strip() for k in query.split(",") if k.strip()][:MAX_KEYWORDS]
        answers = await asyncio.gather(
            *(self._get_json("/v3/search", {"q": k, "limit": SEARCH_LIMIT}, 30) for k in keywords),
            return_exceptions=True)
        failed = [k for k, a in zip(keywords, answers) if isinstance(a, BaseException)]
        for a in answers:
            if isinstance(a, BaseException) and not isinstance(a, (SkipSong, StopPlaying)):
                raise a
        return {
            "tracks": [card_track(t) for t in tracks_from_search([a for a in answers if not isinstance(a, BaseException)])],
            "failed": failed,
        }

    async def async_play_tracks(self, tracks: list[Track], index: int) -> None:
        """Play these songs (a search's), from `index` and in their order, in place of the playlist."""
        if not tracks:
            return
        await self._halt()
        self._on = True
        self._playlist_url = ""
        self._playlist_id = ""
        self._shuffle = False
        self._queue = PlayQueue(tracks, False, index)
        self._saved_index = self._queue.index
        self._start(self._play_from_current())

    def queue_snapshot(self) -> dict:
        """The whole queue in play order, from the current song: what the dashboard card lists."""
        q = self._queue
        if q is None:
            return {"current": None, "tracks": []}
        return {
            "current": q.index,
            "tracks": [{"index": i, **card_track(q.tracks[i])} for i in q.upcoming(len(q.tracks))],
        }

    @property
    def state(self) -> MediaPlayerState:
        if not self._on:
            return MediaPlayerState.OFF
        s = self._sitting
        if s is None:
            return MediaPlayerState.BUFFERING if self._busy() else MediaPlayerState.IDLE
        return {
            Phase.LOADING: MediaPlayerState.BUFFERING,
            Phase.SENT: MediaPlayerState.BUFFERING,
            Phase.PLAYING: MediaPlayerState.PLAYING,
            Phase.PAUSED: MediaPlayerState.PAUSED,
            Phase.DISPLACED: MediaPlayerState.PAUSED,
            Phase.HELD: MediaPlayerState.PAUSED,
        }[s.phase]

    def _track(self) -> Track | None:
        return self._sitting.track if self._sitting else None

    @property
    def media_content_id(self):
        t = self._track()
        return t.video_id if t else None

    @property
    def media_title(self):
        t = self._track()
        return t.label if t else None

    @property
    def media_artist(self):
        t = self._track()
        return (t.artist or None) if t else None

    @property
    def media_image_url(self):
        t = self._track()
        return (t.thumbnail_url or None) if t else None

    @property
    def media_duration(self):
        t = self._track()
        return t.duration_s if t and t.duration_s else None

    @property
    def media_position(self):
        s = self._sitting
        return int(s.played) if s and s.phase in (Phase.PLAYING, Phase.PAUSED, Phase.HELD) else None

    @property
    def media_position_updated_at(self):
        return self._position_at if self._sitting else None

    @property
    def volume_level(self):
        st = self.hass.states.get(self._target)
        return st.attributes.get("volume_level") if st else None

    @property
    def shuffle(self) -> bool:
        return self._shuffle

    @property
    def repeat(self) -> RepeatMode:
        return self._repeat

    @property
    def source_list(self):
        q = self._queue
        return [self._label(i) for i in q.upcoming(SOURCE_WINDOW)] if q else None

    @property
    def source(self):
        return self._label(self._queue.index) if self._queue and self._sitting else None

    @property
    def extra_state_attributes(self):
        q = self._queue
        return {
            "playlist_url": self._playlist_url,
            "playlist_id": self._playlist_id,
            "queue_index": (q.index if q else self._saved_index) + 1,
            "queue_length": len(q.tracks) if q else 0,
            "target": self._target,
            "error": self._error,
        }

    def _label(self, index: int) -> str:
        return "%d. %s" % (index + 1, self._queue.tracks[index].label)

    # ---- commands --------------------------------------------------------------------------

    async def async_play_media(self, media_type, media_id, **kwargs) -> None:
        if media_id.startswith(TRACK_URI):
            await self._jump(int(media_id[len(TRACK_URI):]))
            return
        playlist_id = ""
        if media_id.startswith(PLAYLIST_URI):
            playlist_id = media_id[len(PLAYLIST_URI):]
            saved = playlist_store(self.hass).get(playlist_id)
            if saved is None:
                raise HomeAssistantError(f"No playlist '{playlist_id}' in HA Youtube's playlists")
            media_id = random.choice(saved.sources)
        await self._halt()
        self._on = True
        self._queue = None
        self._playlist_url = playlist_url(media_id)
        self._playlist_id = playlist_id
        self._saved_index = 0
        self._start(self._load_and_play(None))

    async def async_media_play(self) -> None:
        s = self._sitting
        if s and s.phase is Phase.PAUSED:
            await self._call_target("media_play")
        elif s and s.phase in (Phase.HELD, Phase.DISPLACED):
            self._start(self._play_from_current(s.played))
        elif s is None and not self._busy():
            self._on = True
            if self._queue:
                self._start(self._play_from_current())
            elif self._playlist_url:
                self._start(self._load_and_play(self._saved_index))

    async def async_media_pause(self) -> None:
        if self._sitting and self._sitting.phase is Phase.PLAYING:
            await self._call_target("media_pause")

    async def async_media_seek(self, position: float) -> None:
        s = self._sitting
        if s and s.phase in (Phase.PLAYING, Phase.PAUSED):
            await self._call_target("media_seek", seek_position=position)
            s.played = position
            s.started = time.monotonic()
            self._position_at = dt_util.utcnow()
            self.async_write_ha_state()

    async def async_media_stop(self) -> None:
        await self._halt()
        self.async_write_ha_state()

    async def async_turn_off(self) -> None:
        await self._halt()
        self._on = False
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        self._on = True
        self.async_write_ha_state()

    async def async_media_next_track(self) -> None:
        await self._step(1)

    async def async_media_previous_track(self) -> None:
        await self._step(-1)

    async def async_select_source(self, source: str) -> None:
        number = source.split(".", 1)[0]
        if number.isdigit():
            await self._jump(int(number) - 1)

    async def async_set_shuffle(self, shuffle: bool) -> None:
        self._shuffle = shuffle
        if self._queue:
            self._queue.set_shuffle(shuffle)
        self.async_write_ha_state()

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        self._repeat = repeat
        self.async_write_ha_state()

    async def async_set_volume_level(self, volume: float) -> None:
        await self._call_target("volume_set", volume_level=volume)

    async def async_browse_media(self, media_content_type=None, media_content_id=None) -> BrowseMedia:
        q = self._queue
        if q is None:
            raise BrowseError("Chưa có playlist nào đang phát")
        return BrowseMedia(
            media_class=MediaClass.PLAYLIST,
            media_content_id="pytube_player://queue",
            media_content_type=MediaType.PLAYLIST,
            title="Danh sách đang phát (%d bài)" % len(q.tracks),
            can_play=False,
            can_expand=True,
            children=[
                BrowseMedia(
                    media_class=MediaClass.TRACK,
                    media_content_id=TRACK_URI + str(i),
                    media_content_type=MediaType.TRACK,
                    title=self._label(i),
                    can_play=True,
                    can_expand=False,
                    thumbnail=q.tracks[i].thumbnail_url or None,
                )
                for i in q.upcoming(len(q.tracks))
            ],
        )

    async def _step(self, delta: int) -> None:
        if not self._queue:
            return
        await self._halt()
        self._queue.step(delta)
        self._start(self._play_from_current())

    async def _jump(self, index: int) -> None:
        if not self._queue or not 0 <= index < len(self._queue.tracks):
            return
        await self._halt()
        self._queue.jump_to(index)
        self._start(self._play_from_current())

    # ---- playing a song --------------------------------------------------------------------

    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def _cancel_start_timeout(self) -> None:
        if self._unsub_start_timeout:
            self._unsub_start_timeout()
            self._unsub_start_timeout = None

    def _cancel_task(self) -> None:
        if self._busy():
            self._task.cancel()
        self._task = None

    def _start(self, coro) -> None:
        self._cancel_task()
        self._error = ""
        self._task = self.hass.async_create_background_task(coro, "pytube_player " + self._slug)
        self.async_write_ha_state()

    async def _halt(self) -> None:
        """Forget the song in hand and silence the target, if it is playing ours."""
        self._cancel_task()
        self._cancel_start_timeout()
        s, self._sitting = self._sitting, None
        if s and s.phase in (Phase.SENT, Phase.PLAYING, Phase.PAUSED):
            await self._call_target("media_stop")

    async def _load_and_play(self, start: int | None) -> None:
        """`start` None is a playlist just asked for: shuffled, it opens on a random song."""
        try:
            rows = await self._get_json("/v3/playlist", {"url": self._playlist_url, "device": self._device()}, 300)
            tracks = tracks_from_playlist(rows)
            if not tracks:
                raise StopPlaying("Playlist trống hoặc không đọc được")
            if start is None:
                start = self._opener(tracks) if self._shuffle else 0
            self._queue = PlayQueue(tracks, self._shuffle, start)
        except (StopPlaying, SkipSong) as e:
            self._give_up(str(e))
            return
        if self._shuffle:
            self._choose_next_opener(tracks, start)
        await self._play_from_current()

    def _opener(self, tracks: list[Track]) -> int:
        """Where a shuffled play opens: the song chosen and fetched last time, if still listed."""
        vid = self._openers.get(self._playlist_url)
        for i, t in enumerate(tracks):
            if t.video_id == vid:
                return i
        return random.randrange(len(tracks))

    def _choose_next_opener(self, tracks: list[Track], playing: int) -> None:
        """Choose the song the next shuffled play of this playlist opens on, and have the server
        download it now: a random opener otherwise waited for its download (~5 s, minutes for a
        long one) after every press of the R1 knob. A short one: the copy to the speaker grows with
        the song too (a 2 h 41 min one took 33 s more)."""
        others = [i for i in range(len(tracks)) if i != playing]
        if not others:
            return
        short = [i for i in others if 0 < tracks[i].duration_s <= OPENER_MAX_S]
        candidates = short or others
        i = candidates[random.randrange(len(candidates))]
        self._openers[self._playlist_url] = tracks[i].video_id
        self._fetch_ahead(tracks[i].video_id)

    async def _play_from_current(self, position: float = 0.0, after_others: bool = False) -> None:
        """`after_others`: this song follows on by itself (the last one ended, or it is taken back),
        so it waits for whatever else is on the speaker rather than cutting it off."""
        while True:
            track = self._queue.current
            self._sitting = Sitting(track, Phase.LOADING, played=position, seek_to=position)
            self._position_at = dt_util.utcnow()
            self.async_write_ha_state()
            try:
                await self._send(track, after_others)
                return
            except StopPlaying as e:
                self._give_up(str(e))
                return
            except SkipSong as e:
                _LOGGER.warning("%s: skipping %s: %s", self._slug, track.video_id, e)
                self._failures += 1
                if self._failures >= MAX_FAILURES or not self._queue.advance("all"):
                    self._give_up("%d bài liền không phát được: %s" % (self._failures, e))
                    return
                position = 0.0

    async def _send(self, track: Track, after_others: bool) -> None:
        info = await self._get_json("/v3/video/" + track.video_id, {"device": self._device()}, 900)
        mp3_url = info.get("mp3_url") if isinstance(info, dict) else None
        if not mp3_url:
            raise SkipSong("server returned no mp3_url")
        name = self._file_name(track.video_id)
        await self._copy(self._server + mp3_url, name)
        self._sitting.file = name
        if after_others:
            await self._wait_for_quiet()
        await self.hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": self._target,
                "media_content_id": "/local/%s/%s" % (WWW_DIR, name),
                "media_content_type": "music",
                "extra": {"title": track.label, "thumb": track.thumbnail_url},
            },
            blocking=True,
        )
        sitting = self._sitting
        sitting.phase = Phase.SENT
        self.async_write_ha_state()

        @callback
        def timed_out(_now) -> None:
            self._unsub_start_timeout = None
            self._start_timed_out(sitting)

        self._cancel_start_timeout()
        self._unsub_start_timeout = async_call_later(self.hass, START_TIMEOUT_S, timed_out)
        self._prefetch_next()
        self._on_target(self.hass.states.get(self._target))

    async def _wait_for_quiet(self) -> None:
        """Until the target plays nothing but ours."""
        deadline = time.monotonic() + TAKE_BACK_WITHIN_S
        while self._other_on_target():
            self._quiet = asyncio.Event()
            try:
                await asyncio.wait_for(self._quiet.wait(), max(deadline - time.monotonic(), 0.0))
            except TimeoutError:
                raise StopPlaying("%s bận phát thứ khác quá lâu" % self._target) from None
            finally:
                self._quiet = None

    def _other_on_target(self) -> bool:
        st = self.hass.states.get(self._target)
        return st is not None and st.state in ACTIVE and not self._is_ours(st, self._sitting)

    @callback
    def _start_timed_out(self, sitting: Sitting) -> None:
        if self._sitting is sitting and sitting.phase is Phase.SENT:
            _LOGGER.warning("%s: %s never started on %s", self._slug, sitting.track.video_id, self._target)
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                self._sitting = None
                self._give_up("%s không phát được %d bài liền" % (self._target, self._failures))
            else:
                self._advance()

    def _prefetch_next(self) -> None:
        """Ask the server to download the next song now, so it starts without a wait."""
        q = self._queue
        upcoming = q.upcoming(2)
        if len(upcoming) < 2:
            return
        self._fetch_ahead(q.tracks[upcoming[1]].video_id)

    def _fetch_ahead(self, vid: str) -> None:
        """Have the server download a song now, so it starts without a wait when its turn comes."""

        async def fetch():
            try:
                await self._get_json("/v3/video/" + vid, {"device": self._device()}, 900)
            except (SkipSong, StopPlaying):
                pass

        self.hass.async_create_background_task(fetch(), "pytube_player prefetch " + vid)

    def _give_up(self, why: str) -> None:
        _LOGGER.warning("%s: %s", self._slug, why)
        self._sitting = None
        self._error = why
        self._failures = 0
        self.async_write_ha_state()

    @callback
    def _advance(self) -> None:
        q = self._queue
        if q and q.advance(self._repeat):
            self._start(self._play_from_current(after_others=True))
        else:
            self._sitting = None
            self.async_write_ha_state()

    # ---- following the target --------------------------------------------------------------

    @callback
    def _on_target_event(self, event: Event[EventStateChangedData]) -> None:
        if self._quiet:
            self._quiet.set()
        self._try_resume(event.data["new_state"])
        self._on_target(event.data["new_state"])
        self.async_write_ha_state()

    @callback
    def _on_target(self, st: State | None) -> None:
        s = self._sitting
        if s is None or st is None or s.phase is Phase.LOADING:
            return
        if st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        ours = self._is_ours(st, s)
        active = st.state in ACTIVE
        now = time.monotonic()

        if active and ours:
            self._note_position(s, st, now)
        if s.phase is Phase.HELD:
            return
        if s.phase is Phase.SENT:
            if st.state == MediaPlayerState.PLAYING and ours:
                self._failures = 0
                self._cancel_start_timeout()
                self._mark(s, Phase.PLAYING, now)
                if s.seek_to:
                    self.hass.async_create_task(self._call_target("media_seek", seek_position=round(s.seek_to)))
                    s.seek_to = 0.0
            elif active and not ours:
                self._cancel_start_timeout()
                self._displace(s, now)
            return
        if s.phase is Phase.DISPLACED:
            if active and ours:
                self._mark(s, Phase.PLAYING if st.state == MediaPlayerState.PLAYING else Phase.PAUSED, now)
            elif active:
                s.other_played = True
            elif s.other_played:
                self._take_back(s, now)
            return
        if active and ours:
            if st.state == MediaPlayerState.PLAYING and s.phase is Phase.PAUSED:
                self._mark(s, Phase.PLAYING, now)
            elif st.state == MediaPlayerState.PAUSED and s.phase is Phase.PLAYING:
                s.played += now - s.started
                self._mark(s, Phase.PAUSED, now)
            return
        # A cast speaker loading something else (an announcement) first goes idle holding it.
        loaded_elsewhere = not ours and bool(st.attributes.get("media_content_id"))
        if active or loaded_elsewhere:
            s.played = s.reached()
            self._displace(s, now)
            s.other_played = active
            return
        if finished(s.reached(), s.track.duration_s):
            self._advance()
        else:
            self._sitting = None

    def _displace(self, s: Sitting, now: float) -> None:
        s.resumes_playing = s.phase is not Phase.PAUSED
        s.displaced_at = now
        self._mark(s, Phase.DISPLACED, now)

    def _take_back(self, s: Sitting, now: float) -> None:
        """The target is free again after playing something else over this song."""
        if finished(s.played, s.track.duration_s):
            self._advance()
        elif now - s.displaced_at > TAKE_BACK_WITHIN_S:
            self._sitting = None
        elif not s.resumes_playing:
            self._mark(s, Phase.HELD, now)
        else:
            self._start(self._play_from_current(max(s.played - REWIND_S, 0.0), after_others=True))

    @staticmethod
    def _note_position(s: Sitting, st: State, now: float) -> None:
        pos = st.attributes.get("media_position")
        if not isinstance(pos, (int, float)):
            return
        updated = st.attributes.get("media_position_updated_at")
        if isinstance(updated, str):
            updated = dt_util.parse_datetime(updated)
        age = (dt_util.utcnow() - updated).total_seconds() if updated else 0.0
        s.reported = float(pos)
        s.reported_at = now - max(age, 0.0)
        s.reported_live = st.state == MediaPlayerState.PLAYING

    def _mark(self, s: Sitting, phase: Phase, now: float) -> None:
        s.phase = phase
        s.started = now
        self._position_at = dt_util.utcnow()

    @staticmethod
    def _is_ours(st: State, s: Sitting) -> bool:
        content = str(st.attributes.get("media_content_id") or "")
        return bool(s.file and s.file in content) or st.attributes.get("media_title") == s.track.label

    # ---- I/O ------------------------------------------------------------------------------

    def _file_name(self, video_id: str) -> str:
        return "%s_%s.mp3" % (self._slug, video_id)

    def _device(self) -> str:
        return "ha_" + self._slug

    async def _call_target(self, service: str, **data) -> None:
        try:
            await self.hass.services.async_call(
                "media_player", service, {"entity_id": self._target, **data}, blocking=True)
        except Exception as e:  # the speaker being away must not break this entity's own state
            _LOGGER.warning("%s: %s on %s failed: %s", self._slug, service, self._target, e)

    async def _get_json(self, path: str, params: dict, timeout_s: int):
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(self._server + path, params=params,
                                   timeout=aiohttp.ClientTimeout(total=timeout_s)) as r:
                body = await r.json(content_type=None)
                if r.status == 503 and isinstance(body, dict) and body.get("bot_check"):
                    raise StopPlaying("YouTube đang chặn tải (bot check)")
                if r.status >= 400:
                    raise SkipSong("server %d: %s" % (r.status, (body or {}).get("message", "")))
                return body
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            raise SkipSong("server unreachable: %s" % e) from e

    async def _copy(self, url: str, name: str) -> None:
        """The song into www/pytube_player/<name>; every other file of this player is removed."""
        folder = self.hass.config.path("www", WWW_DIR)
        dest = os.path.join(folder, name)
        if not await self.hass.async_add_executor_job(os.path.isfile, dest):
            part = dest + ".part"
            session = async_get_clientsession(self.hass)
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=900)) as r:
                    if r.status >= 400:
                        raise SkipSong("mp3 %d" % r.status)
                    f = await self.hass.async_add_executor_job(_open_new, folder, part)
                    try:
                        async for chunk in r.content.iter_chunked(1 << 20):
                            await self.hass.async_add_executor_job(f.write, chunk)
                    finally:
                        await self.hass.async_add_executor_job(f.close)
                await self.hass.async_add_executor_job(os.replace, part, dest)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                raise SkipSong("copy failed: %s" % e) from e
        await self.hass.async_add_executor_job(_prune, folder, self._slug + "_", name)


def _open_new(folder: str, path: str):
    os.makedirs(folder, exist_ok=True)
    return open(path, "wb")


def _prune(folder: str, prefix: str, keep: str) -> None:
    for f in os.listdir(folder):
        if f.startswith(prefix) and f != keep:
            try:
                os.remove(os.path.join(folder, f))
            except OSError:
                pass


def card_track(t: Track) -> dict:
    return {"video_id": t.video_id, "title": t.label, "artist": t.artist, "duration_s": t.duration_s,
            "thumbnail": t.thumbnail_url}


def _resume_from(last: State, index: int) -> Resume | None:
    """What was playing when Home Assistant stopped, or None when nothing was."""
    vid = last.attributes.get("media_content_id")
    if last.state not in ACTIVE or not vid or not last.attributes.get("playlist_url"):
        return None
    position = float(last.attributes.get("media_position") or 0)
    updated = last.attributes.get("media_position_updated_at")
    if isinstance(updated, str):
        updated = dt_util.parse_datetime(updated)
    if last.state == MediaPlayerState.PLAYING and updated:
        position += max((dt_util.utcnow() - updated).total_seconds(), 0.0)
    return Resume(str(vid), str(last.attributes.get("media_title") or ""), index, position)
