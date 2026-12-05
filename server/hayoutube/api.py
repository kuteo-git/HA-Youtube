"""The HTTP API. docs/openapi.yaml describes every route; tests/test_contract.py holds them to it."""
import logging
import os
import time
from urllib.parse import parse_qs, urlparse

from flask import Flask, g, jsonify, request, send_file

from .downloads import BotCheck, VideoUnavailable
from .ttl_cache import TTLCache

log = logging.getLogger(__name__)


def _missing(name, what):
    return jsonify({"error": f"Missing required parameter: {name}", "message": f"Please provide {what}"}), 400


def _playlist_id(url):
    try:
        return (parse_qs(urlparse(url).query).get("list") or [None])[0]
    except ValueError:
        return None


def _int_arg(name, default):
    try:
        return int(request.args.get(name, default))
    except ValueError:
        return default


def _video_answer(video_id, device, song, from_cache):
    return {
        "video_title": song.get("video_title", ""),
        "video_thumbnail_url": song.get("video_thumbnail_url", ""),
        "video_id": video_id,
        "video_url": f"https://youtube.com/watch?v={video_id}",
        "video_duration": str(song.get("video_duration", "0")),
        "mp3_url": f"/v3/mp3/{video_id}?device={device}",
        "is_loaded_from_cache": from_cache,
    }


def _log_requests(app):
    """One line per request: method, path and query, status, time taken."""
    @app.before_request
    def start():
        g.started = time.perf_counter()

    @app.after_request
    def done(response):
        ms = (time.perf_counter() - g.get("started", time.perf_counter())) * 1000
        path = request.full_path.rstrip("?")
        status = response.status_code
        level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
        log.log(level, f"{request.method} {path} -> {status} ({ms:.0f}ms)")
        return response


