#!/bin/zsh
# The HA Youtube server on port 114. launchd starts it (deploy/install-launchd.sh).
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:$PATH"   # ffmpeg, ffprobe and deno
# nice 10: downloads and their ffmpeg transcodes give way to real-time work on the same machine,
# such as text-to-speech. ffmpeg inherits the priority.
exec nice -n 10 .venv/bin/python pytube_api.py
