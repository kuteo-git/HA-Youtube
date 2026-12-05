"""Playlists answered from their last listing at once, and listed again behind the answer.

Listing a 1282-song playlist took 6-8 s, and a speaker's press waited for it on every request
(2026-12-04). A playlist listed before is answered from the Library; a fresh listing replaces it
for the next request, at most once every REFRESH_MIN_S and one at a time per playlist.
"""
import logging
import threading
import time

log = logging.getLogger(__name__)

REFRESH_MIN_S = 600


class Playlists:
    def __init__(self, library, music, clock=time.time):
        self.library = library
        self.music = music
        self._clock = clock
        self._refreshes = {}  # playlist id -> the thread listing it again
        self._lock = threading.Lock()

    def songs(self, url, playlist_id):
        """The playlist's songs; [] when YouTube has none and nothing was listed before."""
        cached = self.library.playlist(playlist_id)
        if cached:
            self._refresh_later(url, playlist_id)
            return cached
        return self._list(url, playlist_id)

    def _list(self, url, playlist_id):
        songs = self.music.list_playlist(url, playlist_id)
        if songs:
            self.library.save_playlist(playlist_id, songs)
            log.info(f"Successfully processed {len(songs)} videos")
        return songs

    def _refresh_later(self, url, playlist_id):
        saved_at = self.library.playlist_saved_at(playlist_id)
        if saved_at is not None and self._clock() - saved_at < REFRESH_MIN_S:
            return
        with self._lock:
            running = self._refreshes.get(playlist_id)
            if running is not None and running.is_alive():
                return
            t = threading.Thread(target=self._refresh, args=(url, playlist_id),
                                 name=f"playlist-refresh-{playlist_id}", daemon=True)
            self._refreshes[playlist_id] = t
            t.start()

    def _refresh(self, url, playlist_id):
        try:
            if not self._list(url, playlist_id):
                log.warning(f"Refresh of {playlist_id} came back empty; the cache stays")
        except Exception as e:
            log.warning(f"Refresh of {playlist_id} failed; the cache stays: {e}")

    def wait(self, timeout_s):
        """Join the refreshes under way (for tests)."""
        with self._lock:
            threads = list(self._refreshes.values())
        for t in threads:
            t.join(timeout_s)
