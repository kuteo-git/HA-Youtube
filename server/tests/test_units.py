"""Decisions inside the server that HTTP alone cannot pin down: which file is a song's audio,
how long YouTube's bot check holds back downloads, when answers and playlist listings expire."""
import json
import os
import threading
import time

import pytest

from hayoutube.downloads import BOT_CHECK_COOLDOWN_S, BotCheck, Downloader
from hayoutube.library import Library
from hayoutube.playlists import REFRESH_MIN_S, Playlists
from hayoutube.ttl_cache import TTLCache

VID = "abcDEF_12-x"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _ydl(extract):
    class YDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            return extract(self.opts, url)
    return YDL


# Library


@pytest.mark.parametrize("leftover", [f"Song_{VID}.json", f"Song_{VID}.webm.part", f"Song_{VID}.webm.ytdl"])
def test_a_download_keeps_its_audio_beside_a_leftover(tmp_path, leftover):
    (tmp_path / leftover).write_bytes(b"NOT AUDIO")
    (tmp_path / f"Song_{VID}.webm").write_bytes(b"AUDIO")
    mp3 = Library(str(tmp_path)).adopt_download(VID)
    assert mp3 == str(tmp_path / f"Song_{VID}.mp3")
    assert (tmp_path / f"Song_{VID}.mp3").read_bytes() == b"AUDIO"
    assert (tmp_path / leftover).read_bytes() == b"NOT AUDIO"


def test_only_a_youtube_id_finds_a_song(tmp_path):
    (tmp_path / f"Song_{VID}.mp3").write_bytes(b"AUDIO")
    library = Library(str(tmp_path))
    assert library.mp3(VID) == str(tmp_path / f"Song_{VID}.mp3")
    for not_an_id in ("*", "*" * 11, "??????????x", "[a-z]", ""):
        assert library.mp3(not_an_id) is None


def test_a_cache_folder_with_glob_characters_still_finds_its_songs(tmp_path):
    folder = tmp_path / "music [cache]"
    folder.mkdir()
    (folder / f"Song_{VID}.mp3").write_bytes(b"AUDIO")
    assert Library(str(folder)).mp3(VID) == str(folder / f"Song_{VID}.mp3")


# Downloader


def test_youtubes_bot_check_stops_the_other_formats_and_the_next_songs_for_a_while(tmp_path):
    calls = []

    def refuse(opts, url):
        calls.append(url)
        raise Exception("ERROR: [youtube] LIbELPE9tAE: Sign in to confirm you’re not a bot. "
                        "Use --cookies-from-browser or --cookies for the authentication.")

    clock = Clock()
    downloader = Downloader(Library(str(tmp_path)), youtube_dl=_ydl(refuse), clock=clock)
    with pytest.raises(BotCheck):
        downloader.download(VID)
    assert len(calls) == 1, "the other formats asked again"
    clock.now += BOT_CHECK_COOLDOWN_S - 1
    with pytest.raises(BotCheck):
        downloader.download("otherSong11")
    assert len(calls) == 1, "the next song asked during the cooldown"
    clock.now += 2
    with pytest.raises(BotCheck):
        downloader.download("otherSong11")
    assert len(calls) == 2, "the cooldown never ended"


def test_download_progress_follows_yt_dlps_hooks(tmp_path):
    seen = []

    def download(opts, url):
        hook = opts["progress_hooks"][0]
        hook({"status": "downloading", "downloaded_bytes": 30, "total_bytes": 120})
        seen.append(downloader.progress(VID))
        hook({"status": "finished"})
        seen.append(downloader.progress(VID))
        (tmp_path / f"Song_{VID}.mp3").write_bytes(b"AUDIO")
        return {"title": "Song"}

    downloader = Downloader(Library(str(tmp_path)), youtube_dl=_ydl(download))
    downloader.download(VID)
    assert seen == [{"percent": 25, "status": "downloading"}, {"percent": 99, "status": "processing"}]


# TTLCache


def test_answers_expire_and_are_dropped():
    clock = Clock()
    cache = TTLCache(ttl_s=600, clock=clock)
    for i in range(1000):
        cache.put(f"search:{i}", [i])
    clock.now += 601
    assert cache.get("search:1") is None
    cache.put("search:fresh", ["fresh"])
    assert len(cache) == 1
    assert cache.get("search:fresh") == ["fresh"]


# Playlists

PID = "PLswr"
URL = f"https://youtube.com/playlist?list={PID}"
OLD = [{"video_url": "https://youtube.com/watch?v=old", "video_id": "old", "title": "Old"}]
NEW = [{"video_url": "https://youtube.com/watch?v=new", "video_id": "new", "title": "New"}]


class SlowMusic:
    """YouTube, answering only once `release` is set."""

    def __init__(self, songs=NEW):
        self.release = threading.Event()
        self.calls = 0
        self.songs = songs

    def list_playlist(self, url, playlist_id):
        self.calls += 1
        assert self.release.wait(5), "the test never released YouTube"
        return self.songs


class FailingMusic:
    calls = 0

    def list_playlist(self, url, playlist_id):
        self.calls += 1
        raise RuntimeError("YouTube is down")


@pytest.fixture
def library(tmp_path):
    return Library(str(tmp_path))


