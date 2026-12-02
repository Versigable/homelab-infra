#!/usr/bin/env bash
set -euo pipefail

# deploy.sh (Jellyfin Host) — Model B GitOps
#
# Usage:
#   deploy.sh arr       — Deploy arr stack (qBit/wg-proton/Sonarr/Radarr/Prowlarr/Jellyseerr/Flaresolverr)
#   deploy.sh jellyfin  — Deploy Jellyfin media server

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

TARGET="${1:-}"
[[ -n "$TARGET" ]] || die "usage: deploy.sh <arr|jellyfin>"

REPO_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-/etc/sops/age/keys.txt}"
export SOPS_AGE_KEY_FILE

case "$TARGET" in
  arr)
    LIVE_COMPOSE_DIR="/home/jf/arr-hub/compose"
    SRC_COMPOSE="${REPO_DIR}/hosts/jellyfin/compose/arr.yml"
    SOPS_ENV="${REPO_DIR}/hosts/jellyfin/secrets/arr.env.sops"
    ;;
  jellyfin)
    LIVE_COMPOSE_DIR="/home/jf/jellyfin-hub/compose"
    SRC_COMPOSE="${REPO_DIR}/hosts/jellyfin/compose/jellyfin.yml"
    SOPS_ENV=""
    ;;
  *)
    die "Invalid target: '$TARGET'. Valid: arr|jellyfin"
    ;;
esac

require_cmd docker
require_cmd sudo
[[ -n "$SOPS_ENV" ]] && require_cmd sops

sudo -n /usr/bin/docker ps >/dev/null 2>&1        || die "runner needs NOPASSWD sudo for /usr/bin/docker"
sudo -n /usr/bin/install --version >/dev/null 2>&1 || die "runner needs NOPASSWD sudo for /usr/bin/install"

if [[ -n "$SOPS_ENV" ]]; then
  [[ -f "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not found: ${SOPS_AGE_KEY_FILE}"
  [[ -r "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not readable: ${SOPS_AGE_KEY_FILE}"
fi

log_info "Git changes:"
git -C "$REPO_DIR" show --name-only --pretty="format:%h %s" -1 || true

[[ -f "$SRC_COMPOSE" ]]      || die "missing compose: $SRC_COMPOSE"
[[ -d "$LIVE_COMPOSE_DIR" ]] || die "missing stack dir: $LIVE_COMPOSE_DIR"

log_info "Syncing compose -> ${LIVE_COMPOSE_DIR}/docker-compose.yml"
sudo /usr/bin/install -m 0644 -o root -g root "$SRC_COMPOSE" "${LIVE_COMPOSE_DIR}/docker-compose.yml"

if [[ -n "$SOPS_ENV" ]]; then
  [[ -f "$SOPS_ENV" ]] || die "missing secrets: $SOPS_ENV"
  LIVE_ENV="${LIVE_COMPOSE_DIR}/.env"
  (
    umask 077
    TMP="$(mktemp)"
    trap 'rm -f "$TMP"' EXIT

    log_info "Decrypting ${TARGET} secrets..."
    sops -d --input-type dotenv --output-type dotenv "$SOPS_ENV" > "$TMP"
    grep -qE '^[A-Za-z_][A-Za-z0-9_]*=' "$TMP" || die "decrypted env empty/invalid"

    sudo /usr/bin/install -m 0600 -o root -g root "$TMP" "$LIVE_ENV"
  )
fi

log_info "Deploying ${TARGET} stack..."
(
  cd "$LIVE_COMPOSE_DIR"
  compose_pull
  # --remove-orphans: a renamed or removed service otherwise leaves its old
  # container running and holding its published ports, which blocks the
  # replacement from starting (bit twice in the 2026-05 arr-stack work; the
  # gluetun -> wg-proton swap would hit it on port 8080). Scoped to this
  # compose project, so it cannot touch the other stack.
  sudo /usr/bin/docker compose up -d --remove-orphans
  sudo /usr/bin/docker compose ps
)

log_success "${TARGET} stack deployed"
