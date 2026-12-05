"""Questions to YouTube Music (ytmusicapi), with yt-dlp to fill in a playlist's listing."""
import logging
import os
import threading

import yt_dlp

log = logging.getLogger(__name__)

LISTING_USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0.0.0 Safari/537.36")


def _artists(track):
    return ", ".join(a["name"] for a in (track.get("artists") or []) if a.get("name"))


def _last_url(images):
    return (images or [{}])[-1].get("url", "")


class Music:
    def __init__(self, cookie_file="cookies.txt", ytmusic=None, youtube_dl=None):
        self.cookie_file = cookie_file
        self._ytmusic = ytmusic
        self._youtube_dl = youtube_dl
        self._lock = threading.Lock()

    def _client(self):
        with self._lock:
            if self._ytmusic is None:
                from ytmusicapi import YTMusic
                self._ytmusic = YTMusic()
            return self._ytmusic

    def search(self, query, limit):
        """Songs whose name matches `query`, best first."""
        songs = []
        for r in self._client().search(query, filter="songs", limit=limit) or []:
            if r.get("videoId"):
                songs.append({"video_id": r["videoId"], "title": r.get("title", ""), "artist": _artists(r),
                              "duration": r.get("duration", ""), "thumbnail": _last_url(r.get("thumbnails"))})
        return songs[:limit]

    def related(self, video_id, limit):
        """What YouTube Music plays after `video_id`, without the song itself."""
        songs = []
        playlist = self._client().get_watch_playlist(videoId=video_id, limit=limit + 5)
        for t in playlist.get("tracks") or []:
            if t.get("videoId") and t["videoId"] != video_id:
                # Up-next tracks name their cover 'thumbnail' and their length 'length', unlike
                # search results; without them the R1's panel shows queued songs blank.
                songs.append({"video_id": t["videoId"], "title": t.get("title", ""), "artist": _artists(t),
                              "thumbnail": _last_url(t.get("thumbnail")), "duration": t.get("length", "") or ""})
        return songs[:limit]

    def playlist_for(self, query):
        """A playlist to play for a singer, genre or song: a real playlist if one matches, else the
        first matching song's radio; None when nothing matches."""
        for r in self._client().search(query, filter="playlists", limit=5) or []:
            pid = r.get("playlistId") or r.get("browseId") or ""
            pid = pid[2:] if pid.startswith("VL") else pid
            if pid:
                return {"query": query, "playlist_id": pid, "url": f"https://music.youtube.com/playlist?list={pid}",
                        "title": r.get("title", ""), "type": "playlist"}
        songs = self._client().search(query, filter="songs", limit=1) or []
        if songs and songs[0].get("videoId"):
            vid = songs[0]["videoId"]
            return {"query": query, "video_id": vid, "url": f"https://www.youtube.com/watch?v={vid}&list=RD{vid}",
                    "title": songs[0].get("title", ""), "type": "radio"}
        return None

    def list_playlist(self, url, playlist_id):
        """The playlist's songs in order: YouTube Music's whole listing (yt-dlp stops at 100), then
        whatever only yt-dlp found. [] when neither answered."""
        order, songs = [], {}
        try:
            for t in self._client().get_playlist(playlist_id, limit=None).get("tracks") or []:
                vid = t.get("videoId")
                if vid and vid not in songs:
                    order.append(vid)
                    songs[vid] = {"title": t.get("title") or "", "artist": _artists(t),
                                  "duration_s": int(t.get("duration_seconds") or 0),
                                  "thumbnail_url": _last_url(t.get("thumbnails"))}
            log.info(f"ytmusicapi: got {len(order)} videos for {playlist_id}")
        except Exception as e:
            log.warning(f"ytmusicapi failed for {playlist_id}: {e}")
        try:
            for entry in self._flat_listing(url):
                vid = entry and entry.get("id")
                if vid and vid not in songs:
                    order.append(vid)
                    songs[vid] = {"title": entry.get("title") or "",
                                  "artist": entry.get("channel") or entry.get("uploader") or "",
                                  "duration_s": int(entry.get("duration") or 0), "thumbnail_url": ""}
        except Exception as e:
            log.warning(f"yt-dlp failed for {playlist_id}: {e}")
        return [{"video_url": f"https://youtube.com/watch?v={vid}", "video_id": vid, **songs[vid]} for vid in order]

    def _flat_listing(self, url):
        opts = {
            "quiet": True, "no_warnings": True, "extract_flat": True, "ignoreerrors": True,
            "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
            "http_headers": {"User-Agent": LISTING_USER_AGENT},
        }
        if os.path.exists(self.cookie_file):
            opts["cookiefile"] = self.cookie_file
        with (self._youtube_dl or yt_dlp.YoutubeDL)(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return (info or {}).get("entries") or []
