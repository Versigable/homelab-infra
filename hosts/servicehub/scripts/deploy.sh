#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# deploy.sh (ServiceHub - Multi-Service) — Model B GitOps
#
# Usage:
#   deploy.sh          — Deploy ALL services (manual full redeploy)
#   deploy.sh wiki     — Deploy only Wiki.js
#   deploy.sh n8n      — Deploy only N8N
#   deploy.sh homepage — Deploy only Homepage (the operators' hub)
#   deploy.sh scorekeeper — Deploy only Scorekeeper (static scoreboard page)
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

VALID_TARGETS="all wiki n8n romm browsergames couchdb kreoly-dev homepage scorekeeper"
if ! echo "$VALID_TARGETS" | grep -qw "$TARGET"; then
  die "Invalid target: '$TARGET'. Valid targets: ${VALID_TARGETS}"
fi

REPO_DIR="${CI_PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"
log_info "REPO_DIR=${REPO_DIR}"
log_info "TARGET=${TARGET}"

SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-/etc/sops/age/keys.txt}"
export SOPS_AGE_KEY_FILE

# Stable on-host install path for repo scripts the deploy needs to run as root.
# Synced from ${REPO_DIR}/scripts/ on every CI run by sync_scripts() below.
SCRIPTS_INSTALL_DIR="${SCRIPTS_INSTALL_DIR:-/opt/homelab-infra/scripts}"
DEVOPS_GRANT="${SCRIPTS_INSTALL_DIR}/devops-grant.sh"

# -------- Pre-flight checks --------
require_cmd sops
require_cmd docker
require_cmd sudo

