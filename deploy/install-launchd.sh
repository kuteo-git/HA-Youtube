#!/bin/zsh
# Runs the HA Youtube server under launchd on macOS: starts at login, restarts if it exits.
#
#   deploy/install-launchd.sh <cache-dir>     # e.g. /Volumes/Data/pytube
#
# Writes ~/Library/LaunchAgents/com.user.ha-youtube.plist and (re)starts it. Log: /tmp/ha-youtube.log.
# Run it again after moving the checkout or changing the cache folder.
set -euo pipefail

cache_dir="${1:?usage: $0 <cache-dir>}"
server="$(cd "$(dirname "$0")/../server" && pwd)"
label="com.user.ha-youtube"
plist="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"

[[ -x "$server/.venv/bin/python" ]] || {
  echo "no venv: cd server && uv venv --python 3.12 && uv pip install -r requirements.txt" >&2
  exit 1
}
mkdir -p "$cache_dir"

cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$label</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/zsh</string>
        <string>$server/run.sh</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$server</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
        <key>PYTUBE_CACHE_DIR</key>
        <string>$cache_dir</string>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/tmp/ha-youtube.log</string>
    <key>StandardErrorPath</key>
    <string>/tmp/ha-youtube.log</string>
</dict>
</plist>
PLIST

launchctl bootout "$domain/$label" 2>/dev/null || true
launchctl bootstrap "$domain" "$plist"
for _ in {1..30}; do
  if curl -fsS -m 2 http://127.0.0.1:114/health >/dev/null 2>&1; then
    echo "$label is up: http://127.0.0.1:114/health"
    exit 0
  fi
  sleep 1
done
echo "$label did not answer on :114 within 30 s; see /tmp/ha-youtube.log" >&2
exit 1
