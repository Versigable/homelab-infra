#!/usr/bin/env bash
set -euo pipefail

# qbit-resume-restore.sh (jf) — bring qBittorrent back from the nightly
# snapshot after the scratch disk (VM 108 scsi1) is lost or wiped.
#
# 1. Stops qbittorrent, unpacks the snapshot into its /config on the scratch disk.
# 2. Starts it again and re-runs jf-netns-reconcile so it rejoins wg-proton.
#    Seeding torrents resume without a re-hash; downloads that were in progress
#    start over (their partial data was on the lost disk too).
# 3. Asks Sonarr and Radarr to search for everything monitored and missing.
#    That re-grabs anything requested after the snapshot was taken, so no
#    request has to be restarted by hand.
#
# Usage (root on jf):  qbit-resume-restore.sh [snapshot.tar.zst]
# The scratch disk must be mounted at /home/jf/incomplete first.

SNAP="${1:-/home/jf/arr-hub/qbit-resume-snapshot/qbit-resume-latest.tar.zst}"
CONFIG="/home/jf/incomplete/qbittorrent-config"
STACK="/home/jf/arr-hub/compose"
ARR_CONFIG="/home/jf/arr-hub/config"

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
[[ -f "$SNAP" ]] || { echo "no snapshot at $SNAP" >&2; exit 1; }
mountpoint -q /home/jf/incomplete || { echo "/home/jf/incomplete is not mounted" >&2; exit 1; }

echo "== snapshot: $SNAP ($(date -r "$SNAP" '+%F %T'))"
docker compose -f "${STACK}/docker-compose.yml" --project-directory "$STACK" stop qbittorrent

if [[ -d "${CONFIG}/qBittorrent" ]]; then
  aside="${CONFIG}/qBittorrent.before-restore-$(date +%Y%m%d-%H%M%S)"
  echo "== moving existing state aside to $aside"
  mv "${CONFIG}/qBittorrent" "$aside"
fi
install -d -m 2775 -o jf -g jf "$CONFIG"
tar --zstd -xpf "$SNAP" -C "$CONFIG"
chown -R jf:jf "${CONFIG}/qBittorrent"

# Category download paths point under /incomplete; recreate them if the disk is new.
install -d -m 0755 -o jf -g jf /home/jf/incomplete/sonarr /home/jf/incomplete/radarr

docker compose -f "${STACK}/docker-compose.yml" --project-directory "$STACK" start qbittorrent
systemctl start jf-netns-reconcile.service

echo "== asking Sonarr and Radarr to search for missing items"
arr_cmd() {  # name port api-version command
  local key
  key="$(grep -o '<ApiKey>[^<]*' "${ARR_CONFIG}/$1/config.xml" | cut -d'>' -f2)"
  curl -fsS -X POST -H "X-Api-Key: ${key}" -H 'Content-Type: application/json' \
    -d "{\"name\":\"$4\"}" "http://localhost:$2/api/$3/command" >/dev/null \
    && echo "   $1: $4 queued" || echo "   $1: $4 FAILED, run it from the UI (Wanted > Missing > Search All)" >&2
}
arr_cmd sonarr 8989 v3 MissingEpisodeSearch
arr_cmd radarr 7878 v3 MissingMoviesSearch

echo "== done. Check the qBit WebUI: torrents should be seeding; anything in"
echo "   missingFiles needs Force Recheck."
