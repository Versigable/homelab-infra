# jf host files (installed by hand)

The jf runner can only `sudo docker` and `sudo install`, so CI can't place
systemd units or `/etc` files. These are the source of truth; install them by
hand and keep them in sync with what's on jf.

## Keeping churn out of the root-disk backup (2026-12-01)

jf's root disk (VM 108 scsi0) is backed up nightly to PBS; the scratch disk
(scsi1, `/home/jf/incomplete`, `backup=0`) isn't. Both are thin volumes on
rogue's NVMe, so the scratch disk is just as fast. Throwaway or high-churn data
goes on the scratch disk:

| What | Where | How |
|---|---|---|
| qBit `/config` | `/home/jf/incomplete/qbittorrent-config` | `compose/arr.yml` |
| Jellyfin transcodes | `/home/jf/incomplete/jellyfin-transcodes` | `compose/jellyfin.yml` |
| Swap (8 GB) | `/home/jf/incomplete/swapfile` | `/etc/fstab`, `nofail` |

Before this, the root disk sent about 40 GiB of new data to PBS a night,
mostly qBit's 5-minute `.fastresume` rewrites, each dirtying a 4 MiB chunk.

| File | Installed as |
|---|---|
| `qbit-resume-snapshot.sh` | `/usr/local/sbin/qbit-resume-snapshot.sh` |
| `qbit-resume-snapshot.service`, `.timer` | `/etc/systemd/system/` (timer enabled, 01:15) |
| `qbit-resume-restore.sh` | `/usr/local/sbin/qbit-resume-restore.sh` |
| `fstrim-daily-before-backup.conf` | `/etc/systemd/system/fstrim.timer.d/10-daily-before-backup.conf` |
| `docker-daemon.json` | `/etc/docker/daemon.json` (needs a dockerd restart and `--force-recreate` of each stack) |

Install:

```sh
sudo install -m 0755 qbit-resume-snapshot.sh qbit-resume-restore.sh /usr/local/sbin/
sudo install -m 0644 qbit-resume-snapshot.service qbit-resume-snapshot.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now qbit-resume-snapshot.timer
```

The snapshot writes `qbit_resume_snapshot_*` to node-exporter's textfile
directory; `QbitResumeSnapshotStale` alerts when it's over 36 h old.

## If the scratch disk is lost

1. Recreate/format scsi1 and mount it at `/home/jf/incomplete` (fstab UUID changes).
2. `sudo mkdir -m 2775 /home/jf/incomplete/jellyfin-transcodes && sudo chown jf:jf $_`;
   recreate the swapfile (`fallocate -l 8G`, `chmod 600`, `mkswap`, `swapon`).
3. `sudo systemctl start docker` (it waits for the mount).
4. `sudo qbit-resume-restore.sh`. It restores qBit from the last snapshot,
   restarts it in the VPN namespace, and asks Sonarr and Radarr to search for
   everything missing, so requests grabbed after the snapshot are re-grabbed
   without anyone restarting them.

`default-runtime: nvidia` in `daemon.json` must stay: Jellyfin and the
webstations get the GPU through it.

## Cutover log

2026-12-01 09:18–09:20 MST (Wintermute, Firekube's go): stacks stopped, qBit
state copied to the scratch disk (`diff -rq` identical; the old copy is at
`/home/jf/arr-hub/config/qbittorrent.moved-2026-12-01`, delete after a week),
`daemon.json` installed, dockerd restarted, all four stacks recreated with this
branch's compose, `jf-netns-reconcile` run. Afterwards: 1,536 torrents in the
same states, qBit connected on the same ProtonVPN exit, Jellyfin healthy with
the 3060 Ti, first snapshot 172 MiB / 1,536 torrents. The CI deploy on merge
re-installs identical compose files, so it recreates nothing.
