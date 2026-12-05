"""What the fake yt_dlp and ytmusicapi know: the JSON file named by FAKE_YOUTUBE.

{
  "songs":            {"<id>": {"title", "artist", "duration", "thumbnail"}},
  "unavailable":      ["<id>"],              # yt-dlp says "Private video"
  "bot_check":        ["<id>"],              # yt-dlp says YouTube wants a sign-in
  "playlists":        {"<list id>": ["<id>"]},   # YouTube Music's listing
  "ytdlp_playlists":  {"<list id>": ["<id>"]},   # yt-dlp's flat listing
  "search_songs":     {"<query>": ["<id>"]},
  "search_playlists": {"<query>": [{"playlistId", "title"}]},
  "watch":            {"<id>": ["<id>"]}         # YouTube Music's up-next, seed first
}
"""
import json
import os


def world():
    with open(os.environ["FAKE_YOUTUBE"], encoding="utf-8") as f:
        return json.load(f)


def song(video_id):
    return world()["songs"][video_id]
