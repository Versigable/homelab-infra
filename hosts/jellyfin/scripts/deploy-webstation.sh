#!/usr/bin/env bash
set -euo pipefail

# deploy-webstation.sh (Jellyfin Host) — Model B GitOps
#
# Deploys the RomM emulator-streaming webstations (compose/webstation.yml: three
# instances, so three games can stream at once) plus the files they all mount
# from config/webstation/.
#
# Kept apart from deploy.sh on purpose: CI re-runs deploy-arr and deploy-jellyfin on
# any deploy.sh change, and re-pulling arr's floating alpine/docker-cli tags can
# recreate the VPN container under qBittorrent, leaving its netns stale.

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
log_info()    { echo -e "${BLUE}[deploy]${NC} $*"; }
log_success() { echo -e "${GREEN}[deploy]${NC} $*"; }
log_warn()    { echo -e "${YELLOW}[deploy]${NC} $*"; }
log_error()   { echo -e "${RED}[deploy]${NC} $*"; }
die() { log_error "ERROR: $*"; exit 1; }

# Pull images, except tier-1 services (label lab.update-tier=1): only the Tuesday
# window updates those (5-Decisions/2026-12-02_container-update-tiers), and from
# Compose 2.39 `pull` ignores their pull_policy: missing. Up to 3 tries, since one
# dropped registry connection fails the whole pull (jf -> ghcr.io, 2026-12-02).
# Optional arguments limit it to those services.
# Run it in the stack directory.
compose_pull() {
  local services try
  services=$(sudo /usr/bin/docker compose config --format json | python3 -c '
import json, sys
want = set(sys.argv[1:])
for name, s in json.load(sys.stdin)["services"].items():
    if "image" in s and (s.get("labels") or {}).get("lab.update-tier") != "1" and (not want or name in want):
        print(name)' "$@") || return 1
  [[ -n "${services}" ]] || return 0
  for try in 1 2 3; do
    # shellcheck disable=SC2086  # one service name per word
    sudo /usr/bin/docker compose pull --quiet ${services} && return 0
    echo "compose pull failed (try ${try}/3)" >&2
    if (( try < 3 )); then sleep 15; fi
  done
  return 1
}

require_cmd() { command -v "$1" >/dev/null 2>&1 || die "missing command: $1"; }

REPO_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-/etc/sops/age/keys.txt}"
export SOPS_AGE_KEY_FILE

STACK_DIR="/home/jf/webstation-hub"
LIVE_COMPOSE_DIR="${STACK_DIR}/compose"
SRC_COMPOSE="${REPO_DIR}/hosts/jellyfin/compose/webstation.yml"
SOPS_ENV="${REPO_DIR}/hosts/jellyfin/secrets/webstation.env.sops"
SRC_FILES="${REPO_DIR}/hosts/jellyfin/config/webstation"

require_cmd docker
require_cmd sudo
require_cmd sops

sudo -n /usr/bin/docker ps >/dev/null 2>&1        || die "runner needs NOPASSWD sudo for /usr/bin/docker"
sudo -n /usr/bin/install --version >/dev/null 2>&1 || die "runner needs NOPASSWD sudo for /usr/bin/install"
[[ -r "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not readable: ${SOPS_AGE_KEY_FILE}"

log_info "Git changes:"
git -C "$REPO_DIR" show --name-only --pretty="format:%h %s" -1 || true

[[ -f "$SRC_COMPOSE" ]]      || die "missing compose: $SRC_COMPOSE"
[[ -f "$SOPS_ENV" ]]         || die "missing secrets: $SOPS_ENV"
[[ -d "$LIVE_COMPOSE_DIR" ]] || die "missing stack dir: $LIVE_COMPOSE_DIR"
[[ -d "${STACK_DIR}/config" ]] || die "missing config dir: ${STACK_DIR}/config"

# Instances 2 and 3 start from an empty /config, which the image and the cont-init
# seed fill on first start (BIOS, xemu HDD, emulator config). Owned by PUID/PGID
# 1000 (jf), like instance 1's. RetroArch cores and shader caches build up per
# instance, so the first launch of a platform on a new instance is slower.
for n in 2 3; do
  if [[ ! -d "${STACK_DIR}/config-${n}" ]]; then
    sudo /usr/bin/install -d -m 0755 -o 1000 -g 1000 "${STACK_DIR}/config-${n}"
    log_info "created ${STACK_DIR}/config-${n}"
  fi
done

log_info "Syncing compose -> ${LIVE_COMPOSE_DIR}/docker-compose.yml"
sudo /usr/bin/install -m 0644 -o root -g root "$SRC_COMPOSE" "${LIVE_COMPOSE_DIR}/docker-compose.yml"

(
  umask 077
  TMP="$(mktemp)"
  trap 'rm -f "$TMP"' EXIT
  log_info "Decrypting webstation secrets..."
  sops -d --input-type dotenv --output-type dotenv "$SOPS_ENV" > "$TMP"
  grep -qE '^BROKER_SECRET=.+' "$TMP" || die "decrypted env lacks BROKER_SECRET"
  sudo /usr/bin/install -m 0600 -o root -g root "$TMP" "${LIVE_COMPOSE_DIR}/.env"
)

# LinuxServer runs custom-cont-init.d and custom-services.d only if root owns them
# and nobody else can write them. Those and seed/ are read at container start, so a
# change there needs a restart even when the compose file is unchanged. bin/ holds
# launch wrappers the broker execs at every launch (azahar-xcb) and a helper the
# webrtc-ip watch service runs every 5 minutes, so a change there takes effect without
# one; restarting would cut off anyone playing (merging !328 restarted all three).
RESTART=0
sync_file() { # sync_file <src> <dest> <mode> [norestart]
  if ! cmp -s "$1" "$2" 2>/dev/null; then
    sudo /usr/bin/install -m "$3" -o root -g root "$1" "$2"
    log_info "updated $2"
    [[ "${4:-}" == norestart ]] || RESTART=1
  fi
}
for d in custom-cont-init.d custom-services.d seed bin; do
  sudo /usr/bin/install -d -m 0755 -o root -g root "${STACK_DIR}/${d}"
  mode=0755
  [[ "$d" == seed ]] && mode=0644
  flag=""
  [[ "$d" == bin ]] && flag=norestart
  for f in "${SRC_FILES}/${d}"/*; do
    [[ -f "$f" ]] && sync_file "$f" "${STACK_DIR}/${d}/${f##*/}" "$mode" $flag
  done
done

# Host-side helpers (not mounted into the containers): the hourly Azahar shader-cache
# sync between the three instances, run by root's cron (cron reads /etc/cron.d by
# itself, so this needs only the install rights the runner already has).
sync_file "${SRC_FILES}/host/webstation-azahar-cache-sync" /usr/local/sbin/webstation-azahar-cache-sync 0755 norestart
sync_file "${SRC_FILES}/host/webstation-azahar-cache-sync.cron" /etc/cron.d/webstation-azahar-cache-sync 0644 norestart

log_info "Deploying webstation stack (3 instances)..."
(
  cd "$LIVE_COMPOSE_DIR"
  compose_pull
  sudo /usr/bin/docker compose up -d --remove-orphans
  if [[ "$RESTART" == 1 ]]; then
    log_warn "Mounted init/service files changed; restarting so they take effect"
    sudo /usr/bin/docker compose restart
  fi
  sudo /usr/bin/docker compose ps
)

log_success "webstation stack deployed"
