# GitLab host files (LXC 102, installed by hand)

GitLab has no deploy job (it can't deploy itself; see `../compose/gitlab.yml`), so
these are installed by hand. They are the source of truth: keep LXC 102 in step.

| File | Installed as |
|---|---|
| `gitlab-lab-checks.py` | `/usr/local/sbin/gitlab-lab-checks` (0755) |
| `gitlab-lab-checks.service`, `.timer` | `/etc/systemd/system/` (timer enabled, daily 07:20 UTC) |

`gitlab-lab-checks` alerts through Alertmanager (10.1.0.5:9093, warning: Discord and
email) on what GitLab itself would only email about, or not report at all:

- **GitLabTokenExpiring:** a personal, bot, deploy or runner token expires within 30 days.
  GitLab's email is off (2026-12-02), so its own expiry mail never arrives.
- **GitLabLogrotateBroken:** a logrotate config is group/other writable, so omnibus
  logrotate ignores it and the logs grow without limit.
- **GitLabLabChecksError:** the check itself failed.

GitLab being down is Prometheus's job (`gitlab` scrape job, alert `GitLabDown`).

## Logs and the devops ACL (2026-12-02)

`devops-grant.sh` was run on all of `/home/gitlab/gitlab-hub` in 2026-01, so
`data/` and `logs/` carry `group:devops` ACLs, including a default ACL that new files
and directories inherit. That made `data/logrotate/logrotate.d/*` 0664, omnibus
logrotate ignored every config, and nothing rotated until 2026-12-02 (logs 36 GB).

Fixed 2026-12-02: ACLs removed from `data/logrotate` only (`setfacl -R -b`, old ACLs
saved in `/root/gitlab-logrotate-acl.bak-2026-12-02`), configs 0644, and the default
ACL removed from `data/` and `logs/` themselves (`setfacl -k`), so new directories
GitLab creates there don't inherit it. Existing ACLs elsewhere under `data/` were left
alone on purpose: stripping them can leave PostgreSQL's data directory group-writable,
and PostgreSQL then refuses to start.

**Don't run `devops-grant.sh` or `devops-add-member.sh` on `gitlab-hub/data` or
`gitlab-hub/logs`.** If someone does, `GitLabLogrotateBroken` fires the next day.
