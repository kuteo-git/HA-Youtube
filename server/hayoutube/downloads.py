"""Downloading a song's audio from YouTube with yt-dlp, into the Library."""
import logging
import os
import threading
import time

import yt_dlp

log = logging.getLogger(__name__)

# The bot check answers for the address, not for one video: every call made while it lasts gets
# the same answer and is more traffic from an address already under suspicion. Measured
# 2026-11-14: a refusal lasted 8 minutes, and the R1 asked 24 times in its first minute (three
# strategies per song, the next song every ten seconds). Two minutes without asking turns that
# into a probe every two minutes, and costs at most two minutes once it lifts.
BOT_CHECK_COOLDOWN_S = 120

# Tried in order until one downloads. FFmpegExtractAudio turns whichever is picked into an mp3.
FORMATS = [
    ("bestaudio/best", "Best audio"),
    ("bestaudio*", "Any audio stream"),
    (None, "Default format selection"),
]

# Words in yt-dlp's error that mean the video itself cannot be had (as opposed to our fault).
UNAVAILABLE = (
    "private video", "video unavailable", "has been removed", "no longer available",
    "this video is not available", "account associated with this video has been terminated",
    "sign in to confirm your age", "members-only", "video has been removed",
)

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/17.0 Safari/605.1.15")


class VideoUnavailable(Exception):
    """The video is private, deleted or restricted: skip it."""


class BotCheck(Exception):
    """YouTube asks this address to sign in to prove it is not a bot: stop, the next song would fail too."""


def is_bot_check(message):
    return "confirm you're not a bot" in (message or "").replace("’", "'").lower()


class Downloader:
    def __init__(self, library, cookie_file="cookies.txt", youtube_dl=None, clock=time.time):
        self.library = library
        self.cookie_file = cookie_file
        self._youtube_dl = youtube_dl
        self._clock = clock
        self._bot_check_until = 0.0
        # video id -> {"percent", "status"}, read by the R1's control panel while a song downloads.
        self._progress = {}
        self._lock = threading.Lock()

    def progress(self, video_id):
        """{"percent": 0-99, "status": "downloading"|"processing"} or None when nothing is under way."""
        return self._progress.get(video_id)

    def _hook(self, video_id):
        def hook(d):
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes", 0)
                self._progress[video_id] = {"percent": int(done * 100 / total) if total else 0,
                                            "status": "downloading"}
            elif d.get("status") == "finished":
                # The raw download is done but FFmpegExtractAudio still runs after this hook, so 99,
                # not 100: the /v3/video answer is the real "done".
                self._progress[video_id] = {"percent": 99, "status": "processing"}
        return hook

    def _options(self, video_id, fmt, use_cookies):
        opts = {
            "outtmpl": self.library.download_template,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": False,
            # NO player_client override, and that is the whole point (measured 2026-09-25).
            #
            # Pinning android/web was right in 2026-07 (tv went DRM-gated, ios wanted a PO token)
            # and became the thing costing us audio quality: YouTube put both of those clients
            # behind the SABR-only experiment, so every audio-only format comes back without a URL
            # and `bestaudio/best` silently fell through to format 18 -- the AAC 128k/44.1k audio
            # of a 360p VIDEO. That is 3.5 MB of download for 0.5 MB of audio, resampled 44.1->48
            # on the way to a device that plays 48 kHz.
            #
            # Measured, same video, same call:
            #   yt-dlp 2026.07.04 + android,web  -> only format 18
            #   yt-dlp 2026.07.04 + default      -> 140/251 listed, HTTP 403 on download
            #   yt-dlp 2026.08.19 + android,web  -> only format 18
            #   yt-dlp 2026.08.19 + default      -> 251 opus 132k/48 kHz, downloaded, 3/3 videos
            #
            # So BOTH halves are load-bearing: the upgrade alone changes nothing while this
            # override stands, and removing the override alone gives 403. yt-dlp >= 2026.08.19
            # reaches it through the visionos client and solves the JS challenge with `deno`
            # (/opt/homebrew/bin, on this service's PATH via run.sh) -- no PO token provider
            # needed, which is why nothing listens on 127.0.0.1:4416.
            #
            # If YouTube gates visionos next, THIS is the line to put back.
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                "preferredquality": "192"}],
            "http_headers": {"User-Agent": USER_AGENT},
            "progress_hooks": [self._hook(video_id)],
        }
        if fmt:
            opts["format"] = fmt
        if use_cookies:
            opts["cookiefile"] = self.cookie_file
        return opts

    def download(self, video_id):
        """(mp3 path, yt-dlp's info) for the song. Raises BotCheck, VideoUnavailable, or Exception."""
        left = self._bot_check_until - self._clock()
        if left > 0:
            raise BotCheck(f"YouTube bot check, not asking again for {int(left)}s")
        url = f"https://youtube.com/watch?v={video_id}"
        youtube_dl = self._youtube_dl or yt_dlp.YoutubeDL
        use_cookies = os.path.exists(self.cookie_file)
        self._progress[video_id] = {"percent": 0, "status": "downloading"}
        last_error = None
        for fmt, description in FORMATS:
            try:
                log.info(f"Trying strategy: {description} (format: {fmt})")
                with youtube_dl(self._options(video_id, fmt, use_cookies)) as ydl:
                    info = ydl.extract_info(url, download=True)
                mp3 = self.library.adopt_download(video_id)
                if mp3:
                    log.info(f"Downloaded file: {mp3}")
                    return mp3, info
                log.warning("No files found matching pattern")
            except Exception as e:
                last_error = str(e)
                log.warning(f"Strategy '{description}' failed: {last_error}")
                if is_bot_check(last_error):
                    # Another format is the same question to the same address.
                    with self._lock:
                        self._bot_check_until = self._clock() + BOT_CHECK_COOLDOWN_S
                    raise BotCheck(last_error) from e
        if any(m in (last_error or "").lower() for m in UNAVAILABLE):
            raise VideoUnavailable(f"Video {video_id} is unavailable (private/deleted/restricted). "
                                   f"yt-dlp: {last_error}")
        raise Exception(f"All {len(FORMATS)} download strategies failed for video {video_id}. "
                        f"Video URL: {url}. Cookies available: {use_cookies}. Last error: {last_error}.")
