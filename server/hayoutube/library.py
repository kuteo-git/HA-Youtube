"""The cache folder.

Each downloaded song is `{title}_{id}.mp3` beside its metadata `{title}_{id}.json`, and each listed
playlist is `playlist_{id}.json`. The nightly cache cleaner reads the same names, so they stay.
"""
import glob
import json
import logging
import os
import re
import threading

log = logging.getLogger(__name__)

YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# yt-dlp's leftovers and our own metadata share a song's `*_{id}.*` pattern with its audio.
NOT_AUDIO = (".json", ".part", ".ytdl")


def is_youtube_id(video_id):
    return bool(YOUTUBE_ID.fullmatch(video_id or ""))


def _filename(text):
    return re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*]', "", text)).strip()


class Library:
    def __init__(self, folder):
        self.folder = folder

    def ensure(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            return True
        except OSError as e:
            log.error(f"Failed to create directory {self.folder}: {e}")
            return False

    @property
    def download_template(self):
        """yt-dlp's outtmpl: where and under what name a download lands."""
        return os.path.join(self.folder, "%(title)s_%(id)s.%(ext)s")

    def _song_files(self, video_id, ext):
        # A glob character in the id would match other songs, so only a real id is looked up.
        if not is_youtube_id(video_id):
            return []
        return glob.glob(os.path.join(glob.escape(self.folder), f"*_{video_id}{ext}"))

    def mp3(self, video_id):
        """The song's mp3, or None when it was never downloaded."""
        return next(iter(self._song_files(video_id, ".mp3")), None)

    def adopt_download(self, video_id):
        """The audio yt-dlp just wrote for `video_id`, renamed to .mp3; None when there is none."""
        audio = [p for p in self._song_files(video_id, ".*") if not p.endswith(NOT_AUDIO)]
        if not audio:
            return None
        found = ([p for p in audio if p.endswith(".mp3")] or audio)[0]
        mp3 = found.rsplit(".", 1)[0] + ".mp3"
        if found != mp3:
            os.rename(found, mp3)
            log.info(f"Renamed to: {mp3}")
        return mp3

    def song(self, video_id):
        """The metadata saved beside the song's mp3, or None."""
        for path in self._song_files(video_id, ".json"):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError) as e:
                log.error(f"Failed to load video metadata cache {path}: {e}")
        return None

    def save_song(self, video_id, title, metadata):
        path = os.path.join(self.folder, f"{_filename(title)}_{video_id}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, ensure_ascii=False, indent=2)
        except OSError as e:
            log.error(f"Failed to save video metadata cache: {e}")

    def _playlist_path(self, playlist_id):
        return os.path.join(self.folder, f"playlist_{playlist_id}.json")

    def playlist(self, playlist_id):
        """The playlist's songs as last listed, or None."""
        try:
            with open(self._playlist_path(playlist_id), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.error(f"Failed to load playlist cache: {e}")
            return None

    def save_playlist(self, playlist_id, songs):
        path = self._playlist_path(playlist_id)
        # Written aside and moved in whole: a request may read the list while a refresh saves it.
        part = f"{path}.{threading.get_ident()}.part"
        try:
            with open(part, "w", encoding="utf-8") as f:
                json.dump(songs, f, ensure_ascii=False, indent=2)
            os.replace(part, path)
            log.info(f"Saved playlist cache: {path}")
        except OSError as e:
            log.error(f"Failed to save playlist cache: {e}")

    def playlist_saved_at(self, playlist_id):
        """When the playlist was last saved (epoch seconds), or None."""
        try:
            return os.path.getmtime(self._playlist_path(playlist_id))
        except OSError:
            return None
