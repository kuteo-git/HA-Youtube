"""pytube_api /v3/playlist: a playlist already listed once answers from its cache at once, and is
listed again from YouTube behind the answer (stale-while-revalidate). Listing a 1282-song playlist
took 6-8 s on every request, and the R1 knob's press waited for it each time (2026-12-04).

Run: services/.venv-pytube/bin/python services/tests/test_pytube_playlist_swr.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import pytube_api  # noqa: E402

PID = "PLswr"
URL = f"/v3/playlist?url=https://youtube.com/playlist?list={PID}&device=t"
OLD = [{"video_url": "https://youtube.com/watch?v=old", "video_id": "old", "title": "Old"}]


def _track(vid):
    return {"videoId": vid, "title": vid, "artists": [], "duration_seconds": 1, "thumbnails": []}


class _SlowYTMusic:
    """YouTube Music, answering only once `release` is set."""

    def __init__(self, ids=("new",)):
        self.release = threading.Event()
        self.calls = 0
        self.ids = ids

    def get_playlist(self, playlist_id, limit=None):
        self.calls += 1
        assert self.release.wait(5), "the test never released YouTube"
        return {"tracks": [_track(v) for v in self.ids]}


class _FailingYTMusic:
    calls = 0

    def get_playlist(self, playlist_id, limit=None):
        _FailingYTMusic.calls += 1
        raise RuntimeError("YouTube is down")


class _NoYDL:
    def __init__(self, opts):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download):
        return {"entries": []}


def _setup(fn):
    def wrapped():
        tmp = tempfile.mkdtemp()
        saved = pytube_api.folder_path, pytube_api.yt_dlp.YoutubeDL, pytube_api._get_ytmusic
        pytube_api.folder_path = tmp
        pytube_api.yt_dlp.YoutubeDL = _NoYDL
        try:
            fn(tmp)
        finally:
            pytube_api.wait_for_playlist_refreshes(5)
            pytube_api.folder_path, pytube_api.yt_dlp.YoutubeDL, pytube_api._get_ytmusic = saved
            shutil.rmtree(tmp)
    wrapped.__name__ = fn.__name__
    return wrapped


def _cache(tmp, rows, age_s):
    path = os.path.join(tmp, f"playlist_{PID}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def _ids(path):
    with open(path, encoding="utf-8") as f:
        return [r["video_id"] for r in json.load(f)]


@_setup
def test_a_cached_playlist_answers_without_waiting_for_youtube(tmp):
    path = _cache(tmp, OLD, age_s=3600)
    ytm = _SlowYTMusic()
    pytube_api._get_ytmusic = lambda: ytm
    t0 = time.monotonic()
    r = pytube_api.app.test_client().get(URL)
    took = time.monotonic() - t0
    assert r.status_code == 200 and r.get_json() == OLD, (r.status_code, r.get_json())
    assert took < 1, f"the answer waited {took:.1f}s for YouTube"
    ytm.release.set()
    pytube_api.wait_for_playlist_refreshes(5)
    assert ytm.calls == 1, ytm.calls
    assert _ids(path) == ["new"], "the refresh behind the answer did not save YouTube's list"


@_setup
def test_a_playlist_never_listed_waits_for_youtube(tmp):
    ytm = _SlowYTMusic()
    ytm.release.set()
    pytube_api._get_ytmusic = lambda: ytm
    r = pytube_api.app.test_client().get(URL)
    assert r.status_code == 200 and [x["video_id"] for x in r.get_json()] == ["new"], r.get_json()


@_setup
def test_one_refresh_at_a_time_per_playlist(tmp):
    _cache(tmp, OLD, age_s=3600)
    ytm = _SlowYTMusic()
    pytube_api._get_ytmusic = lambda: ytm
    client = pytube_api.app.test_client()
    for _ in range(3):
        assert client.get(URL).get_json() == OLD
    ytm.release.set()
    pytube_api.wait_for_playlist_refreshes(5)
    assert ytm.calls == 1, f"YouTube was asked {ytm.calls} times for one playlist at once"


@_setup
def test_a_recently_listed_playlist_is_not_asked_again(tmp):
    _cache(tmp, OLD, age_s=10)
    ytm = _SlowYTMusic()
    ytm.release.set()
    pytube_api._get_ytmusic = lambda: ytm
    assert pytube_api.app.test_client().get(URL).get_json() == OLD
    pytube_api.wait_for_playlist_refreshes(5)
    assert ytm.calls == 0, "a list saved seconds ago was fetched again"


@_setup
def test_a_failed_refresh_keeps_the_cache(tmp):
    path = _cache(tmp, OLD, age_s=3600)
    _FailingYTMusic.calls = 0
    pytube_api._get_ytmusic = lambda: _FailingYTMusic()
    assert pytube_api.app.test_client().get(URL).get_json() == OLD
    pytube_api.wait_for_playlist_refreshes(5)
    assert _FailingYTMusic.calls == 1
    assert _ids(path) == ["old"]


def run():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    passed = 0
    for name, fn in tests:
        try:
            fn()
            passed += 1
            print(f"  PASS  {name}")
        except AssertionError as e:
            print(f"  FAIL  {name}: {e}")
        except Exception as e:
            print(f"  ERROR {name}: {type(e).__name__}: {e}")
    print(f"{passed}/{len(tests)} passed")
    return passed == len(tests)


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