sudo -n /usr/bin/docker ps >/dev/null 2>&1 || die "runner needs NOPASSWD sudo for /usr/bin/docker"
sudo -n /usr/bin/install --version >/dev/null 2>&1 || die "runner needs NOPASSWD sudo for /usr/bin/install"
[[ -f "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not found: ${SOPS_AGE_KEY_FILE}"
[[ -r "${SOPS_AGE_KEY_FILE}" ]] || die "SOPS age key not readable: ${SOPS_AGE_KEY_FILE}"

log_info "Git changes (latest commit):"
git -C "$REPO_DIR" show --name-only --pretty="format:%h %s" -1 || true
log_info ""

# -------- Sync repo scripts/ to a stable on-host install path --------
# Lets sudoers grant a fixed path (no wildcards), and removes the dependency
# on /home/metaversig/git/... which gitlab-runner can't traverse.
sync_scripts() {
  local src_dir="${REPO_DIR}/scripts"
  local dst_dir="${SCRIPTS_INSTALL_DIR}"

  if [[ ! -d "$src_dir" ]]; then
    log_warn "no scripts/ dir in repo at ${src_dir} — skipping script sync"
    return 0
  fi

  log_info "Syncing scripts/ -> ${dst_dir}"
  sudo /bin/mkdir -p "${dst_dir}"

  shopt -s nullglob
  for script in "${src_dir}"/*.sh; do
    sudo /usr/bin/install -m 0755 -o root -g root "$script" "${dst_dir}/$(basename "$script")"
  done
  shopt -u nullglob
}

# -------- Self-heal runner ACLs on a stack's home/hub/live dirs --------
# Idempotent. Replaces the manual scripts/runner-perms.sh step on first deploy
# of a new ServiceHub service, as long as the service user + dirs already exist.
ensure_runner_acls() {
  local live_dir="$1"
  local hub_dir="$2"
  local home_dir="$3"

  # rx on home + hub for traversal; rwx (with default ACL) on the live dir for compose sync.
  # Silent on failure (e.g., dir doesn't exist yet) — sync_compose will surface the real error.
  sudo /usr/bin/setfacl -m "u:gitlab-runner:rx" "$home_dir" 2>/dev/null || true
  sudo /usr/bin/setfacl -m "u:gitlab-runner:rx" "$hub_dir"  2>/dev/null || true
  sudo /usr/bin/setfacl -m "u:gitlab-runner:rwx" "$live_dir" 2>/dev/null || true
  sudo /usr/bin/setfacl -d -m "u:gitlab-runner:rwx" "$live_dir" 2>/dev/null || true
}

# -------- Compose sync --------
sync_compose() {
  local repo_file="$1"
  local live_dir="$2"
  local src="${REPO_DIR}/${repo_file}"
  local dst="${live_dir}/docker-compose.yml"

  [[ -f "$src" ]] || die "missing repo compose: ${repo_file}"
  [[ -d "$live_dir" ]] || die "missing live dir: ${live_dir}"

  log_info "Syncing ${repo_file} -> ${dst}"
  sudo /usr/bin/install -m 0644 -o root -g root "$src" "$dst"
}

# -------- Config dir sync (optional, per service) --------
# Copies the plain files in a repo config dir into the service's live config
# dir. Flat only (no subdirectories), and it never deletes: a file removed
# from the repo stays on the host until someone removes it there.
sync_config_dir() {
  local repo_dir_rel="$1"
  local live_cfg_dir="$2"
  local src="${REPO_DIR}/${repo_dir_rel}"

  [[ -d "$src" ]] || die "missing repo config dir: ${repo_dir_rel}"

  log_info "Syncing ${repo_dir_rel}/ -> ${live_cfg_dir}/"
  sudo /usr/bin/install -d -m 0755 -o root -g root "$live_cfg_dir"

  local f count=0
  shopt -s nullglob
  for f in "$src"/*; do
    [[ -f "$f" ]] || continue
    sudo /usr/bin/install -m 0644 -o root -g root "$f" "${live_cfg_dir}/$(basename "$f")"
    count=$((count + 1))
  done
  shopt -u nullglob

  [[ "$count" -gt 0 ]] || die "no config files in ${repo_dir_rel}"
}

# -------- Fix perms for devops group --------
fix_perms() {
  local hub_dir="$1"
  local home_dir="$2"

  if [[ -x "${DEVOPS_GRANT}" ]]; then
    log_info "Fixing devops perms: ${hub_dir}"
    sudo "${DEVOPS_GRANT}" "${hub_dir}" "${home_dir}"
  else
    log_warn "devops-grant.sh not found at ${DEVOPS_GRANT} — skipping perm fix"
  fi
}

# -------- Deploy a single service --------
deploy_stack() {
  local name="$1"
  local sops_env_rel="$2"
  local live_stack_dir="$3"
  local hub_dir="$4"
  local home_dir="$5"

  local sops_env_file="${REPO_DIR}/${sops_env_rel}"
  local live_env_file="${live_stack_dir}/.env"

  log_info "========================================"
  log_info "Deploying: ${name}"
  log_info "Stack:     ${live_stack_dir}"
  log_info "========================================"

  [[ -f "${sops_env_file}" ]] || die "missing encrypted env: ${sops_env_file}"
  [[ -d "${live_stack_dir}" ]] || die "missing stack dir: ${live_stack_dir}"

  (
    umask 077
    local tmp_env
    tmp_env="$(mktemp)"
    trap 'rm -f "${tmp_env}"' EXIT

    log_info "Decrypting secrets for ${name}..."
    set +x
    sops -d --input-type dotenv --output-type dotenv "${sops_env_file}" > "${tmp_env}"
    grep -qE '^[A-Za-z_][A-Za-z0-9_]*=' "${tmp_env}" || die "decrypted env empty/invalid for ${name}"

    sudo /usr/bin/install -m 0600 -o root -g root "${tmp_env}" "${live_env_file}"
  )

  # Every step is checked by hand: deploy_stack runs under `if !`, where bash ignores
  # `set -e`, so a failed pull or up used to end in "deployed successfully" (homepage and
  # kreoly-dev, 2026-12-02). A failed pull still runs `up -d`, so config changes apply on
  # the images already present, but the job fails. compose_pull retries.
  local rc=0
  (
    cd "${live_stack_dir}"
    pull_ok=0
    compose_pull && pull_ok=1
    sudo /usr/bin/docker compose up -d || exit 1
    sudo /usr/bin/docker compose ps
    (( pull_ok )) || exit 2
  ) || rc=$?

  fix_perms "${hub_dir}" "${home_dir}"

  case "${rc}" in
    0) log_success "✅ ${name} deployed successfully"; echo ""; return 0 ;;
    2) log_error "❌ ${name}: image pull failed; it runs on the images it already had" ;;
    *) log_error "❌ ${name}: docker compose up failed" ;;
  esac
  return 1
}

# -------- Targeted deploy logic --------
FAILED=()

deploy_if_target() {
  local key="$1" label="$2" compose_repo="$3" secrets_repo="$4" live_dir="$5" hub_dir="$6" home_dir="$7"
  # Optional 8th argument: a repo config dir to copy into <hub_dir>/config.
  local config_repo="${8:-}"

  if [[ "$TARGET" == "all" || "$TARGET" == "$key" ]]; then
    ensure_runner_acls "$live_dir" "$hub_dir" "$home_dir"
    sync_compose "$compose_repo" "$live_dir"
    if [[ -n "$config_repo" ]]; then
      sync_config_dir "$config_repo" "${hub_dir}/config"
    fi
    if ! deploy_stack "$label" "$secrets_repo" "$live_dir" "$hub_dir" "$home_dir"; then
      FAILED+=("$key")
    fi
  fi
}

# ============================================================
# Main
# ============================================================
log_info "========================================"
log_info "ServiceHub Multi-Service Deployment"
log_info "Target: ${TARGET}"
log_info "========================================"
log_info ""

sync_scripts

deploy_if_target "wiki" "Wiki.js" \
  "hosts/servicehub/compose/wiki.yml" \
  "hosts/servicehub/secrets/wiki.env.sops" \
  "/home/wiki/wiki-hub/compose" \
  "/home/wiki/wiki-hub" \
  "/home/wiki"

deploy_if_target "n8n" "N8N" \
  "hosts/servicehub/compose/n8n.yml" \
  "hosts/servicehub/secrets/n8n.env.sops" \
  "/home/n8n/n8n-hub/compose" \
  "/home/n8n/n8n-hub" \
  "/home/n8n"


deploy_if_target "romm" "RomM" \
  "hosts/servicehub/compose/romm.yml" \
  "hosts/servicehub/secrets/romm.env.sops" \
  "/home/romm/romm-hub/compose" \
  "/home/romm/romm-hub" \
  "/home/romm"

deploy_if_target "browsergames" "Browser Games" \
  "hosts/servicehub/compose/browsergames.yml" \
  "hosts/servicehub/secrets/browsergames.env.sops" \
  "/home/browsergames/browsergames-hub/compose" \
  "/home/browsergames/browsergames-hub" \
  "/home/browsergames"

deploy_if_target "couchdb" "CouchDB" \
  "hosts/servicehub/compose/couchdb.yml" \
  "hosts/servicehub/secrets/couchdb.env.sops" \
  "/home/couchdb/couchdb-hub/compose" \
  "/home/couchdb/couchdb-hub" \
  "/home/couchdb"

deploy_if_target "kreoly-dev" "Kreoly (dev)" \
  "hosts/servicehub/compose/kreoly-dev.yml" \
  "hosts/servicehub/secrets/kreoly-dev.env.sops" \
  "/home/kreoly-dev/kreoly-dev-hub/compose" \
  "/home/kreoly-dev/kreoly-dev-hub" \
  "/home/kreoly-dev"

deploy_if_target "homepage" "Homepage (hub)" \
  "hosts/servicehub/compose/homepage.yml" \
  "hosts/servicehub/secrets/homepage.env.sops" \
  "/home/homepage/homepage-hub/compose" \
  "/home/homepage/homepage-hub" \
  "/home/homepage" \
  "hosts/servicehub/config/homepage"

deploy_if_target "scorekeeper" "Scorekeeper" \
  "hosts/servicehub/compose/scorekeeper.yml" \
  "hosts/servicehub/secrets/scorekeeper.env.sops" \
  "/home/scorekeeper/scorekeeper-hub/compose" \
  "/home/scorekeeper/scorekeeper-hub" \
  "/home/scorekeeper" \
  "hosts/servicehub/config/scorekeeper"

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
