#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# deploy.sh (Authentik host - Multi-Service) — Model B GitOps
#
# Usage:
#   deploy.sh              — Deploy ALL services (Authentik + Bitwarden)
#   deploy.sh authentik    — Deploy only Authentik
#   deploy.sh bitwarden    — Deploy only Bitwarden
#
# GitOps manages:
#   - Authentik compose + secrets
#   - Bitwarden secrets only (compose is installer-managed)
# ============================================================

# -------- Colors / logging --------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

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

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

# -------- Target selection --------
TARGET="${1:-all}"

VALID_TARGETS="all authentik bitwarden"
if ! echo "$VALID_TARGETS" | grep -qw "$TARGET"; then
  die "Invalid target: '$TARGET'. Valid targets: ${VALID_TARGETS}"
fi

# Repo root: CI uses CI_PROJECT_DIR; local uses script-relative
REPO_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
log_info "REPO_DIR=${REPO_DIR}"
log_info "TARGET=${TARGET}"

# Age key location on the host
SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-/etc/sops/age/keys.txt}"
export SOPS_AGE_KEY_FILE

# Live paths
AUTH_LIVE_STACK_DIR="/home/authentik/authentik-hub/compose"
AUTH_LIVE_ENV_FILE="${AUTH_LIVE_STACK_DIR}/.env"
AUTH_REPO_COMPOSE="${REPO_DIR}/hosts/authentik/compose/authentik.yml"
AUTH_REPO_SECRETS="${REPO_DIR}/hosts/authentik/secrets/authentik.env.sops"

BW_LIVE_STACK_DIR="/opt/bitwarden/bwdata/docker"
BW_LIVE_ENV_FILE="${BW_LIVE_STACK_DIR}/.env"
BW_REPO_SECRETS="${REPO_DIR}/hosts/authentik/secrets/bitwarden.env.sops"

# -------- Pre-flight checks --------
require_cmd sops
require_cmd docker
require_cmd sudo

sudo -n /usr/bin/docker ps >/dev/null 2>&1 || die "gitlab-runner needs NOPASSWD sudo for /usr/bin/docker"
sudo -n /usr/bin/install --version >/dev/null 2>&1 || die "gitlab-runner needs NOPASSWD sudo for /usr/bin/install"

[[ -f "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not found: ${SOPS_AGE_KEY_FILE}"
[[ -r "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not readable: ${SOPS_AGE_KEY_FILE}"

log_info "Git changes (latest commit):"
git -C "$REPO_DIR" show --name-only --pretty="format:%h %s" -1 || true
log_info ""

# ============================================================
# Decrypt a dotenv secret to a live .env (safe temp + cleanup)
# ============================================================
decrypt_env_to_live() {
  local sops_file="$1"
  local live_env="$2"
  local label="$3"

  [[ -f "$sops_file" ]] || die "missing encrypted env: $sops_file"

  (
    umask 077
    TMP_ENV="$(mktemp)"
    trap 'rm -f "${TMP_ENV}"' EXIT

    log_info "Decrypting secrets for ${label}..."
    set +x
    sops -d --input-type dotenv --output-type dotenv "$sops_file" > "${TMP_ENV}"

    if ! grep -qE '^[A-Za-z_][A-Za-z0-9_]*=' "${TMP_ENV}"; then
      log_warn "Decrypted env for ${label} looks empty/odd (expected KEY=VALUE). Continuing anyway."
    fi

    log_info "Installing .env -> ${live_env}"
    sudo /usr/bin/install -m 0600 -o root -g root "${TMP_ENV}" "${live_env}"
  )
}

# ============================================================
# Deploy Authentik
# ============================================================
deploy_authentik() {
  log_info "========================================"
  log_info "Deploying: Authentik"
  log_info "Stack:     ${AUTH_LIVE_STACK_DIR}"
  log_info "========================================"

  # Sync compose
  [[ -f "${AUTH_REPO_COMPOSE}" ]] || die "missing repo compose: ${AUTH_REPO_COMPOSE}"
  [[ -d "${AUTH_LIVE_STACK_DIR}" ]] || die "missing live dir: ${AUTH_LIVE_STACK_DIR}"

  log_info "Syncing Authentik compose -> live"
  sudo /usr/bin/install -m 0644 -o root -g root "${AUTH_REPO_COMPOSE}" \
    "${AUTH_LIVE_STACK_DIR}/docker-compose.yml"

  # Decrypt secrets
  [[ -f "${AUTH_REPO_SECRETS}" ]] || die "missing secrets file: ${AUTH_REPO_SECRETS}"
  decrypt_env_to_live "${AUTH_REPO_SECRETS}" "${AUTH_LIVE_ENV_FILE}" "Authentik"

  # Deploy
  log_info "Deploying Authentik containers..."
  (
    cd "${AUTH_LIVE_STACK_DIR}"
    compose_pull || exit 1
    sudo /usr/bin/docker compose up -d || exit 1
    sudo /usr/bin/docker compose ps
  ) || return 1

  log_success "✅ Authentik deployed successfully"
  echo ""
}

# ============================================================
# Deploy / Restart Bitwarden (optional secrets)
# ============================================================
deploy_bitwarden() {
  log_info "========================================"
  log_info "Deploying: Bitwarden (restart)"
  log_info "Stack:     ${BW_LIVE_STACK_DIR}"
  log_info "========================================"

  if [[ ! -d "${BW_LIVE_STACK_DIR}" ]]; then
    log_warn "Bitwarden stack dir not found: ${BW_LIVE_STACK_DIR}"
    log_warn "Skipping Bitwarden."
    echo ""
    return 0
  fi

  # Optional secrets injection
  if [[ -f "${BW_REPO_SECRETS}" ]]; then
    decrypt_env_to_live "${BW_REPO_SECRETS}" "${BW_LIVE_ENV_FILE}" "Bitwarden"
  else
    log_warn "No Bitwarden secrets file found: ${BW_REPO_SECRETS} (OK if installer-managed)"
  fi

  log_info "Restarting Bitwarden containers..."
  (
    cd "${BW_LIVE_STACK_DIR}"
    compose_pull || exit 1
    sudo /usr/bin/docker compose up -d || exit 1
    sudo /usr/bin/docker compose ps
  ) || return 1

  log_success "✅ Bitwarden deployed/restarted"
  echo ""
}

# ============================================================
# Main
# ============================================================
FAILED=()

log_info "========================================"
log_info "Authentik Host Multi-Service Deployment"
log_info "Target: ${TARGET}"
log_info "========================================"
log_info ""

if [[ "$TARGET" == "all" || "$TARGET" == "authentik" ]]; then
  if ! deploy_authentik; then
    log_error "❌ Failed: Authentik"
    FAILED+=("authentik")
  fi
fi

if [[ "$TARGET" == "all" || "$TARGET" == "bitwarden" ]]; then
  if ! deploy_bitwarden; then
    log_error "❌ Failed: Bitwarden"
    FAILED+=("bitwarden")
  fi
fi

# ============================================================
# Summary
# ============================================================
log_info "========================================"
log_info "Deployment Summary (target: ${TARGET})"
log_info "========================================"

if [[ ${#FAILED[@]} -eq 0 ]]; then
  log_success "🎉 All targeted services deployed successfully!"
  exit 0
else
  log_error "❌ Failed services: ${FAILED[*]}"
  exit 1
fi