def _listed(library, songs, age_s):
    library.save_playlist(PID, songs)
    path = os.path.join(library.folder, f"playlist_{PID}.json")
    t = time.time() - age_s
    os.utime(path, (t, t))


def _saved_ids(library):
    with open(os.path.join(library.folder, f"playlist_{PID}.json"), encoding="utf-8") as f:
        return [s["video_id"] for s in json.load(f)]


def test_a_listed_playlist_answers_without_waiting_for_youtube(library):
    _listed(library, OLD, age_s=3600)
    music = SlowMusic()
    playlists = Playlists(library, music)
    t0 = time.monotonic()
    assert playlists.songs(URL, PID) == OLD
    assert time.monotonic() - t0 < 1, "the answer waited for YouTube"
    music.release.set()
    playlists.wait(5)
    assert music.calls == 1
    assert _saved_ids(library) == ["new"], "the refresh behind the answer was not saved"


def test_a_playlist_never_listed_waits_for_youtube(library):
    music = SlowMusic()
    music.release.set()
    assert Playlists(library, music).songs(URL, PID) == NEW
    assert _saved_ids(library) == ["new"]


def test_one_refresh_at_a_time_per_playlist(library):
    _listed(library, OLD, age_s=3600)
    music = SlowMusic()
    playlists = Playlists(library, music)
    for _ in range(3):
        assert playlists.songs(URL, PID) == OLD
    music.release.set()
    playlists.wait(5)
    assert music.calls == 1, f"YouTube was asked {music.calls} times for one playlist at once"


def test_a_recently_listed_playlist_is_not_asked_again(library):
    _listed(library, OLD, age_s=REFRESH_MIN_S - 10)
    music = SlowMusic()
    music.release.set()
    playlists = Playlists(library, music)
    assert playlists.songs(URL, PID) == OLD
    playlists.wait(5)
    assert music.calls == 0


def test_a_failed_or_empty_refresh_keeps_the_listing(library):
    for music in (FailingMusic(), SlowMusic(songs=[])):
        _listed(library, OLD, age_s=3600)
        if isinstance(music, SlowMusic):
            music.release.set()
        playlists = Playlists(library, music)
        assert playlists.songs(URL, PID) == OLD
        playlists.wait(5)
        assert music.calls == 1
        assert _saved_ids(library) == ["old"]


def _song(folder, video_id, size, used_at, title="Song"):
    mp3 = folder / f"{title}_{video_id}.mp3"
    mp3.write_bytes(b"x" * size)
    (folder / f"{title}_{video_id}.json").write_text("{}")
    os.utime(mp3, (used_at, used_at))
    return mp3


def test_trim_deletes_the_songs_used_longest_ago_until_the_rest_fit(tmp_path):
    old = _song(tmp_path, "aaaaaaaaaaa", 1000, 100)
    mid = _song(tmp_path, "bbbbbbbbbbb", 1000, 200)
    new = _song(tmp_path, "ccccccccccc", 1000, 300)
    assert Library(str(tmp_path), budget_bytes=2100).trim() == 1
    assert not old.exists() and not (tmp_path / "Song_aaaaaaaaaaa.json").exists()
    assert mid.exists() and new.exists()


def test_trim_never_deletes_the_song_just_downloaded(tmp_path):
    just = _song(tmp_path, "aaaaaaaaaaa", 1000, 100)
    other = _song(tmp_path, "bbbbbbbbbbb", 1000, 200)
    Library(str(tmp_path), budget_bytes=1500).trim(keep="aaaaaaaaaaa")
    assert just.exists() and not other.exists()


def test_a_song_played_again_is_kept_over_one_played_since(tmp_path):
    _song(tmp_path, "aaaaaaaaaaa", 1000, 100)
    later = _song(tmp_path, "bbbbbbbbbbb", 1000, 200)
    library = Library(str(tmp_path), budget_bytes=1500)
    library.touch("aaaaaaaaaaa")
    library.trim()
    assert library.mp3("aaaaaaaaaaa") and not later.exists()


def test_trim_leaves_everything_but_songs_alone(tmp_path):
    _song(tmp_path, "aaaaaaaaaaa", 1000, 100)
    (tmp_path / "playlist_PL123.json").write_text("[]")
    (tmp_path / "mytube").mkdir()
    (tmp_path / "mytube" / "other_bbbbbbbbbbb.mp3").write_bytes(b"x" * 5000)
    (tmp_path / "notes.mp3").write_bytes(b"x" * 5000)
    Library(str(tmp_path), budget_bytes=0).trim()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mytube", "notes.mp3", "playlist_PL123.json"]
    assert (tmp_path / "mytube" / "other_bbbbbbbbbbb.mp3").exists()


def test_a_download_abandoned_for_an_hour_is_removed_and_one_under_way_is_not(tmp_path):
    clock = Clock()
    abandoned = tmp_path / "Song_aaaaaaaaaaa.f137.mp4.part"
    running = tmp_path / "Song_bbbbbbbbbbb.webm.part"
    for path, age in ((abandoned, 3700), (running, 60)):
        path.write_bytes(b"x")
        os.utime(path, (clock.now - age, clock.now - age))
    Library(str(tmp_path), budget_bytes=None, clock=clock).trim()
    assert not abandoned.exists() and running.exists()
