#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# run.sh (Renovate) — the weekly `renovate` CI job on LXC 122
#
# Runs the pinned Renovate image against gitops/homelab-infra, monthly. Renovate reads renovate.json
# in the repo (one grouped MR for minor/patch, majors wait on the dashboard issue, never
# automerge) and opens or updates its MRs; a human merges. Bump the image here (Renovate
# proposes that too).
#
# RENOVATE_TOKEN: `[token] GitLab · renovate-bot` (project access token, Developer: can push
# branches and open MRs, can't merge to main). Read from /etc/renovate/token on LXC 122
# (root:gitlab-runner 0640, placed from Bitwarden; see hosts/renovate/README.md); a CI
# variable of the same name, if one is ever set, wins.
# GITHUB_COM_TOKEN (optional): read-only GitHub token, for release notes in the MRs.
# ============================================================

IMAGE="renovate/renovate:44.222.3@sha256:0d4a5af4e1d73308ddcba85928258444443bbd1ee5416978ecfe1465e41fc688"

die() { echo "[renovate] ERROR: $*" >&2; exit 1; }

# Monthly: the schedule fires every Monday 03:00 America/Denver (cron can't say "first Monday":
# day-of-month and day-of-week are ORed), and only the first Monday of the month runs, so the
# MR is ready for the first Tuesday window. RENOVATE_FORCE=1 (a schedule variable) runs anyway.
if [[ "${RENOVATE_FORCE:-0}" != 1 ]] && (( 10#$(TZ=America/Denver date +%d) > 7 )); then
  echo "[renovate] not the first Monday of the month: nothing to do"
  exit 0
fi
TOKEN_FILE=/etc/renovate/token
if [[ -z "${RENOVATE_TOKEN:-}" && -r "${TOKEN_FILE}" ]]; then
  RENOVATE_TOKEN=$(<"${TOKEN_FILE}")
  export RENOVATE_TOKEN
fi
[[ -n "${RENOVATE_TOKEN:-}" ]] || die "no token: ${TOKEN_FILE} missing (or set CI variable RENOVATE_TOKEN)"
docker info >/dev/null 2>&1 || die "gitlab-runner must be in the docker group (role gitlab_runner on docker_hosts)"

# Variables go in by name only (-e NAME), so the token never appears on a command line.
export RENOVATE_PLATFORM=gitlab
export RENOVATE_ENDPOINT="${CI_API_V4_URL:-http://10.0.1.13:8081/api/v4}"
export RENOVATE_REPOSITORIES="${CI_PROJECT_PATH:-gitops/homelab-infra}"
export RENOVATE_ONBOARDING=false
export RENOVATE_REQUIRE_CONFIG=required
export RENOVATE_GIT_AUTHOR="Renovate Bot <renovate-bot@noreply.ninjaprivacy.org>"
export LOG_LEVEL="${LOG_LEVEL:-info}"
gh=(); [[ -n "${GITHUB_COM_TOKEN:-}" ]] && gh=(-e GITHUB_COM_TOKEN)

# No cache between runs: a weekly run of one repo is quick without it.
exec docker run --rm --pull missing \
  -e RENOVATE_TOKEN -e RENOVATE_PLATFORM -e RENOVATE_ENDPOINT -e RENOVATE_REPOSITORIES \
  -e RENOVATE_ONBOARDING -e RENOVATE_REQUIRE_CONFIG -e RENOVATE_GIT_AUTHOR \
  -e LOG_LEVEL "${gh[@]}" \
  "${IMAGE}"
