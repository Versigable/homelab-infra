#!/usr/bin/env bash
set -euo pipefail

# qbit-resume-snapshot.sh (jf) — nightly copy of qBittorrent's state onto the
# backed-up root disk.
#
# qBit's /config lives on the scratch disk (VM 108 scsi1, backup=0) so its
# 5-minute .fastresume rewrites stay out of PBS. This tarball is what PBS keeps
# instead: one sequential file a night, a few dozen chunks. It holds every
# .torrent and .fastresume, so a restore resumes seeding without a 14 TiB
# re-hash. Restore with qbit-resume-restore.sh.
#
# Runs as root from qbit-resume-snapshot.timer at 01:15, before fstrim (01:30)
# and rogue's vzdump (02:00). Installed by hand (the jf runner can only sudo
# docker and install); source of truth is hosts/jellyfin/host/ in homelab-infra.

SRC="/home/jf/incomplete/qbittorrent-config"
DEST_DIR="/home/jf/arr-hub/qbit-resume-snapshot"
DEST="${DEST_DIR}/qbit-resume-latest.tar.zst"
TEXTFILE="/var/lib/prometheus/node-exporter/qbit_resume_snapshot.prom"

[[ -d "${SRC}/qBittorrent/BT_backup" ]] || { echo "missing ${SRC}/qBittorrent/BT_backup" >&2; exit 1; }
install -d -m 0750 -o jf -g jf "$DEST_DIR"

TMP="$(mktemp -p "$DEST_DIR" .qbit-resume.XXXXXX)"
trap 'rm -f "$TMP"' EXIT

# qBit writes resume files to a temp name and renames them, so each file is
# whole; tar exit 1 only means a file changed while it was read, which is fine.
rc=0
tar --zstd -cf "$TMP" -C "$SRC" \
  --exclude='qBittorrent/logs' --exclude='qBittorrent/GeoDB' \
  --exclude='qBittorrent/ipc-socket' --exclude='qBittorrent/lockfile' \
  qBittorrent || rc=$?
(( rc <= 1 )) || { echo "tar failed with exit $rc" >&2; exit "$rc"; }

torrents="$(tar --zstd -tf "$TMP" | grep -c '\.torrent$' || true)"
(( torrents > 0 )) || { echo "snapshot holds no .torrent files" >&2; exit 1; }

chmod 0640 "$TMP"
chown jf:jf "$TMP"
mv -f "$TMP" "$DEST"
trap - EXIT

PROM_TMP="$(mktemp -p "$(dirname "$TEXTFILE")" .qbit_resume.XXXXXX)"
cat > "$PROM_TMP" <<EOF
# HELP qbit_resume_snapshot_last_success_timestamp_seconds Unix time of the last good qBit state snapshot on jf's root disk.
# TYPE qbit_resume_snapshot_last_success_timestamp_seconds gauge
qbit_resume_snapshot_last_success_timestamp_seconds $(date +%s)
# HELP qbit_resume_snapshot_torrents Number of .torrent files in the last snapshot.
# TYPE qbit_resume_snapshot_torrents gauge
qbit_resume_snapshot_torrents ${torrents}
# HELP qbit_resume_snapshot_bytes Size of the last snapshot file.
# TYPE qbit_resume_snapshot_bytes gauge
qbit_resume_snapshot_bytes $(stat -c %s "$DEST")
EOF
chmod 0644 "$PROM_TMP"
mv -f "$PROM_TMP" "$TEXTFILE"

echo "snapshot ok: ${torrents} torrents, $(du -h "$DEST" | cut -f1) -> ${DEST}"
