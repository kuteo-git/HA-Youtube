#!/bin/zsh
# For development: copies custom_components/pytube_player to HA's /config over Samba, runs HA's
# config check, and points the card's Lovelace resource at the file's current version. Users install
# through HACS instead. Credentials come from ~/.claude/.ha-secrets. Python changes need an HA
# restart to load; this does not restart.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
set -a; . ~/.claude/.ha-secrets; set +a
mnt="${HA_MOUNT:-$TMPDIR/haconfig}"
mkdir -p "$mnt"
if ! mount | grep -q " on $mnt "; then
  pass="$(python3 -c 'import os,urllib.parse;print(urllib.parse.quote(os.environ["HA_SAMBA_PASS"],safe=""))')"
  host="$(python3 -c 'import os,urllib.parse;print(urllib.parse.urlparse(os.environ["HA_URL"]).hostname)')"
  mount_smbfs "//$HA_SAMBA_USER:$pass@$host/config" "$mnt"
fi
mkdir -p "$mnt/custom_components/pytube_player"
rsync -r --inplace --delete --exclude __pycache__ "$root/custom_components/pytube_player/" "$mnt/custom_components/pytube_player/"
echo "copied to $mnt/custom_components/pytube_player:"
ls "$mnt/custom_components/pytube_player"
curl -s -X POST -H "Authorization: Bearer $HA_TOKEN" "$HA_URL/api/config/core/check_config"
echo
# The card is a Lovelace resource whose ?v= follows the file, so browsers fetch a changed card.
version="$(shasum "$root/custom_components/pytube_player/frontend/pytube-player-card.js" | cut -c1-10)"
"${HA_PY:-/Volumes/Data2/dev/ha-venv314/bin/python}" "$here/lovelace_resource.py" "/pytube_player/pytube-player-card.js" "$version"
