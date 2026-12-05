"""The HTTP API as its callers use it, read from a running server.

The server runs as its own process (python pytube_api.py) with tests/fakes ahead of the real
yt_dlp and ytmusicapi on its path, so these tests see only HTTP: whatever the server's insides
become, every answer here must stay the same. The callers are the pytube_player integration, the
xiaozhi robot (play_youtube, play_music_room) and the R1's control panel.

Run: server/.venv/bin/python -m pytest server/tests
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

SERVER = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FAKES = os.path.join(SERVER, "tests", "fakes")

A, B, C, PRIVATE, REFUSED = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ppppppppppp", "rrrrrrrrrrr"

WORLD = {
    "songs": {
        A: {"title": "Song A", "artist": "Singer A", "duration": 185, "thumbnail": "https://img/a.jpg"},
        B: {"title": "Song B", "artist": "Singer B", "duration": 241, "thumbnail": "https://img/b.jpg"},
        C: {"title": "Song C", "artist": "Singer C", "duration": 60, "thumbnail": "https://img/c.jpg"},
        PRIVATE: {"title": "Private", "artist": "-", "duration": 1, "thumbnail": ""},
        REFUSED: {"title": "Refused", "artist": "-", "duration": 1, "thumbnail": ""},
    },
    "unavailable": [PRIVATE],
    "bot_check": [REFUSED],
    "playlists": {"PLmusic": [A, B]},
    "ytdlp_playlists": {"PLmusic": [B, C], "PLonlyytdlp": [C]},
    "search_songs": {"bolero": [A, B, C], "lonely song": [C]},
    "search_playlists": {"bolero": [{"browseId": "VLPLbolero", "title": "Bolero hay"}]},
    "watch": {A: [A, B, C]},
}


# Straight to the server, never through a proxy the environment may name.
_OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, tmp_path, **env_overrides):
        self.cache = tmp_path / "cache"
        self.port = _free_port()
        world = tmp_path / "world.json"
        world.write_text(json.dumps(WORLD))
        env = dict(os.environ, PYTHONPATH=FAKES, FAKE_YOUTUBE=str(world),
                   PYTUBE_CACHE_DIR=str(self.cache), PYTUBE_HOST="127.0.0.1", PYTUBE_PORT=str(self.port),
                   **env_overrides)
        self.log = open(tmp_path / "server.log", "wb")
        self.proc = subprocess.Popen([sys.executable, os.path.join(SERVER, "pytube_api.py")],
                                     cwd=tmp_path, env=env, stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                self.get("/health")
                return
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)
        self.stop()
        raise RuntimeError((tmp_path / "server.log").read_text())

    def get(self, path):
        """(status, content type, body as JSON or bytes)."""
        try:
            r = _OPEN(f"http://127.0.0.1:{self.port}{path}", timeout=10)
        except urllib.error.HTTPError as e:
            r = e
        with r:
            body = r.read()
            kind = r.headers.get("Content-Type", "")
            return r.status, kind, json.loads(body) if kind.startswith("application/json") else body

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        self.log.close()


@pytest.fixture
def server(tmp_path):
    s = Server(tmp_path)
    yield s
    s.stop()


def test_health_names_the_cache_folder(server):
    status, _, body = server.get("/health")
    assert status == 200
    assert body["status"] == "healthy"
    assert body["cache_directory"] == str(server.cache)


def test_search_lists_songs_by_name(server):
    status, _, body = server.get("/v3/search?q=bolero&limit=2")
    assert status == 200
    assert body == {"query": "bolero", "count": 2, "results": [
        {"video_id": A, "title": "Song A", "artist": "Singer A", "duration": "3:05", "thumbnail": "https://img/a.jpg"},
        {"video_id": B, "title": "Song B", "artist": "Singer B", "duration": "4:01", "thumbnail": "https://img/b.jpg"},
    ]}


def test_search_without_a_query_is_refused(server):
    assert server.get("/v3/search?q=")[0] == 400


def test_related_songs_leave_out_the_song_itself(server):
    status, _, body = server.get(f"/v3/related/{A}?limit=5")
    assert status == 200
    assert body == {"video_id": A, "count": 2, "results": [
        {"video_id": B, "title": "Song B", "artist": "Singer B", "thumbnail": "https://img/b.jpg", "duration": "4:01"},
        {"video_id": C, "title": "Song C", "artist": "Singer C", "thumbnail": "https://img/c.jpg", "duration": "1:00"},
    ]}


def test_playlist_url_prefers_a_real_playlist(server):
    status, _, body = server.get("/v3/playlist_url?q=bolero")
    assert status == 200
    assert body == {"query": "bolero", "playlist_id": "PLbolero",
                    "url": "https://music.youtube.com/playlist?list=PLbolero",
                    "title": "Bolero hay", "type": "playlist"}


def test_playlist_url_falls_back_to_a_songs_radio(server):
    status, _, body = server.get("/v3/playlist_url?q=lonely%20song")
    assert status == 200
    assert body == {"query": "lonely song", "video_id": C,
                    "url": f"https://www.youtube.com/watch?v={C}&list=RD{C}",
                    "title": "Song C", "type": "radio"}


def test_playlist_url_says_when_nothing_matches(server):
    assert server.get("/v3/playlist_url?q=nothing")[0] == 404
    assert server.get("/v3/playlist_url?q=")[0] == 400


def test_a_playlist_lists_youtube_musics_songs_then_what_only_yt_dlp_found(server):
    status, _, body = server.get("/v3/playlist?url=https://www.youtube.com/playlist?list=PLmusic&device=kitchen")
    assert status == 200
    assert body == [
        {"video_url": f"https://youtube.com/watch?v={A}", "video_id": A, "title": "Song A",
         "artist": "Singer A", "duration_s": 185, "thumbnail_url": "https://img/a.jpg"},
        {"video_url": f"https://youtube.com/watch?v={B}", "video_id": B, "title": "Song B",
         "artist": "Singer B", "duration_s": 241, "thumbnail_url": "https://img/b.jpg"},
        {"video_url": f"https://youtube.com/watch?v={C}", "video_id": C, "title": "Song C",
         "artist": "Singer C", "duration_s": 60, "thumbnail_url": ""},
    ]


def test_a_playlist_youtube_music_does_not_know_comes_from_yt_dlp(server):
    status, _, body = server.get("/v3/playlist?url=https://www.youtube.com/playlist?list=PLonlyytdlp&device=k")
    assert status == 200
    assert [s["video_id"] for s in body] == [C]


def test_a_listed_playlist_is_answered_from_the_cache(server):
    url = "/v3/playlist?url=https://www.youtube.com/playlist?list=PLmusic&device=kitchen"
    first = server.get(url)[2]
    assert (server.cache / "playlist_PLmusic.json").exists()
    assert server.get(url)[2] == first


def test_a_playlist_request_needs_a_url_with_a_list_and_a_device(server):
    assert server.get("/v3/playlist?device=k")[0] == 400
    assert server.get("/v3/playlist?url=https://www.youtube.com/playlist?list=PLmusic")[0] == 400
    assert server.get("/v3/playlist?url=https://www.youtube.com/watch?v=x&device=k")[0] == 400


def test_an_empty_playlist_is_not_found(server):
    assert server.get("/v3/playlist?url=https://www.youtube.com/playlist?list=PLempty&device=k")[0] == 404


def test_a_video_is_downloaded_once_then_served_from_the_cache(server):
    status, _, body = server.get(f"/v3/video/{A}?device=kitchen")
    assert status == 200
    assert body == {"video_title": "Song A", "video_thumbnail_url": "https://img/a.jpg", "video_id": A,
                    "video_url": f"https://youtube.com/watch?v={A}", "video_duration": "185",
                    "mp3_url": f"/v3/mp3/{A}?device=kitchen", "is_loaded_from_cache": False}
    status, _, again = server.get(f"/v3/video/{A}?device=robot")
    assert status == 200
    assert again == dict(body, mp3_url=f"/v3/mp3/{A}?device=robot", is_loaded_from_cache=True)


def test_the_mp3_of_a_downloaded_video_is_served(server):
    server.get(f"/v3/video/{A}?device=kitchen")
    status, kind, body = server.get(f"/v3/mp3/{A}?device=kitchen")
    assert status == 200
    assert kind == "audio/mpeg"
    assert body.startswith(b"ID3")


def test_an_mp3_never_downloaded_is_not_found(server):
    assert server.get(f"/v3/mp3/{B}?device=k")[0] == 404


def test_an_mp3_id_that_is_a_glob_matches_nothing(server):
    server.get(f"/v3/video/{A}?device=kitchen")
    assert server.get("/v3/mp3/*?device=k")[0] == 404
    assert server.get("/v3/mp3/%2A%2A%2A%2A%2A%2A%2A%2A%2A%2A%2A?device=k")[0] == 404


def test_video_and_mp3_need_a_device(server):
    assert server.get(f"/v3/video/{A}")[0] == 400
    assert server.get(f"/v3/mp3/{A}")[0] == 400


def test_a_private_video_is_not_found_so_the_player_skips_it(server):
    status, _, body = server.get(f"/v3/video/{PRIVATE}?device=k")
    assert status == 404
    assert body["unavailable"] is True


def test_youtubes_bot_check_is_503_and_holds_back_the_next_songs(server):
    status, _, body = server.get(f"/v3/video/{REFUSED}?device=k")
    assert status == 503
    assert body["bot_check"] is True
    status, _, body = server.get(f"/v3/video/{B}?device=k")
    assert status == 503
    assert body["bot_check"] is True


def test_download_progress_reads_idle_then_cached(server):
    assert server.get(f"/v3/download_progress/{A}")[2] == {"percent": -1, "status": "idle"}
    server.get(f"/v3/video/{A}?device=k")
    assert server.get(f"/v3/download_progress/{A}")[2] == {"percent": 100, "status": "cached"}


def test_an_unknown_path_answers_json(server):
    status, _, body = server.get("/nope")
    assert status == 404
    assert body["error"] == "Not found"


def test_past_its_budget_the_cache_drops_the_song_played_longest_ago(tmp_path):
    # Room for two of the fake's songs (an mp3 of ~1 KB and its metadata), not three.
    s = Server(tmp_path, PYTUBE_CACHE_BUDGET_GB=str(3500 / 1024 ** 3))
    try:
        for video_id in (A, B):
            assert s.get(f"/v3/video/{video_id}?device=test")[0] == 200
            time.sleep(0.05)
        assert s.get(f"/v3/mp3/{A}?device=test")[0] == 200  # A played again: B is now the oldest
        time.sleep(0.05)
        assert s.get(f"/v3/video/{C}?device=test")[0] == 200
        assert s.get(f"/v3/mp3/{B}?device=test")[0] == 404
        assert s.get(f"/v3/mp3/{A}?device=test")[0] == 200
        assert s.get(f"/v3/mp3/{C}?device=test")[0] == 200
    finally:
        s.stop()
