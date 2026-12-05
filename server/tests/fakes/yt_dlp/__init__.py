"""Stands in for yt_dlp in the contract tests: downloads write a small mp3 named the way yt-dlp names it."""
import os
from urllib.parse import parse_qs, urlparse

from youtube import song, world

MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb" * 512


class YoutubeDL:
    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        query = parse_qs(urlparse(url).query)
        if "list" in query and not download:
            ids = world().get("ytdlp_playlists", {}).get(query["list"][0], [])
            return {"entries": [{"id": v, "title": song(v)["title"], "channel": song(v)["artist"],
                                 "duration": song(v)["duration"]} for v in ids]}
        video_id = query["v"][0]
        if video_id in world().get("bot_check", []):
            raise Exception("ERROR: [youtube] Sign in to confirm you’re not a bot")
        if video_id in world().get("unavailable", []):
            raise Exception("ERROR: [youtube] Private video. Sign in if you've been granted access")
        s = song(video_id)
        for hook in self.opts.get("progress_hooks", []):
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
            hook({"status": "finished"})
        path = self.opts["outtmpl"] % {"title": s["title"], "id": video_id, "ext": "mp3"}
        with open(path, "wb") as f:
            f.write(MP3)
        return {"id": video_id, "title": s["title"], "duration": s["duration"], "thumbnail": s["thumbnail"]}
