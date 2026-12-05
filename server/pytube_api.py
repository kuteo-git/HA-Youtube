"""The HA Youtube server on PYTUBE_HOST:PYTUBE_PORT (0.0.0.0:114), caching songs in PYTUBE_CACHE_DIR,
at most PYTUBE_CACHE_BUDGET_GB (10) of them: past that, the songs played longest ago are deleted.

Run: .venv/bin/python pytube_api.py   (launchd runs it through run.sh)
"""
import logging
import os
from pathlib import Path

from hayoutube.api import create_app
from hayoutube.downloads import Downloader
from hayoutube.library import Library
from hayoutube.music import Music
from hayoutube.playlists import Playlists

CACHE_DIR = os.environ.get("PYTUBE_CACHE_DIR", str(Path(__file__).resolve().parent / "pytube_cache"))
HOST = os.environ.get("PYTUBE_HOST", "0.0.0.0")  # every address: speakers and HA reach it over the LAN
PORT = int(os.environ.get("PYTUBE_PORT", "114"))
CACHE_BUDGET_BYTES = int(float(os.environ.get("PYTUBE_CACHE_BUDGET_GB", "10")) * 1024 ** 3)
# A Netscape cookie file YouTube is asked with when present, beside the server.
COOKIES = os.environ.get("PYTUBE_COOKIES", "cookies.txt")

# The robot's services log in this shape, so their logs tail together.
logging.basicConfig(level=logging.INFO, format="%(asctime)s - pytube - %(levelname)s - %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")


def build(cache_dir=CACHE_DIR):
    library = Library(cache_dir, budget_bytes=CACHE_BUDGET_BYTES)
    library.trim()
    music = Music(cookie_file=COOKIES)
    return create_app(library, Downloader(library, cookie_file=COOKIES), music, Playlists(library, music))


if __name__ == "__main__":
    if not Library(CACHE_DIR).ensure():
        logging.warning(f"Could not create cache directory: {CACHE_DIR}")
    logging.info(f"Starting HA Youtube on {HOST}:{PORT}, cache {CACHE_DIR}")
    build().run(host=HOST, port=PORT, debug=False, threaded=True)
