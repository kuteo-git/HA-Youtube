#!/bin/zsh
# For development: copies custom_components/pytube_player to HA's /config over Samba and runs HA's
# config check. Users install through HACS instead. The integration re-versions the card's Lovelace
# resource when it starts. Credentials come from ~/.claude/.ha-secrets. Python changes need an HA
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