def create_app(library, downloader, music, playlists, answers=None):
    app = Flask(__name__)
    answers = answers or TTLCache()
    _log_requests(app)

    def remembered(key, ask):
        """`ask()`'s answer, kept in `answers` for a while; None is not kept."""
        found = answers.get(key)
        if found is None:
            found = ask()
            if found is not None:
                answers.put(key, found)
        return found

    @app.get("/health")
    def health():
        return jsonify({"status": "healthy", "service": "HA Youtube",
                        "cache_directory": library.folder, "directory_exists": os.path.isdir(library.folder)})

    @app.get("/")
    def about():
        return jsonify({"service": "HA Youtube", "cache_directory": library.folder,
                        "endpoints": sorted(str(r) for r in app.url_map.iter_rules() if r.endpoint != "static")})

    @app.get("/v3/search")
    def search():
        query = request.args.get("q", "").strip()
        if not query:
            return jsonify({"error": "missing q"}), 400
        limit = _int_arg("limit", 5)
        try:
            songs = remembered(f"search:{query}:{limit}", lambda: music.search(query, limit))
        except Exception as e:
            log.error(f"search {query!r}: {e}")
            return jsonify({"error": str(e)}), 500
        log.info(f"search {query!r} -> " + "; ".join(f"{s['title']} - {s['artist']}" for s in songs))
        return jsonify({"query": query, "count": len(songs), "results": songs})

    @app.get("/v3/related/<video_id>")
    def related(video_id):
        limit = _int_arg("limit", 10)
        try:
            songs = remembered(f"related:{video_id}:{limit}", lambda: music.related(video_id, limit))
        except Exception as e:
            log.error(f"related {video_id}: {e}")
            return jsonify({"error": str(e)}), 500
        return jsonify({"video_id": video_id, "count": len(songs), "results": songs})

    @app.get("/v3/playlist_url")
    def playlist_url():
        query = request.args.get("q", "").strip()
        if not query:
            return jsonify({"error": "missing q"}), 400
        try:
            found = remembered(f"plurl:{query}", lambda: music.playlist_for(query))
        except Exception as e:
            log.error(f"playlist_url {query!r}: {e}")
            return jsonify({"error": str(e)}), 500
        return jsonify(found) if found else (jsonify({"error": "not found"}), 404)

    @app.get("/v3/playlist")
    def playlist():
        url, device = request.args.get("url"), request.args.get("device")
        if not url:
            return _missing("url", "a YouTube playlist URL")
        if not device:
            return _missing("device", "a device identifier")
        playlist_id = _playlist_id(url)
        if not playlist_id:
            return jsonify({"error": "Invalid playlist URL", "message": "Could not extract playlist ID from URL"}), 400
        library.ensure()
        log.info(f"Playlist {playlist_id} for {device}")
        try:
            songs = playlists.songs(url, playlist_id)
        except Exception as e:
            log.error(f"playlist {playlist_id}: {e}")
            return jsonify({"error": "Failed to process playlist", "message": str(e)}), 500
        if not songs:
            return jsonify({"error": "No videos found",
                            "message": "The playlist appears to be empty or inaccessible"}), 404
        return jsonify(songs)

    @app.get("/v3/video/<video_id>")
    def video(video_id):
        device = request.args.get("device")
        if not device:
            return _missing("device", "a device identifier")
        if not library.ensure():
            return jsonify({"error": "Directory creation failed",
                            "message": f"Could not create or access directory: {library.folder}"}), 500
        if library.mp3(video_id):
            library.touch(video_id)
            return jsonify(_video_answer(video_id, device, library.song(video_id) or {}, from_cache=True))
        log.info(f"MP3 not cached, downloading: {video_id}")
        try:
            path, info = downloader.download(video_id)
        except BotCheck as e:
            # Not this song's fault: the next one would be refused too, so the player stops
            # rather than skipping through the queue.
            log.warning(f"YouTube bot check on {video_id}: {e}")
            return jsonify({"error": "YouTube bot check", "message": str(e), "video_id": video_id,
                            "bot_check": True}), 503
        except VideoUnavailable as e:
            # 404 tells the player to skip this song.
            log.warning(f"Video unavailable {video_id}: {e}")
            return jsonify({"error": "Video unavailable", "message": str(e), "video_id": video_id,
                            "unavailable": True}), 404
        except Exception as e:
            log.error(f"Download failed for {video_id}: {e}")
            return jsonify({"error": "Download failed", "message": f"Failed to download video {video_id}: {e}",
                            "video_id": video_id}), 500
        song = {"video_title": info.get("title", "Unknown"), "video_thumbnail_url": info.get("thumbnail", ""),
                "video_id": video_id, "video_url": f"https://youtube.com/watch?v={video_id}",
                "video_duration": info.get("duration", 0), "mp3_url": path}
        library.save_song(video_id, song["video_title"], song)
        log.info(f"Downloaded and cached: {song['video_title']}")
        library.trim(keep=video_id)
        return jsonify(_video_answer(video_id, device, song, from_cache=False))

    @app.get("/v3/download_progress/<video_id>")
    def download_progress(video_id):
        if library.mp3(video_id):
            return jsonify({"percent": 100, "status": "cached"})
        return jsonify(downloader.progress(video_id) or {"percent": -1, "status": "idle"})

    @app.get("/v3/mp3/<video_id>")
    def mp3(video_id):
        if not request.args.get("device"):
            return _missing("device", "a device identifier")
        path = library.mp3(video_id)
        if not path:
            return jsonify({"error": "MP3 not found", "message": f"No cached MP3 file found for video {video_id}",
                            "video_id": video_id}), 404
        library.touch(video_id)
        return send_file(path, as_attachment=True, download_name=os.path.basename(path), mimetype="audio/mpeg")

    @app.errorhandler(404)
    def not_found(_):
        return jsonify({"error": "Not found", "message": "The requested endpoint does not exist"}), 404

    @app.errorhandler(500)
    def internal_error(_):
        return jsonify({"error": "Internal server error", "message": "An unexpected error occurred"}), 500

    return app
